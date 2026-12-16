"""Diagnostic records for one tv qa video.

Playwright listeners in qa_browser feed a NetworkLog. This module turns
those notes into the failure files and the end-of-run summary. It does not
decide whether a video passed, and it does not talk to the network.

Cookies, authorization headers, and the QA header are never stored.
URLs should already be redacted by the caller.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Callable
from urllib.parse import urlsplit

DIAGNOSTICS_VERSION = 1
MAX_REQUESTS = 4000
HTML_LIMIT = 500_000

_HEADER_FIELDS = {
    "content-type": "content_type",
    "cf-ray": "cf_ray",
    "cf-cache-status": "cf_cache_status",
    "cf-mitigated": "cf_mitigated",
    "age": "age",
    "server": "server",
    "retry-after": "retry_after",
}
_DROPPED_HEADERS = {
    "cookie",
    "set-cookie",
    "authorization",
    "proxy-authorization",
    "x-tsugi-media-qa",
    "x-tsugi-qa-secret",
}
_PHASE_ORDER = ("open", "metadata", "captions", "beginning", "25%", "50%", "75%", "5s before end")
_HTML_MARKERS = (
    "cf-browser-verification",
    "challenge-platform",
    "/cdn-cgi/challenge-platform/",
    "challenges.cloudflare.com",
    "enable javascript and cookies to continue",
    "cf-challenge-running",
    "checking your browser before accessing",
)
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(authorization|proxy-authorization|cookie|set-cookie|x-tsugi-qa-secret)\b"
    r"(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|\S+)"
)
_PRIVATE_DIAGNOSTIC_KEYS = {"request_starts"}


def diagnostic_header_fields(headers: dict | None) -> dict[str, Any]:
    """Keep the response fields that explain a Cloudflare or origin failure.

    Everything else is dropped, including cookies and the QA header.
    """
    found: dict[str, Any] = {
        "content_type": None,
        "cf_ray": None,
        "cf_cache_status": None,
        "cf_mitigated": None,
        "age": None,
        "server": None,
        "retry_after": None,
    }
    if not headers:
        return found
    for raw_key, raw_value in headers.items():
        key = str(raw_key).strip().lower()
        if key in _DROPPED_HEADERS or key not in _HEADER_FIELDS:
            continue
        text = " ".join(str(raw_value).split())
        dest = _HEADER_FIELDS[key]
        if dest == "age":
            found["age"] = _parse_age(text)
        elif dest == "content_type":
            found["content_type"] = (text.split(";", 1)[0].strip()[:120] or None)
        elif dest == "cf_cache_status":
            found["cf_cache_status"] = text.upper()[:24] or None
        elif dest == "retry_after":
            found["retry_after"] = text[:40] or None
        elif dest == "server":
            found["server"] = text[:80] or None
        else:
            found[dest] = text[:180] or None
    return found


def cloudflare_colo(ray: str | None) -> str | None:
    """The airport code on the end of a CF-Ray, such as EWR in 'abcd-EWR'."""
    if not ray or "-" not in str(ray):
        return None
    suffix = str(ray).rsplit("-", 1)[-1].strip().upper()
    if len(suffix) == 3 and suffix.isalpha():
        return suffix
    return None


def cloudflare_challenge(
    *,
    requests: list[dict],
    title: str = "",
    page_url: str = "",
    html: str = "",
) -> dict[str, Any]:
    """Decide whether Cloudflare served a challenge or block page.

    A normal cached response from Cloudflare is not a challenge. The signal
    is cf-mitigated, a challenge URL, or the interstitial's own title and markup.
    """
    reasons: list[str] = []
    for request in requests:
        mitigated = request.get("cf_mitigated")
        if not mitigated:
            continue
        where = request.get("path") or request.get("url") or "response"
        reasons.append(f"cf-mitigated: {mitigated} on {where}")
        break
    title_text = " ".join((title or "").split())
    lowered = title_text.lower()
    if "just a moment" in lowered or "attention required" in lowered:
        reasons.append(f"title: {title_text[:120]}")
    url_text = (page_url or "").lower()
    if "challenges.cloudflare.com" in url_text or "/cdn-cgi/challenge-platform/" in url_text:
        reasons.append("page url is a Cloudflare challenge")
    haystack = (html or "").lower()
    for marker in _HTML_MARKERS:
        if marker in haystack:
            reasons.append(f"page contains {marker}")
            break
    unique: list[str] = []
    for reason in reasons:
        if reason not in unique:
            unique.append(reason)
    return {"detected": bool(unique), "reasons": unique[:8]}


def request_path(url: str) -> str:
    parts = urlsplit(url or "")
    path = parts.path or "/"
    if parts.query:
        return f"{path}?{parts.query}"
    return path


def peak_in_window(starts: list[float], window: float) -> int:
    """Most request starts that fall inside any span of `window` seconds."""
    if not starts or window <= 0:
        return 0
    ordered = sorted(float(item) for item in starts)
    best = 0
    left = 0
    for right, moment in enumerate(ordered):
        while moment - ordered[left] > window:
            left += 1
        best = max(best, right - left + 1)
    return best


def page_html(html: str | None, *, error: str | None, redact: Callable[[str], str]) -> str:
    """DOM text safe to write next to a screenshot. Bounded, with secrets removed."""
    if not html:
        detail = redact(error or "page content was not available")
        return f"<!-- {detail} -->\n"
    text = _SECRET_ASSIGNMENT.sub(r"\1\2REDACTED", redact(html))
    if len(text) > HTML_LIMIT:
        text = text[:HTML_LIMIT] + "\n<!-- truncated -->\n"
    if not text.endswith("\n"):
        text += "\n"
    return text


def browser_snapshot(raw: dict | None, *, error: str | None = None) -> dict[str, Any]:
    """Normalize the page probe. Missing fields stay empty instead of raising."""
    info = raw if isinstance(raw, dict) else {}
    video_raw = info.get("video") if isinstance(info.get("video"), dict) else None
    video = None
    if video_raw is not None:
        video = {
            "current_time": _number(video_raw.get("currentTime")),
            "duration": _number(video_raw.get("duration")),
            "paused": bool(video_raw.get("paused")),
            "ended": bool(video_raw.get("ended")),
            "seeking": bool(video_raw.get("seeking")),
            "ready_state": _int_or_none(video_raw.get("readyState")),
            "network_state": _int_or_none(video_raw.get("networkState")),
            "buffered": _buffered(video_raw.get("buffered")),
            "error_code": _int_or_none(video_raw.get("errorCode")),
            "error_message": _clip(video_raw.get("errorMessage"), 300),
            "current_src": _clip(video_raw.get("currentSrc"), 500),
        }
    hls_errors = []
    for item in (info.get("hlsErrors") or [])[:20]:
        if not isinstance(item, dict):
            continue
        hls_errors.append(
            {
                "type": _clip(item.get("type"), 80),
                "details": _clip(item.get("details"), 120),
                "fatal": bool(item.get("fatal")),
                "message": _clip(item.get("message"), 300),
            }
        )
    return {
        "title": _clip(info.get("title"), 200),
        "url": _clip(info.get("url"), 500),
        "ready_state": _clip(info.get("readyState"), 40),
        "video": video,
        "hls_errors": hls_errors,
        "error": _clip(error, 300) or None,
    }


def publish_diagnostics(diagnostics: dict | None) -> dict | None:
    """Drop request-start timestamps from anything written per video.

    The run summary uses them to compute peaks, then leaves them out of the file.
    """
    if not diagnostics:
        return None
    return {key: value for key, value in diagnostics.items() if key not in _PRIVATE_DIAGNOSTIC_KEYS}


def failure_lines(diagnostics: dict, paths: list[str]) -> list[str]:
    """The short block printed under a failed video."""
    http_errors = list(diagnostics.get("http_errors") or [])
    network_failures = [
        item for item in (diagnostics.get("network_failures") or []) if not item.get("expected_cancel")
    ]
    outstanding = list(diagnostics.get("outstanding") or [])
    lines = [f"  HTTP errors: {len(http_errors)}"]
    lines.extend(f"    {_http_error_line(item)}" for item in http_errors[:10])
    if len(http_errors) > 10:
        lines.append(f"    ... and {len(http_errors) - 10} more")
    lines.append(f"  Network failures: {len(network_failures)}")
    lines.extend(f"    {_network_failure_line(item)}" for item in network_failures[:10])
    if len(network_failures) > 10:
        lines.append(f"    ... and {len(network_failures) - 10} more")
    lines.append(f"  Outstanding requests: {len(outstanding)}")
    lines.extend(f"    {_outstanding_line(item)}" for item in outstanding[:10])
    if len(outstanding) > 10:
        lines.append(f"    ... and {len(outstanding) - 10} more")
    lines.append(f"  Browser errors: {int(diagnostics.get('browser_errors') or 0)}")
    exceptions = int(diagnostics.get("js_exceptions") or 0)
    if exceptions:
        lines.append(f"  JavaScript exceptions: {exceptions}")
    cancellations = int(diagnostics.get("expected_cancellations") or 0)
    if cancellations:
        lines.append(f"  Expected cancellations: {cancellations}")
    challenge = diagnostics.get("cloudflare_challenge")
    if challenge:
        reasons = diagnostics.get("challenge_reasons") or []
        suffix = f" ({reasons[0]})" if reasons else ""
        lines.append(f"  Cloudflare challenge: detected{suffix}")
    else:
        lines.append("  Cloudflare challenge: not detected")
    lines.extend(f"  {path}" for path in paths if path)
    return lines


def aggregate_diagnostics(results: list[Any], elapsed: float) -> dict[str, Any]:
    """Roll per-video notes into the end-of-run counts."""
    phases: dict[str, int] = {}
    statuses: dict[str, int] = {}
    reasons: dict[str, int] = {}
    challenges = 0
    outstanding_tests = 0
    js_exceptions = 0
    browser_errors = 0
    starts: list[float] = []
    colos: dict[str, int] = {}
    slowest: list[dict] = []
    requests = 0
    for result in results:
        diagnostics = getattr(result, "diagnostics", None) or {}
        if getattr(result, "status", None) == "fail" and diagnostics:
            phase = str(diagnostics.get("phase") or "unknown")
            phases[phase] = phases.get(phase, 0) + 1
        for item in diagnostics.get("http_errors") or []:
            code = str(item.get("status"))
            statuses[code] = statuses.get(code, 0) + 1
        for item in diagnostics.get("network_failures") or []:
            if item.get("expected_cancel"):
                continue
            reason = str(item.get("error") or "request failed")
            reasons[reason] = reasons.get(reason, 0) + 1
        if diagnostics.get("cloudflare_challenge"):
            challenges += 1
        if getattr(result, "status", None) == "fail" and diagnostics.get("outstanding"):
            outstanding_tests += 1
        js_exceptions += int(diagnostics.get("js_exceptions") or 0)
        browser_errors += int(diagnostics.get("browser_errors") or 0)
        starts.extend(float(item) for item in (diagnostics.get("request_starts") or []))
        requests += int(diagnostics.get("request_count") or 0)
        for colo, count in (diagnostics.get("colos") or {}).items():
            colos[str(colo)] = colos.get(str(colo), 0) + int(count)
        slowest.extend(diagnostics.get("slowest") or [])
    slowest.sort(key=lambda item: float(item.get("elapsed_seconds") or 0), reverse=True)
    per_second = (requests / elapsed) if elapsed > 0 else 0.0
    return {
        "failures_by_phase": _ordered_counts(phases, _PHASE_ORDER),
        "http_errors_by_status": _status_counts(statuses),
        "network_failures_by_reason": _count_dict(reasons),
        "cloudflare_challenges": challenges,
        "tests_with_outstanding_requests": outstanding_tests,
        "javascript_exceptions": js_exceptions,
        "browser_errors": browser_errors,
        "requests": requests,
        "requests_per_second": round(per_second, 2),
        "peak_requests_1s": peak_in_window(starts, 1.0),
        "peak_requests_10s": peak_in_window(starts, 10.0),
        "cloudflare_data_centers": _count_dict(colos),
        "slowest_requests": slowest[:10],
    }


def diagnostic_summary_lines(aggregate: dict[str, Any], *, path: str | None = None) -> list[str]:
    lines = ["", "=" * 60, "DIAGNOSTICS", "=" * 60, ""]
    lines.append(_summary_row("Failures by phase:", _groups(aggregate.get("failures_by_phase"))))
    lines.append(_summary_row("HTTP errors:", _groups(aggregate.get("http_errors_by_status"))))
    lines.append(_summary_row("Network failures:", _groups(aggregate.get("network_failures_by_reason"))))
    lines.append(_summary_row("Cloudflare challenges:", str(aggregate.get("cloudflare_challenges") or 0)))
    lines.append(_summary_row("Outstanding at failure:", str(aggregate.get("tests_with_outstanding_requests") or 0)))
    lines.append(_summary_row("JavaScript exceptions:", str(aggregate.get("javascript_exceptions") or 0)))
    lines.append(_summary_row("Browser console errors:", str(aggregate.get("browser_errors") or 0)))
    requests = int(aggregate.get("requests") or 0)
    rate = float(aggregate.get("requests_per_second") or 0)
    peak_1 = int(aggregate.get("peak_requests_1s") or 0)
    peak_10 = int(aggregate.get("peak_requests_10s") or 0)
    lines.append(
        _summary_row("Requests:", f"{requests} ({rate:.2f}/s, peak {peak_1} in 1s, {peak_10} in 10s)")
    )
    lines.append(_summary_row("Cloudflare data centers:", _groups(aggregate.get("cloudflare_data_centers"))))
    slowest = aggregate.get("slowest_requests") or []
    if slowest:
        lines.append("Slowest requests:")
        lines.extend(f"  {_slow_line(item)}" for item in slowest)
    else:
        lines.append(_summary_row("Slowest requests:", "none"))
    if path:
        lines.append(_summary_row("Summary:", path))
    lines.append("")
    return lines


def failure_document(
    *,
    identification: dict[str, Any],
    failures: list[str],
    warnings: list[str],
    diagnostics: dict[str, Any],
    requests: list[dict],
    browser: dict[str, Any],
    console: list[dict],
    exceptions: list[dict],
) -> dict[str, Any]:
    """One failed video, complete enough to read without replaying it."""
    return {
        "diagnostics_version": DIAGNOSTICS_VERSION,
        "id": identification.get("id"),
        "index": identification.get("index"),
        "feed_id": identification.get("feed_id"),
        "title": identification.get("title"),
        "url": identification.get("url"),
        "status": "fail",
        "phase": diagnostics.get("phase"),
        "started_at": diagnostics.get("started_at"),
        "finished_at": diagnostics.get("finished_at"),
        "elapsed_seconds": identification.get("elapsed_seconds"),
        "timeout_seconds": identification.get("timeout_seconds"),
        "failures": list(failures),
        "warnings": list(warnings),
        "browser": browser,
        "console": list(console),
        "exceptions": list(exceptions),
        "cloudflare": {
            "challenge": bool(diagnostics.get("cloudflare_challenge")),
            "reasons": list(diagnostics.get("challenge_reasons") or []),
            "data_centers": dict(diagnostics.get("colos") or {}),
        },
        "requests": requests,
        "outstanding": list(diagnostics.get("outstanding") or []),
        "http_errors": list(diagnostics.get("http_errors") or []),
        "network_failures": list(diagnostics.get("network_failures") or []),
        "expected_cancellations": int(diagnostics.get("expected_cancellations") or 0),
        "truncated": bool(diagnostics.get("truncated")),
    }


class NetworkLog:
    """Requests for a single video. Frozen before the page is closed."""

    def __init__(self, *, wall_start: datetime, mono_start: float) -> None:
        self.wall_start = wall_start
        self.mono_start = mono_start
        self._records: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self.starts: list[float] = []
        self.truncated = False
        self.teardown = False
        self._frozen: dict[str, Any] | None = None

    def start(
        self,
        key: str,
        *,
        method: str,
        url: str,
        resource_type: str,
        now: float,
        phase: str,
        wall: float | None = None,
    ) -> None:
        if self.teardown or key in self._records:
            return
        if len(self._order) >= MAX_REQUESTS:
            self.truncated = True
            return
        self._order.append(key)
        self._records[key] = {
            "method": (method or "GET").upper()[:16],
            "url": url,
            "resource_type": (resource_type or "other").lower()[:32],
            "started": now,
            "phase": phase or "",
            "status": None,
            "error": None,
            "headers_at": None,
            "finished_at": None,
            "failed_at": None,
            "expected_cancel": False,
            "content_type": None,
            "cf_ray": None,
            "cf_cache_status": None,
            "cf_mitigated": None,
            "age": None,
            "server": None,
            "retry_after": None,
        }
        self.starts.append(wall if wall is not None else datetime.now().timestamp())

    def headers(
        self,
        key: str,
        *,
        status: int | None,
        fields: dict[str, Any],
        now: float,
        method: str = "GET",
        url: str = "",
        resource_type: str = "",
        phase: str = "",
    ) -> None:
        record = self._ensure(
            key, now=now, method=method, url=url, resource_type=resource_type, phase=phase
        )
        if record is None or record.get("failed_at") or record.get("finished_at"):
            return
        record["headers_at"] = now
        if status is not None:
            record["status"] = int(status)
        for name in (
            "content_type",
            "cf_ray",
            "cf_cache_status",
            "cf_mitigated",
            "age",
            "server",
            "retry_after",
        ):
            if fields.get(name) is not None:
                record[name] = fields[name]

    def finish(self, key: str, *, now: float) -> None:
        record = self._records.get(key)
        if record is None or record.get("failed_at") or record.get("finished_at"):
            return
        record["finished_at"] = now

    def fail(
        self,
        key: str,
        *,
        error: str,
        now: float,
        expected: bool,
        method: str = "GET",
        url: str = "",
        resource_type: str = "",
        phase: str = "",
    ) -> None:
        record = self._ensure(
            key, now=now, method=method, url=url, resource_type=resource_type, phase=phase
        )
        if record is None or record.get("finished_at") or record.get("failed_at"):
            return
        record["failed_at"] = now
        record["error"] = _clip(error, 300)
        record["expected_cancel"] = bool(expected or self.teardown or _is_cancel(error))

    def freeze(self, now: float) -> dict[str, Any]:
        """Copy the log. Later cancellations from closing the page stay out of it."""
        if self._frozen is None:
            self.teardown = True
            self._frozen = self._export(now)
        return self._frozen

    def view(self, now: float) -> dict[str, Any]:
        if self._frozen is not None:
            return self._frozen
        return self._export(now)

    def release(self) -> None:
        self._records.clear()
        self._order.clear()
        self.starts.clear()
        self._frozen = None

    def _ensure(
        self,
        key: str,
        *,
        now: float,
        method: str = "GET",
        url: str = "",
        resource_type: str = "",
        phase: str = "",
    ) -> dict[str, Any] | None:
        record = self._records.get(key)
        if record is not None:
            return record
        if self.teardown:
            return None
        self.start(
            key,
            method=method,
            url=url,
            resource_type=resource_type,
            now=now,
            phase=phase,
        )
        return self._records.get(key)

    def _export(self, now: float) -> dict[str, Any]:
        requests = [self._public(self._records[key], now) for key in self._order if key in self._records]
        outstanding = [item for item in requests if item["state"] in {"awaiting headers", "downloading"}]
        outstanding.sort(key=_outstanding_sort)
        http_errors = [
            _http_item(item)
            for item in requests
            if not item["expected_cancel"] and not item["error"] and _bad_status(item.get("status"))
        ]
        network_failures = [
            _network_item(item) for item in requests if item["error"] and not item["expected_cancel"]
        ]
        cancellations = sum(1 for item in requests if item["expected_cancel"])
        colos: dict[str, int] = {}
        for item in requests:
            colo = cloudflare_colo(item.get("cf_ray"))
            if colo:
                colos[colo] = colos.get(colo, 0) + 1
        slowest = sorted(requests, key=lambda item: item["elapsed_seconds"], reverse=True)[:10]
        return {
            "requests": requests,
            "outstanding": outstanding,
            "http_errors": http_errors,
            "network_failures": network_failures,
            "expected_cancellations": cancellations,
            "request_count": len(requests),
            "request_starts": list(self.starts),
            "colos": colos,
            "slowest": [_slow_item(item) for item in slowest],
            "truncated": self.truncated,
        }

    def _public(self, record: dict[str, Any], now: float) -> dict[str, Any]:
        failed = record.get("failed_at") is not None
        finished = record.get("finished_at") is not None
        headers = record.get("headers_at") is not None
        if failed:
            state = "failed"
            end = record["failed_at"]
        elif finished:
            state = "complete"
            end = record["finished_at"]
        elif headers:
            state = "downloading"
            end = now
        else:
            state = "awaiting headers"
            end = now
        return {
            "method": record["method"],
            "url": record["url"],
            "path": request_path(record["url"]),
            "resource_type": record["resource_type"],
            "started_at": self._iso(record["started"]),
            "elapsed_seconds": round(max(0.0, end - record["started"]), 3),
            "state": state,
            "status": record.get("status"),
            "error": record.get("error"),
            "expected_cancel": bool(record.get("expected_cancel")),
            "content_type": record.get("content_type"),
            "cf_ray": record.get("cf_ray"),
            "cf_cache_status": record.get("cf_cache_status"),
            "cf_mitigated": record.get("cf_mitigated"),
            "age": record.get("age"),
            "server": record.get("server"),
            "retry_after": record.get("retry_after"),
            "phase": record.get("phase") or "",
            "headers_received": headers,
            "download_complete": finished and not failed,
        }

    def _iso(self, mono: float) -> str:
        moment = self.wall_start + timedelta(seconds=mono - self.mono_start)
        return moment.isoformat(timespec="milliseconds")


def compact_diagnostics(
    view: dict[str, Any],
    *,
    video_id: str,
    phase: str | None,
    started_at: str,
    finished_at: str,
    challenge: dict[str, Any],
    browser_errors: int,
    browser_warnings: int,
    js_exceptions: int,
) -> dict[str, Any]:
    """What stays on the result after the per-request log is released."""
    slowest = []
    for item in view.get("slowest") or []:
        copied = dict(item)
        copied["video"] = video_id
        slowest.append(copied)
    detected = bool(challenge.get("detected"))
    return {
        "phase": phase,
        "started_at": started_at,
        "finished_at": finished_at,
        "request_count": int(view.get("request_count") or 0),
        "http_errors": list(view.get("http_errors") or []),
        "network_failures": list(view.get("network_failures") or []),
        "expected_cancellations": int(view.get("expected_cancellations") or 0),
        "outstanding": list(view.get("outstanding") or []),
        "browser_errors": browser_errors,
        "browser_warnings": browser_warnings,
        "js_exceptions": js_exceptions,
        "cloudflare_challenge": detected,
        "challenge_reasons": list(challenge.get("reasons") or []) if detected else [],
        "colos": dict(view.get("colos") or {}),
        "slowest": slowest,
        "request_starts": list(view.get("request_starts") or []),
        "truncated": bool(view.get("truncated")),
    }


def _http_item(item: dict) -> dict[str, Any]:
    return {
        "status": item.get("status"),
        "method": item.get("method"),
        "url": item.get("url"),
        "path": item.get("path"),
        "elapsed_seconds": item.get("elapsed_seconds"),
        "cf_ray": item.get("cf_ray"),
        "cf_cache_status": item.get("cf_cache_status"),
        "cf_mitigated": item.get("cf_mitigated"),
        "resource_type": item.get("resource_type"),
        "content_type": item.get("content_type"),
        "server": item.get("server"),
        "retry_after": item.get("retry_after"),
    }


def _network_item(item: dict) -> dict[str, Any]:
    return {
        "error": item.get("error"),
        "method": item.get("method"),
        "url": item.get("url"),
        "path": item.get("path"),
        "elapsed_seconds": item.get("elapsed_seconds"),
        "status": item.get("status"),
        "cf_ray": item.get("cf_ray"),
        "resource_type": item.get("resource_type"),
        "expected_cancel": False,
        "phase": item.get("phase"),
    }


def _slow_item(item: dict) -> dict[str, Any]:
    return {
        "elapsed_seconds": item.get("elapsed_seconds"),
        "method": item.get("method"),
        "url": item.get("url"),
        "path": item.get("path"),
        "status": item.get("status"),
        "error": item.get("error"),
        "state": item.get("state"),
        "cf_ray": item.get("cf_ray"),
        "cf_cache_status": item.get("cf_cache_status"),
        "resource_type": item.get("resource_type"),
    }


def _outstanding_sort(item: dict) -> tuple:
    priority = {
        "document": 0,
        "media": 1,
        "fetch": 2,
        "xhr": 2,
        "script": 3,
        "stylesheet": 4,
    }.get(item.get("resource_type"), 5)
    return (priority, -float(item.get("elapsed_seconds") or 0))


def _http_error_line(item: dict) -> str:
    elapsed = float(item.get("elapsed_seconds") or 0)
    ray = f" cf-ray={item['cf_ray']}" if item.get("cf_ray") else ""
    return f"{item.get('status')} {elapsed:.2f}s {item.get('method') or 'GET'} {_clip_path(item)}{ray}"


def _network_failure_line(item: dict) -> str:
    elapsed = float(item.get("elapsed_seconds") or 0)
    ray = f" cf-ray={item['cf_ray']}" if item.get("cf_ray") else ""
    return f"{elapsed:.2f}s {item.get('method') or 'GET'} {_clip_path(item)} {item.get('error') or 'request failed'}{ray}"


def _outstanding_line(item: dict) -> str:
    elapsed = float(item.get("elapsed_seconds") or 0)
    state = item.get("state") or "awaiting headers"
    if state == "downloading" and item.get("status"):
        state = f"downloading, HTTP {item['status']}"
    ray = f", cf-ray={item['cf_ray']}" if item.get("cf_ray") else ""
    return f"{elapsed:.2f}s {item.get('method') or 'GET'} {_clip_path(item)} ({state}{ray})"


def _slow_line(item: dict) -> str:
    elapsed = float(item.get("elapsed_seconds") or 0)
    status = item.get("status")
    label = str(status) if status else (item.get("state") or "...")
    ray = f" cf-ray={item['cf_ray']}" if item.get("cf_ray") else ""
    video = f" ({item['video']})" if item.get("video") else ""
    return f"{elapsed:.2f}s {label} {item.get('method') or 'GET'} {_clip_path(item)}{ray}{video}"


def _clip_path(item: dict) -> str:
    return _clip(item.get("path") or item.get("url") or "/", 140)


def _summary_row(label: str, value: str) -> str:
    return f"{label:<26}{value}"


def _groups(counts: dict | None) -> str:
    if not counts:
        return "none"
    return ", ".join(f"{key} {value}" for key, value in counts.items())


def _ordered_counts(counts: dict[str, int], preferred: tuple[str, ...]) -> dict[str, int]:
    ordered = {key: counts[key] for key in preferred if key in counts}
    for key in sorted(item for item in counts if item not in ordered):
        ordered[key] = counts[key]
    return ordered


def _status_counts(counts: dict[str, int]) -> dict[str, int]:
    def sort_key(code: str) -> tuple:
        return (0, int(code)) if code.isdigit() else (1, code)

    return {code: counts[code] for code in sorted(counts, key=sort_key)}


def _count_dict(counts: dict[str, int]) -> dict[str, int]:
    return {key: counts[key] for key in sorted(counts, key=lambda item: (-counts[item], item))}


def _bad_status(status: Any) -> bool:
    try:
        return int(status) >= 400
    except (TypeError, ValueError):
        return False


def _is_cancel(error: str | None) -> bool:
    text = (error or "").lower()
    return "aborted" in text or "cancelled" in text or "canceled" in text


def _parse_age(value: str) -> int | None:
    if not value.isdigit():
        return None
    number = int(value)
    if number > 10 * 365 * 24 * 3600:
        return None
    return number


def _buffered(value: Any) -> list[list[float]]:
    ranges = []
    if not isinstance(value, list):
        return ranges
    for item in value[:20]:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        start = _number(item[0])
        end = _number(item[1])
        if start is None or end is None:
            continue
        ranges.append([start, end])
    return ranges


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in {float("inf"), float("-inf")}:
        return None
    return round(float(value), 3)


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _clip(value: Any, limit: int) -> str:
    if value is None:
        return ""
    text = " ".join(str(value).split())
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."
