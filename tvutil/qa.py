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
    screenshot: str | None = None
    log_path: str | None = None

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
            "artifacts": {"screenshot": self.screenshot, "log": self.log_path},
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
            emit(f"[{number}/{len(plan.items)}] {item.identifier}")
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
            _print_result(result)
            report.write(started, final=False)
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


def summary_lines(
    *,
    title: str | None,
    results: list[VideoResult],
    elapsed: float,
    error: str | None,
    note: str | None,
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
    lines = summary_lines(
        title=title,
        results=report.results,
        elapsed=time.monotonic() - started_mono,
        error=report.error,
        note=note,
    )
    emit()
    for line in lines:
        emit(line)


def emit(text: str = "") -> None:
    print(text, flush=True)


def complain(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _print_result(result: VideoResult) -> None:
    label = result.status.upper()
    message = ""
    if result.failures:
        message = f"  {result.failures[0]}"
    elif result.warnings:
        message = f"  {result.warnings[0]}"
    emit(f"  {label} {result.elapsed:.2f}s{message}")
    if result.screenshot:
        emit(f"      {result.screenshot}")
    emit()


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
