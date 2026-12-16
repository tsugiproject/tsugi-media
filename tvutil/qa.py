"""Play a published Tsugi Video catalog in a browser.

Catalog parsing, seek planning, and the report are ordinary Python.
Playwright stays in tvutil.qa_browser and is imported only when a video
is actually opened, so the other tv commands do not need it.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import socket
import sys
import time
import traceback
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urldefrag, urljoin, urlsplit, urlunsplit

from tvutil.qa_diag import aggregate_diagnostics, diagnostic_summary_lines, publish_diagnostics


QA_HEADER = "X-Tsugi-Media-QA"
QA_HEADER_VALUE = "1"
SAMPLE_SECONDS = 3.0
END_LEAD_SECONDS = 5.0
SLOW_STARTUP_SECONDS = 8.0
MAX_CATALOG_PAGES = 100

INSTALL_HINT = """\
Playwright is not available for tv qa.

  bin/install-qa.sh

That creates ~/.tsugi-media/qa-venv and installs the Python Playwright
package. tv qa uses that environment automatically. The other tv commands
do not need it.

tv qa plays video in the Google Chrome already installed on this machine.
It does not download Playwright's browsers.
"""

CHROME_HINT = """\
Could not launch Google Chrome.

tv qa uses the installed Google Chrome (Playwright channel "chrome") so
H.264 and AAC match a student browser. Install Google Chrome from
https://www.google.com/chrome/ and run the command again.

Playwright was not asked to download its own browser engines.
"""

_SENSITIVE_QUERY = re.compile(
    r"(^|[_-])(token|key|secret|password|passwd|auth|signature|sig|credential|session|cookie|jwt|access)($|[_-])",
    re.IGNORECASE,
)
_URL_IN_TEXT = re.compile(r"https?://[^\s\"'<>]+")


class CatalogError(Exception):
    """The catalog URL could not be fetched or is not a JSON Feed."""


class BrowserError(Exception):
    """Playwright or Google Chrome is not usable."""


@dataclass
class QaConfig:
    catalog: str
    verbose: bool = False
    debug: bool = False
    headed: bool = False
    mode: str = "default"
    limit: int | None = None
    match: str | None = None
    require_captions: bool = False
    report: str | None = None
    timeout: float = 15.0
    artifacts: str = "qa-results"

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> QaConfig:
        debug = bool(args.debug)
        if args.quick:
            mode = "quick"
        elif args.full:
            mode = "full"
        else:
            mode = "default"
        match = (args.match or "").strip() or None
        return cls(
            catalog=args.catalog,
            verbose=bool(args.verbose) or debug,
            debug=debug,
            headed=bool(args.headed),
            mode=mode,
            limit=args.limit,
            match=match,
            require_captions=bool(args.require_captions),
            report=args.report,
            timeout=float(args.timeout),
            artifacts=args.artifacts or "qa-results",
        )


@dataclass(frozen=True)
class SamplePoint:
    label: str
    seconds: float
    play_to_end: bool


@dataclass
class CaptionTrack:
    kind: str
    language: str
    label: str
    ready_state: int
    cues: int
    first: float | None
    last: float | None

    def as_dict(self) -> dict[str, Any]:
        names = {0: "none", 1: "loading", 2: "loaded", 3: "error"}
        return {
            "kind": self.kind,
            "language": self.language,
            "label": self.label,
            "ready_state": names.get(self.ready_state, "unknown"),
            "cues": self.cues,
            "first": _round(self.first),
            "last": _round(self.last),
        }


@dataclass
class CatalogItem:
    index: int
    identifier: str
    title: str
    url: str
    feed_id: str | None
    valid: bool
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class Catalog:
    url: str
    title: str
    home_page_url: str | None
    items: list[CatalogItem]
    pages: int
    origins: list[str]


@dataclass
class WorkItem:
    index: int
    identifier: str
    title: str
    url: str
    feed_id: str | None
    action: str
    warnings: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)


@dataclass
class Plan:
    items: list[WorkItem]
    catalog_count: int
    message: str | None = None


@dataclass
class VideoResult:
    identifier: str
    title: str
    url: str
    status: str
    elapsed: float
    index: int = 0
    feed_id: str | None = None
    duration: float | None = None
    width: int | None = None
    height: int | None = None
    startup_seconds: float | None = None
    samples: list[dict[str, Any]] = field(default_factory=list)
    captions: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    network_errors: list[dict[str, Any]] = field(default_factory=list)
    cache: dict[str, Any] = field(default_factory=dict)
    screenshot: str | None = None
    log_path: str | None = None
    diagnostics_path: str | None = None
    page_path: str | None = None
    diagnostics: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "id": self.identifier,
            "feed_id": self.feed_id,
            "title": self.title,
            "url": redact_url(self.url),
            "status": self.status,
            "elapsed_seconds": _round(self.elapsed),
            "duration": _round(self.duration),
            "dimensions": (
                {"width": self.width, "height": self.height}
                if self.width is not None and self.height is not None
                else None
            ),
            "startup_seconds": _round(self.startup_seconds),
            "samples": self.samples,
            "captions": self.captions,
            "warnings": list(self.warnings),
            "failures": list(self.failures),
            "network_errors": self.network_errors,
            "cache": self.cache or None,
            "diagnostics": publish_diagnostics(self.diagnostics),
            "artifacts": {
                "screenshot": self.screenshot,
                "log": self.log_path,
                "diagnostics": self.diagnostics_path,
                "page": self.page_path,
            },
        }


@dataclass
class FetchResponse:
    status: int
    body: bytes
    url: str
    content_type: str = ""


class Clock:
    """Relative timestamps for one video. Lines are kept for the failure log."""

    def __init__(self, verbose: bool, debug: bool) -> None:
        self.verbose = verbose
        self.debug = debug
        self.t0 = time.monotonic()
        self.lines: list[str] = []

    def reset(self) -> None:
        self.t0 = time.monotonic()
        self.lines.clear()

    def elapsed(self) -> float:
        return time.monotonic() - self.t0

    def event(self, message: str) -> None:
        self._line(f"  {self.elapsed():7.3f}  {message}", show=self.verbose)

    def detail(self, message: str) -> None:
        self._line(f"           {message}", show=self.verbose)

    def trace(self, message: str) -> None:
        """A diagnostic line. It is stored for the failure log and printed in --debug."""
        self._line(f"           {message}", show=self.debug)

    def _line(self, text: str, *, show: bool) -> None:
        self.lines.append(text)
        if show:
            print(text, flush=True)


def main(args: argparse.Namespace) -> int:
    return run(QaConfig.from_args(args))


def run(
    config: QaConfig,
    *,
    transport: Callable[[str, dict[str, str], float], FetchResponse] | None = None,
    browser_factory: Callable[..., Any] | None = None,
) -> int:
    """Fetch the catalog, play each selected video, and return an exit code.

    browser_factory is a test hook. The real command opens Google Chrome.
    """
    started = time.monotonic()
    report = Report(config)
    # Switch to the QA virtual environment before any network I/O. Doing it
    # later would fetch the catalog twice, once in each interpreter.
    if browser_factory is None:
        try:
            ensure_playwright()
        except BrowserError as exc:
            complain(str(exc))
            report.error = _first_line(str(exc))
            report.write(started, final=True)
            print_summary(report, started, note=None)
            return 2
    transport = transport or urllib_transport

    def note_page(url: str) -> None:
        if config.verbose:
            emit(f"Fetching {redact_url(url)} ({QA_HEADER}: {QA_HEADER_VALUE})")

    try:
        catalog = load_catalog(config.catalog, timeout=config.timeout, transport=transport, on_page=note_page)
    except CatalogError as exc:
        complain(str(exc))
        report.error = str(exc)
        report.write(started, final=True)
        print_summary(report, started, note=None)
        return 2

    report.catalog = catalog
    plan = select_work(catalog, match=config.match, limit=config.limit)
    if plan.message:
        emit(plan.message)
        report.write(started, final=True)
        print_summary(report, started, note=plan.message)
        return 1

    session = None
    interrupted = False
    results: list[VideoResult] = []
    needs_browser = any(item.action == "test" for item in plan.items)
    if needs_browser:
        try:
            factory = browser_factory or open_browser
            session = factory(config, catalog.origins)
        except BrowserError as exc:
            complain(str(exc))
            report.error = _first_line(str(exc))
            report.write(started, final=True)
            print_summary(report, started, note=None)
            return 2

    browser_name = getattr(session, "version", None) or "not started"
    report.browser = browser_name
    videos = f"{len(plan.items)} of {plan.catalog_count}" if len(plan.items) != plan.catalog_count else str(len(plan.items))
    emit(f"Collection: {catalog.title}")
    emit(f"Videos:     {videos}")
    emit(f"Browser:    {browser_name}")
    emit(f"Mode:       {config.mode}")
    emit()
    if config.verbose and catalog.origins:
        emit(f"Sending {QA_HEADER}: {QA_HEADER_VALUE} to {', '.join(catalog.origins)}")
        emit()

    clock = Clock(config.verbose, config.debug)
    # One video at a time. test_video uses its own browser context, so a later
    # version can overlap those calls without sharing a page.
    try:
        for number, item in enumerate(plan.items, start=1):
            emit(video_heading(number, len(plan.items), item.identifier))
            emit(f"  {item.title}")
            if config.verbose and item.url:
                emit(f"  {redact_url(item.url)}")
                emit()
            clock.reset()
            try:
                if item.action == "test":
                    assert session is not None
                    result = session.test_video(item, clock)
                else:
                    result = result_from_work(item)
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                if config.debug:
                    traceback.print_exc()
                result = result_from_work(item)
                result.failures.append(f"Internal error: {exc}")
                result.status = "fail"
                result.elapsed = clock.elapsed()
            results.append(result)
            report.results = results
            _print_result(result, verbose=config.verbose)
            report.write(started, final=False)
            _write_diagnostics_summary(report, started)
    except KeyboardInterrupt:
        interrupted = True
        emit()
        emit("Interrupted.")
    finally:
        if session is not None:
            closer = getattr(session, "close", None)
            if closer is not None:
                try:
                    closer()
                except Exception:
                    pass

    report.results = results
    report.interrupted = interrupted
    report.write(started, final=True)
    print_summary(report, started, note=None)
    if interrupted:
        return 130
    return exit_code(results=results, error=report.error, interrupted=False)


def open_browser(config: QaConfig, origins: list[str]) -> Any:
    from tvutil.qa_browser import BrowserSession

    session = BrowserSession(config, origins)
    session.start()
    return session


def ensure_playwright() -> None:
    """Use ~/.tsugi-media/qa-venv when this interpreter cannot import Playwright.

    Re-exec happens before Playwright is imported, so a parent process that is
    about to switch interpreters does not load the package.
    """
    in_venv = running_in_qa_venv()
    venv_exists = venv_python().is_file()
    already_reexec = os.environ.get("TSUGI_MEDIA_QA_REEXEC") == "1"
    if not in_venv and venv_exists and not already_reexec:
        action = "reexec"
    else:
        action = interpreter_action(
            in_venv=in_venv,
            importable=playwright_importable(),
            venv_exists=venv_exists,
            already_reexec=already_reexec,
        )

    if action == "reexec":
        python = venv_python()
        os.environ["TSUGI_MEDIA_QA_REEXEC"] = "1"
        script = _script_path()
        os.execv(str(python), [str(python), script, *sys.argv[1:]])
        raise BrowserError("Could not switch to the QA virtual environment.")
    if action == "missing":
        raise BrowserError(INSTALL_HINT)


def interpreter_action(*, in_venv: bool, importable: bool, venv_exists: bool, already_reexec: bool) -> str:
    """How tv qa should find Playwright: use this interpreter, re-exec, or stop."""
    if in_venv:
        return "use" if importable else "missing"
    if venv_exists and not already_reexec:
        return "reexec"
    if importable:
        return "use"
    return "missing"


def venv_python() -> Path:
    return Path.home() / ".tsugi-media" / "qa-venv" / "bin" / "python"


def running_in_qa_venv() -> bool:
    expected = Path.home() / ".tsugi-media" / "qa-venv"
    try:
        return Path(sys.prefix).resolve() == expected.resolve()
    except OSError:
        return False


def playwright_importable() -> bool:
    try:
        import playwright  # noqa: F401
    except ImportError:
        return False
    return True


def _script_path() -> str:
    raw = Path(sys.argv[0])
    if raw.is_file():
        return str(raw.resolve())
    found = shutil.which(str(raw))
    if found:
        return str(Path(found).resolve())
    return str(raw)


def catalog_headers() -> dict[str, str]:
    # Cloudflare rejects urllib's default User-Agent. This names the tool
    # without pretending to be a browser. The Chrome window keeps its own.
    return {
        "Accept": "application/feed+json, application/json;q=0.9, */*;q=0.8",
        "User-Agent": "tsugi-media qa",
        QA_HEADER: QA_HEADER_VALUE,
    }


def apply_qa_header(headers: dict[str, str], url: str, origins: set[str] | list[str]) -> dict[str, str]:
    """Copy headers, adding the QA header only for the video server origin."""
    updated = dict(headers)
    if origin_of(url) not in set(origins):
        return updated
    for key in list(updated):
        if key.lower() == QA_HEADER.lower():
            del updated[key]
    updated[QA_HEADER] = QA_HEADER_VALUE
    return updated


def origin_of(url: str) -> str | None:
    parts = urlsplit((url or "").strip())
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return None
    host = parts.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    port = parts.port
    if port and not ((parts.scheme == "https" and port == 443) or (parts.scheme == "http" and port == 80)):
        return f"{parts.scheme}://{host}:{port}"
    return f"{parts.scheme}://{host}"


def redact_url(url: str) -> str:
    """Drop userinfo and sensitive query parameters before anything is printed."""
    if not url:
        return url
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"}:
        return url
    hostname = parts.hostname or ""
    if ":" in hostname:
        hostname = f"[{hostname}]"
    netloc = hostname
    if parts.port and not (
        (parts.scheme == "https" and parts.port == 443) or (parts.scheme == "http" and parts.port == 80)
    ):
        netloc = f"{hostname}:{parts.port}"
    query = parts.query
    if query:
        kept = []
        for piece in query.split("&"):
            name = piece.split("=", 1)[0]
            if _SENSITIVE_QUERY.search(unquote(name)):
                kept.append(f"{name}=REDACTED")
            else:
                kept.append(piece)
        query = "&".join(kept)
    return urlunsplit((parts.scheme, netloc, parts.path, query, ""))


def redact_text(text: str) -> str:
    return _URL_IN_TEXT.sub(lambda match: redact_url(match.group(0).rstrip(").,;")), text)


def sample_points(duration: float, *, sample: float = SAMPLE_SECONDS, end_lead: float = END_LEAD_SECONDS) -> list[SamplePoint]:
    """Positions for the default mode.

    A later position that falls inside the previous playback window is dropped.
    The last position that remains plays through to the end. Short videos
    collapse to a single play-through from the start.
    """
    if not math.isfinite(duration) or duration <= 0:
        return []
    if duration <= sample:
        return [SamplePoint("beginning", 0.0, True)]
    ceiling = max(0.0, duration - 0.25)
    candidates = [
        ("beginning", 0.0),
        ("25%", duration * 0.25),
        ("50%", duration * 0.50),
        ("75%", duration * 0.75),
        ("5s before end", max(0.0, duration - end_lead)),
    ]
    kept: list[SamplePoint] = []
    for label, raw in candidates:
        target = min(max(0.0, raw), ceiling)
        if kept and target <= kept[-1].seconds + sample:
            continue
        kept.append(SamplePoint(label, target, False))
    if not kept:
        return [SamplePoint("beginning", 0.0, True)]
    last = kept[-1]
    kept[-1] = SamplePoint(last.label, last.seconds, True)
    return kept


def points_for_mode(mode: str, duration: float) -> list[SamplePoint]:
    if mode == "quick":
        return [SamplePoint("beginning", 0.0, False)]
    if mode == "full":
        return [SamplePoint("beginning", 0.0, True)]
    return sample_points(duration)


def judge_captions(tracks: list[CaptionTrack], *, require: bool) -> tuple[list[str], list[str]]:
    """Failures and warnings for the caption tracks advertised on the page.

    A missing track is a warning, matching tv check, unless require is set.
    A track that was advertised and then failed to load, or loaded with no
    usable cues, is a failure either way.
    """
    failures: list[str] = []
    warnings: list[str] = []
    if not tracks:
        message = "Missing captions"
        if require:
            failures.append(message)
        else:
            warnings.append(message)
        return failures, warnings
    for track in tracks:
        name = track.language or track.label or "unknown"
        # Cues are the proof the file loaded. Chrome can leave readyState at
        # NONE while track.cues is already populated.
        if track.cues > 0:
            if not _cue_span_ok(track):
                failures.append(f"Caption cues have invalid timestamps ({name})")
            continue
        if track.ready_state == 3:
            failures.append(f"Caption track failed to load ({name})")
        elif track.ready_state != 2:
            failures.append(f"Caption track did not load ({name})")
        else:
            failures.append(f"Caption track has no cues ({name})")
    return failures, warnings


def caption_summary(tracks: list[CaptionTrack]) -> str:
    if not tracks:
        return "Captions none"
    parts = []
    for track in tracks:
        lang = track.language or track.label or "unknown"
        span = ""
        if track.first is not None and track.last is not None:
            span = f" ({track.first:.3f}-{track.last:.3f})"
        parts.append(f"{lang}, {track.cues} cues{span}")
    return "Captions " + "; ".join(parts)


def classify(failures: list[str], warnings: list[str]) -> str:
    if failures:
        return "fail"
    if warnings:
        return "warn"
    return "pass"


def exit_code(*, results: list[VideoResult], error: str | None, interrupted: bool) -> int:
    if interrupted:
        return 130
    if error:
        return 2
    if not results or any(result.status == "fail" for result in results):
        return 1
    return 0


def load_catalog(
    url: str,
    *,
    timeout: float,
    transport: Callable[[str, dict[str, str], float], FetchResponse],
    on_page: Callable[[str], None] | None = None,
) -> Catalog:
    first = _require_http_url(url, "Catalog URL")
    seen: set[str] = set()
    page_url = first
    items: list[CatalogItem] = []
    title = ""
    home: str | None = None
    pages = 0
    origins: list[str] = []
    while page_url:
        normalized = urldefrag(page_url).url
        if normalized in seen:
            raise CatalogError(f"Catalog next_url repeated {redact_url(page_url)}")
        if pages >= MAX_CATALOG_PAGES:
            raise CatalogError(f"Catalog next_url did not end after {MAX_CATALOG_PAGES} pages")
        seen.add(normalized)
        if on_page:
            on_page(page_url)
        response = transport(page_url, catalog_headers(), timeout)
        if response.status >= 400 or response.status < 200:
            raise CatalogError(f"Catalog request failed: HTTP {response.status} {redact_url(page_url)}")
        for candidate in (page_url, response.url):
            origin = origin_of(candidate)
            if origin and origin not in origins:
                origins.append(origin)
        payload = _decode_json(response.body)
        page = _parse_feed(payload)
        pages += 1
        if pages == 1:
            title = page["title"]
            home = page["home_page_url"]
            origin = origin_of(home or "")
            if origin and origin not in origins:
                origins.append(origin)
        items.extend(_parse_items(page["items"], len(items)))
        nxt = page["next_url"]
        if not nxt:
            break
        page_url = _require_http_url(urljoin(response.url or page_url, nxt), "Catalog next_url")
    if not title:
        raise CatalogError("Catalog is missing a title")
    return Catalog(
        url=first,
        title=title,
        home_page_url=home,
        items=items,
        pages=pages,
        origins=origins,
    )


def urllib_transport(url: str, headers: dict[str, str], timeout: float) -> FetchResponse:
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return FetchResponse(
                status=getattr(response, "status", 200),
                body=response.read(),
                url=response.geturl(),
                content_type=response.headers.get("Content-Type", ""),
            )
    except urllib.error.HTTPError as exc:
        body = exc.read() if exc.fp is not None else b""
        content_type = exc.headers.get("Content-Type", "") if exc.headers else ""
        return FetchResponse(status=exc.code, body=body, url=url, content_type=content_type)
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise CatalogError(f"Could not fetch catalog: {reason}") from exc


def select_work(catalog: Catalog, *, match: str | None, limit: int | None) -> Plan:
    matched = [item for item in catalog.items if _matches(item, match)]
    if not catalog.items:
        return Plan([], 0, f"Catalog {catalog.title} has no videos.")
    if not matched:
        return Plan([], len(catalog.items), f"No videos match {match!r}.")
    selected: list[WorkItem] = []
    seen: set[str] = set()
    tested = 0
    for item in matched:
        if limit is not None and tested >= limit:
            break
        if not item.valid:
            selected.append(
                WorkItem(
                    index=item.index,
                    identifier=item.identifier,
                    title=item.title or "(untitled)",
                    url=item.url,
                    feed_id=item.feed_id,
                    action="invalid",
                    failures=list(item.problems),
                )
            )
            continue
        if item.url in seen:
            selected.append(
                WorkItem(
                    index=item.index,
                    identifier=item.identifier,
                    title=item.title,
                    url=item.url,
                    feed_id=item.feed_id,
                    action="duplicate",
                    warnings=["Duplicate URL; not tested again"],
                )
            )
            continue
        seen.add(item.url)
        selected.append(
            WorkItem(
                index=item.index,
                identifier=item.identifier,
                title=item.title,
                url=item.url,
                feed_id=item.feed_id,
                action="test",
                warnings=list(item.warnings),
            )
        )
        tested += 1
    if not selected:
        return Plan([], len(catalog.items), f"Catalog {catalog.title} has no videos.")
    return Plan(selected, len(catalog.items), None)


def result_from_work(item: WorkItem) -> VideoResult:
    warnings = list(item.warnings)
    failures = list(item.failures)
    return VideoResult(
        identifier=item.identifier,
        title=item.title,
        url=item.url,
        status=classify(failures, warnings),
        elapsed=0.0,
        index=item.index,
        feed_id=item.feed_id,
        warnings=warnings,
        failures=failures,
    )


def media_kind(url: str) -> str:
    path = unquote(urlsplit(url).path).lower()
    name = path.rsplit("/", 1)[-1]
    if path.endswith(".m3u8"):
        return "playlist"
    if path.endswith(".vtt") or path.endswith(".srt"):
        return "caption"
    if "init" in name and path.endswith((".mp4", ".m4s", ".cmft", ".cmfi")):
        return "init"
    if path.endswith((".ts", ".m4s", ".mp4", ".m4v", ".aac", ".m4a", ".cmfv", ".cmfa", ".mp3", ".webm")):
        return "segment"
    if path.endswith(".js") and not path.endswith(".js.map"):
        return "script"
    return ""


def is_ignorable_url(url: str) -> bool:
    parts = urlsplit(url)
    path = unquote(parts.path).lower()
    name = path.rsplit("/", 1)[-1]
    if "favicon" in name or name in {"robots.txt", "apple-touch-icon.png", "apple-touch-icon-precomposed.png"}:
        return True
    host = (parts.hostname or "").lower()
    ignored = (
        "google-analytics.com",
        "googletagmanager.com",
        "doubleclick.net",
        "google-analytics.com",
        "plausible.io",
        "segment.io",
        "segment.com",
        "hotjar.com",
        "fonts.googleapis.com",
        "fonts.gstatic.com",
    )
    return any(host == item or host.endswith("." + item) for item in ignored)


def is_expected_csp(url: str = "", text: str = "") -> bool:
    """The player CSP blocks Cloudflare's analytics beacon on every page.

    That block is expected. A content-security-policy error for any other script
    is still reported.
    """
    if url and _insights_beacon(url):
        return True
    lowered = text.lower()
    if "static.cloudflareinsights.com" not in lowered or "beacon.min.js" not in lowered:
        return False
    return (
        "content-security-policy" in lowered
        or "content security policy" in lowered
        or "script-src" in lowered
    )


def _insights_beacon(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host != "static.cloudflareinsights.com" and not host.endswith(".static.cloudflareinsights.com"):
        return False
    return "beacon.min.js" in unquote(parts.path).lower()


def problem_message(*, status: int | None, error: str | None, kind: str, label: str | None) -> str:
    what = {
        "playlist": "media playlist",
        "segment": "media segment",
        "caption": "caption file",
        "init": "initialization segment",
        "script": "player script",
    }.get(kind, "media resource")
    where = f" at {label}" if label and kind == "segment" else ""
    if status:
        return f"HTTP {status} on {what}{where}"
    reason = error or "request failed"
    return f"Network error on {what}{where}: {reason}"


def is_abort(error: str) -> bool:
    text = error.lower()
    return "aborted" in text or "cancelled" in text or "canceled" in text


def format_media_error(code: int | None, message: str) -> str:
    names = {1: "aborted", 2: "network", 3: "decode", 4: "source not supported"}
    name = names.get(code or 0, "unknown")
    text = f"Media error {code} ({name})"
    if message:
        text += f": {message}"
    return text


def display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return str(path)


def safe_filename(identifier: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", identifier).strip("._")
    return (cleaned or "video")[:80]


def format_clock(seconds: float) -> str:
    whole = max(0, int(seconds))
    if whole < 60:
        return f"{whole}s"
    minutes, secs = divmod(whole, 60)
    if minutes < 60:
        return f"{minutes}m{secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m{secs:02d}s"


# Cloudflare's CF-Cache-Status. Hits were served from the edge. Origin fetches
# were not. DYNAMIC and BYPASS never consulted the cache, so they stay out of
# the hit rate.
_CACHE_HITS = {"HIT", "STALE", "REVALIDATED", "UPDATING"}
_CACHE_ORIGIN = {"MISS", "EXPIRED"}
_CACHE_STATUS_ORDER = (
    "HIT",
    "MISS",
    "EXPIRED",
    "STALE",
    "REVALIDATED",
    "UPDATING",
    "BYPASS",
    "DYNAMIC",
)
_CACHE_KIND_ORDER = ("playlist", "segment", "init", "caption", "script", "page")
_CACHE_QUIET_KINDS = {"page", "script", "stylesheet", "image", "font", "xhr", "fetch", "other"}
_CACHE_QUIET_STATUSES = {"DYNAMIC", "BYPASS"}


def normalize_cache_status(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip().upper()
    if not text or len(text) > 24:
        return None
    if not all(ch.isalnum() or ch in "-_" for ch in text):
        return None
    return text


def parse_age(value: str | None) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text.isdigit():
        return None
    number = int(text)
    if number > 10 * 365 * 24 * 3600:
        return None
    return number


def parse_content_length(value: str | None) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text.isdigit():
        return None
    return int(text)


def cache_kind(url: str, resource_type: str = "") -> str:
    kind = media_kind(url)
    if kind:
        return kind
    name = (resource_type or "").lower()
    if name in {"document"}:
        return "page"
    if name in {"stylesheet", "script", "image", "font", "media", "fetch", "xhr"}:
        return name
    return "other"


def cache_annotation(status: str | None, age: int | None) -> str:
    """Suffix for a debug request line. Empty when Cloudflare sent no status."""
    normalized = normalize_cache_status(status)
    if not normalized:
        return ""
    text = f" {normalized}"
    if age is not None and normalized in _CACHE_HITS:
        text += f" age={age}s"
    return text


def note_cache(
    cache: dict[str, Any],
    *,
    kind: str,
    status: str | None,
    age: int | None = None,
    size: int | None = None,
) -> None:
    """Record one same-origin response. status is None when the header is absent."""
    cache.setdefault("by_kind", {})
    cache.setdefault("age", {})
    cache.setdefault("bytes", {})
    cache.setdefault("observed", 0)
    cache.setdefault("unmarked", 0)
    if not status:
        cache["unmarked"] += 1
        return
    cache["observed"] += 1
    counts = cache["by_kind"].setdefault(kind or "other", {})
    counts[status] = counts.get(status, 0) + 1
    if age is not None and status in _CACHE_HITS:
        ages = cache["age"].setdefault(kind or "other", {})
        ages["min"] = age if "min" not in ages else min(ages["min"], age)
        ages["max"] = age if "max" not in ages else max(ages["max"], age)
    if size is not None and size >= 0:
        sizes = cache["bytes"].setdefault(kind or "other", {})
        sizes[status] = sizes.get(status, 0) + size


def aggregate_cache(results: list[VideoResult]) -> dict[str, Any]:
    total: dict[str, Any] = {"by_kind": {}, "age": {}, "bytes": {}, "observed": 0, "unmarked": 0}
    for result in results:
        part = result.cache
        if not part:
            continue
        total["observed"] += int(part.get("observed") or 0)
        total["unmarked"] += int(part.get("unmarked") or 0)
        for kind, counts in (part.get("by_kind") or {}).items():
            bucket = total["by_kind"].setdefault(kind, {})
            for status, count in counts.items():
                bucket[status] = bucket.get(status, 0) + int(count)
        for kind, ages in (part.get("age") or {}).items():
            dest = total["age"].setdefault(kind, {})
            if "min" in ages:
                dest["min"] = ages["min"] if "min" not in dest else min(dest["min"], ages["min"])
            if "max" in ages:
                dest["max"] = ages["max"] if "max" not in dest else max(dest["max"], ages["max"])
        for kind, sizes in (part.get("bytes") or {}).items():
            dest = total["bytes"].setdefault(kind, {})
            for status, size in sizes.items():
                dest[status] = dest.get(status, 0) + int(size)
    return total


def format_cache_line(cache: dict[str, Any] | None) -> str | None:
    rows = cache_detail_rows(cache)
    if not rows:
        return None
    if len(rows) == 1 and rows[0].startswith("CF-Cache-Status"):
        return f"Cache  {rows[0]}"
    return "Cache  " + " · ".join(rows)


def cache_summary_rows(results: list[VideoResult]) -> list[str]:
    return cache_detail_rows(aggregate_cache(results))


def cache_detail_rows(cache: dict[str, Any] | None) -> list[str]:
    if not cache:
        return []
    by_kind = cache.get("by_kind") or {}
    visible = []
    for kind in _ordered_kinds(by_kind):
        counts = by_kind[kind]
        if _quiet_kind(kind, counts):
            continue
        visible.append(_format_cache_kind(kind, counts, (cache.get("age") or {}).get(kind), (cache.get("bytes") or {}).get(kind)))
    if visible:
        return visible
    unmarked = int(cache.get("unmarked") or 0)
    if unmarked:
        noun = "response" if unmarked == 1 else "responses"
        return [f"CF-Cache-Status was not on {unmarked} {noun}"]
    return []


def _summary_cache(results: list[VideoResult]) -> dict[str, Any] | None:
    merged = aggregate_cache(results)
    if not merged["observed"] and not merged["unmarked"] and not merged["by_kind"]:
        return None
    return merged


def _ordered_kinds(by_kind: dict[str, Any]) -> list[str]:
    ordered = [kind for kind in _CACHE_KIND_ORDER if kind in by_kind]
    ordered.extend(sorted(kind for kind in by_kind if kind not in _CACHE_KIND_ORDER))
    return ordered


def _quiet_kind(kind: str, counts: dict[str, int]) -> bool:
    if kind not in _CACHE_QUIET_KINDS:
        return False
    return all(status in _CACHE_QUIET_STATUSES or not count for status, count in counts.items())


def _format_cache_kind(
    kind: str,
    counts: dict[str, int],
    age: dict[str, int] | None,
    sizes: dict[str, int] | None,
) -> str:
    pieces = []
    seen: set[str] = set()
    for status in _CACHE_STATUS_ORDER:
        count = int(counts.get(status) or 0)
        if count:
            pieces.append(f"{count} {status.lower()}")
            seen.add(status)
    for status in sorted(counts):
        if status in seen:
            continue
        count = int(counts.get(status) or 0)
        if count:
            pieces.append(f"{count} {status.lower()}")
    notes = []
    cached = sum(int(counts.get(status) or 0) for status in _CACHE_HITS)
    origin = sum(int(counts.get(status) or 0) for status in _CACHE_ORIGIN)
    if cached + origin > 0 and origin > 0:
        notes.append(f"{round(100 * cached / (cached + origin))}% hit")
    age_text = _format_age_range(age)
    if age_text:
        notes.append(age_text)
    missed = _origin_bytes(sizes) if origin else ""
    if missed:
        notes.append(f"{missed} missed")
    suffix = f" ({', '.join(notes)})" if notes else ""
    return f"{kind} {', '.join(pieces)}{suffix}"


def _format_age_range(age: dict[str, int] | None) -> str:
    if not age or "min" not in age or "max" not in age:
        return ""
    if age["min"] == age["max"]:
        return f"age {format_clock(age['min'])}"
    return f"age {format_clock(age['min'])}-{format_clock(age['max'])}"


def _origin_bytes(sizes: dict[str, int] | None) -> str:
    if not sizes:
        return ""
    total = sum(int(sizes.get(status) or 0) for status in _CACHE_ORIGIN)
    if total <= 0:
        return ""
    return format_bytes(total)


def format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size}B"
    if size < 1024 * 1024:
        return f"{round(size / 1024)}KB"
    value = size / (1024 * 1024)
    if value >= 10:
        return f"{round(value)}MB"
    return f"{value:.1f}MB"


def video_heading(number: int, total: int, identifier: str, when: datetime | None = None) -> str:
    """Start line for one video, with the local wall clock."""
    moment = when.astimezone() if when is not None else datetime.now().astimezone()
    return f"[{number}/{total}] {identifier}  {moment.strftime('%Y-%m-%d %H:%M:%S')}"


def summary_lines(
    *,
    title: str | None,
    results: list[VideoResult],
    elapsed: float,
    error: str | None,
    note: str | None,
    diagnostics_file: str | None = None,
) -> list[str]:
    passed = sum(1 for result in results if result.status == "pass")
    warnings = sum(1 for result in results if result.status == "warn")
    failed = sum(1 for result in results if result.status == "fail")
    rows = [
        ("Collection:", title or ""),
        ("Videos tested:", str(len(results))),
        ("Passed:", str(passed)),
        ("Warnings:", str(warnings)),
        ("Failed:", str(failed)),
        ("Elapsed:", format_clock(elapsed)),
    ]
    if error:
        rows.append(("Error:", error))
    if note:
        rows.append(("Note:", note))
    lines = ["=" * 60, "QA SUMMARY", "=" * 60, ""]
    for label, value in rows:
        lines.append(f"{label:<18}{value}")
    cache_rows = cache_summary_rows(results)
    if cache_rows:
        lines.append(f"{'Cache:':<18}{cache_rows[0]}")
        for extra in cache_rows[1:]:
            lines.append(f"{'':<18}{extra}")
    lines.append("")
    for result in results:
        if result.status != "warn":
            continue
        for message in result.warnings:
            lines.append(f"WARN  {result.identifier}  {message}")
    if any(result.status == "warn" for result in results):
        lines.append("")
    for result in results:
        if result.status != "fail":
            continue
        messages = result.failures or ["Failed"]
        lines.append(f"FAIL  {result.identifier}  {messages[0]}")
        for extra in messages[1:]:
            lines.append(f"      {extra}")
        if result.url:
            lines.append(f"      {redact_url(result.url)}")
        lines.append("")
    lines.extend(
        diagnostic_summary_lines(
            aggregate_diagnostics(results, elapsed),
            path=diagnostics_file,
        )
    )
    lines.append("=" * 60)
    return lines


class Report:
    def __init__(self, config: QaConfig) -> None:
        self.config = config
        self.started = datetime.now(timezone.utc)
        self.catalog: Catalog | None = None
        self.browser: str | None = None
        self.results: list[VideoResult] = []
        self.error: str | None = None
        self.interrupted = False

    def payload(self, elapsed: float, *, final: bool) -> dict[str, Any]:
        catalog = self.catalog
        return {
            "catalog": {
                "url": redact_url(catalog.url) if catalog else redact_url(self.config.catalog),
                "title": catalog.title if catalog else None,
                "home_page_url": redact_url(catalog.home_page_url) if catalog and catalog.home_page_url else None,
                "pages": catalog.pages if catalog else 0,
                "items": len(catalog.items) if catalog else 0,
                "origins": list(catalog.origins) if catalog else [],
            },
            "browser": {
                "channel": "chrome",
                "version": self.browser,
                "headless": not self.config.headed,
            },
            "started_at": self.started.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "finished_at": _now() if final else None,
            "interrupted": self.interrupted,
            "configuration": {
                "mode": self.config.mode,
                "timeout_seconds": self.config.timeout,
                "limit": self.config.limit,
                "match": self.config.match,
                "require_captions": self.config.require_captions,
                "verbose": self.config.verbose,
                "debug": self.config.debug,
                "headed": self.config.headed,
                "artifacts": self.config.artifacts,
                "qa_header": {"name": QA_HEADER, "value": QA_HEADER_VALUE},
            },
            "summary": {
                "tested": len(self.results),
                "passed": sum(1 for result in self.results if result.status == "pass"),
                "warnings": sum(1 for result in self.results if result.status == "warn"),
                "failed": sum(1 for result in self.results if result.status == "fail"),
                "elapsed_seconds": _round(elapsed),
                "cache": _summary_cache(self.results),
            },
            "results": [result.as_dict() for result in self.results],
            "error": self.error,
        }

    def write(self, started_mono: float, *, final: bool = False) -> None:
        if not self.config.report:
            return
        path = Path(self.config.report)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        text = json.dumps(self.payload(time.monotonic() - started_mono, final=final), indent=2) + "\n"
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)


def print_summary(report: Report, started_mono: float, *, note: str | None) -> None:
    title = report.catalog.title if report.catalog else None
    diagnostics_file = _write_diagnostics_summary(report, started_mono)
    lines = summary_lines(
        title=title,
        results=report.results,
        elapsed=time.monotonic() - started_mono,
        error=report.error,
        note=note,
        diagnostics_file=diagnostics_file,
    )
    emit()
    for line in lines:
        emit(line)


def emit(text: str = "") -> None:
    print(text, flush=True)


def complain(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _print_result(result: VideoResult, *, verbose: bool = False) -> None:
    from tvutil.qa_diag import failure_lines

    label = result.status.upper()
    message = ""
    if result.failures:
        message = f"  {result.failures[0]}"
    elif result.warnings:
        message = f"  {result.warnings[0]}"
    if verbose:
        cache_line = format_cache_line(result.cache)
        if cache_line:
            emit(f"  {cache_line}")
    emit(f"  {label} {result.elapsed:.2f}s{message}")
    if result.status == "fail" and result.diagnostics:
        paths = [result.screenshot, result.diagnostics_path, result.page_path]
        for line in failure_lines(result.diagnostics, [path for path in paths if path]):
            emit(line)
    elif result.screenshot:
        emit(f"      {result.screenshot}")
    emit()


def _write_diagnostics_summary(report: Report, started_mono: float) -> str | None:
    """Rewrite qa-results/summary.json. A write failure does not change the exit code."""
    if not report.results and not report.interrupted:
        return None
    try:
        directory = Path(report.config.artifacts)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "summary.json"
        elapsed = time.monotonic() - started_mono
        catalog = report.catalog
        payload = {
            "diagnostics_version": 1,
            "catalog": {
                "url": redact_url(catalog.url) if catalog else redact_url(report.config.catalog),
                "title": catalog.title if catalog else None,
            },
            "browser": report.browser,
            "started_at": report.started.astimezone().isoformat(timespec="seconds"),
            "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "interrupted": report.interrupted,
            "elapsed_seconds": _round(elapsed),
            "summary": {
                "tested": len(report.results),
                "passed": sum(1 for result in report.results if result.status == "pass"),
                "warnings": sum(1 for result in report.results if result.status == "warn"),
                "failed": sum(1 for result in report.results if result.status == "fail"),
                "cache": _summary_cache(report.results),
            },
            "diagnostics": aggregate_diagnostics(report.results, elapsed),
            "results": [result.as_dict() for result in report.results],
            "error": report.error,
        }
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, path)
        return display_path(path)
    except Exception as exc:
        complain(f"Could not write diagnostics summary: {exc}")
        return None


def _parse_feed(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise CatalogError("Catalog is not a JSON object")
    version = data.get("version")
    if not isinstance(version, str) or not version.strip().startswith("https://jsonfeed.org/version/1"):
        raise CatalogError("Catalog version is not JSON Feed 1.x")
    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        raise CatalogError("Catalog is missing a title")
    items = data.get("items")
    if not isinstance(items, list):
        raise CatalogError("Catalog is missing an items array")
    home = data.get("home_page_url")
    if home is not None and not isinstance(home, str):
        raise CatalogError("Catalog home_page_url is not a string")
    nxt = data.get("next_url")
    if nxt is not None and not isinstance(nxt, str):
        raise CatalogError("Catalog next_url is not a string")
    if isinstance(nxt, str):
        nxt = nxt.strip() or None
    return {
        "title": title.strip(),
        "home_page_url": home.strip() if isinstance(home, str) and home.strip() else None,
        "next_url": nxt,
        "items": items,
    }


def _parse_items(raw_items: list[Any], already: int) -> list[CatalogItem]:
    parsed: list[CatalogItem] = []
    for offset, raw in enumerate(raw_items):
        parsed.append(_parse_item(raw, already + offset + 1))
    return parsed


def _parse_item(raw: Any, index: int) -> CatalogItem:
    if not isinstance(raw, dict):
        return CatalogItem(
            index=index,
            identifier=f"item-{index}",
            title="(malformed)",
            url="",
            feed_id=None,
            valid=False,
            problems=[f"Item {index} is not an object"],
        )
    url = raw.get("url")
    title = raw.get("title")
    feed_id = raw.get("id") if isinstance(raw.get("id"), str) and raw.get("id").strip() else None
    problems: list[str] = []
    warnings: list[str] = []
    playable = isinstance(url, str) and urlsplit(url.strip()).scheme in {"http", "https"} and bool(urlsplit(url.strip()).netloc)
    if not isinstance(url, str) or not url.strip():
        problems.append(f"Item {index} is missing a url")
    elif not playable:
        problems.append(f"Item {index} url is not http(s)")
    display = title.strip() if isinstance(title, str) and title.strip() else "(untitled)"
    if not isinstance(title, str) or not title.strip():
        warnings.append("Missing title")
    if feed_id is None:
        warnings.append("Missing id")
    identifier = _identifier(url if isinstance(url, str) else "", feed_id, index)
    if problems:
        return CatalogItem(
            index=index,
            identifier=identifier,
            title=display,
            url=url.strip() if isinstance(url, str) else "",
            feed_id=feed_id,
            valid=False,
            problems=problems,
        )
    return CatalogItem(
        index=index,
        identifier=identifier,
        title=display,
        url=url.strip(),
        feed_id=feed_id,
        valid=True,
        warnings=warnings,
    )


def _identifier(url: str, feed_id: str | None, index: int) -> str:
    if url:
        segment = unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
        if segment:
            return segment
    if feed_id:
        if "://" in feed_id:
            return _identifier(feed_id, None, index)
        return feed_id.strip()
    return f"item-{index}"


def _matches(item: CatalogItem, match: str | None) -> bool:
    if not match:
        return True
    haystack = f"{item.url}\n{item.title}".casefold()
    return match.casefold() in haystack


def _require_http_url(url: str, what: str) -> str:
    text = (url or "").strip()
    parts = urlsplit(text)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise CatalogError(f"{what} must be an http(s) URL")
    return text


def _decode_json(body: bytes) -> Any:
    text = body.decode("utf-8-sig", errors="replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise CatalogError(f"Catalog is not valid JSON ({exc.msg})") from exc


def _cue_span_ok(track: CaptionTrack) -> bool:
    if track.first is None or track.last is None:
        return False
    if not math.isfinite(track.first) or not math.isfinite(track.last):
        return False
    return track.first >= 0 and track.last >= track.first


def _round(value: float | None) -> float | None:
    if value is None:
        return None
    return round(float(value), 3)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return text.strip()
