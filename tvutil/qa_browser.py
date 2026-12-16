"""Play one published embed page in Google Chrome.

Playwright is imported inside BrowserSession.start. Importing this module
does not import Playwright, and the other tv commands never import this module.
"""

from __future__ import annotations

import time
import traceback
from dataclasses import dataclass
from datetime import datetime

from tvutil.qa_diag import (
    NetworkLog,
    browser_snapshot,
    cloudflare_challenge,
    compact_diagnostics,
    diagnostic_header_fields,
    failure_document,
    page_html,
)
from tvutil.qa import (
    QA_HEADER,
    QA_HEADER_VALUE,
    SAMPLE_SECONDS,
    SLOW_STARTUP_SECONDS,
    BrowserError,
    CaptionTrack,
    Clock,
    QaConfig,
    SamplePoint,
    VideoResult,
    WorkItem,
    apply_qa_header,
    cache_annotation,
    cache_kind,
    caption_summary,
    display_path,
    ensure_playwright,
    format_cache_line,
    format_media_error,
    is_abort,
    is_expected_csp,
    is_ignorable_url,
    judge_captions,
    media_kind,
    normalize_cache_status,
    note_cache,
    origin_of,
    parse_age,
    parse_content_length,
    points_for_mode,
    problem_message,
    redact_text,
    redact_url,
    safe_filename,
)


INIT_JS = """
() => {
  if (window.__tvQaInstalled) return;
  window.__tvQaInstalled = true;
  window.__tvQaFrames = 0;
  window.__tvQaEvents = [];
  window.__tvQaHls = [];
  try {
    let hlsCtor;
    const hook = (Ctor) => {
      const proto = Ctor && Ctor.prototype;
      if (!proto || proto.__tvQaHooked || typeof proto.trigger !== "function") return;
      const original = proto.trigger;
      proto.__tvQaHooked = true;
      proto.trigger = function (event, data) {
        try {
          if (event === "hlsError" && data && window.__tvQaHls.length < 30) {
            window.__tvQaHls.push({
              type: data.type || "",
              details: data.details || "",
              fatal: !!data.fatal,
              message: data.error ? String(data.error).slice(0, 300) : ""
            });
          }
        } catch (err) {}
        return original.apply(this, arguments);
      };
    };
    Object.defineProperty(window, "Hls", {
      configurable: true,
      enumerable: true,
      get() { return hlsCtor; },
      set(value) {
        hlsCtor = value;
        try { hook(value); } catch (err) {}
      }
    });
  } catch (err) {}
  const names = [
    "loadedmetadata", "loadeddata", "canplay", "canplaythrough", "playing",
    "waiting", "stalled", "seeking", "seeked", "ended", "error"
  ];
  function watch(video) {
    if (!video || video.__tvQaWatch) return;
    video.__tvQaWatch = true;
    const push = (name) => {
      const err = video.error;
      window.__tvQaEvents.push({
        name,
        time: Number.isFinite(video.currentTime) ? video.currentTime : 0,
        readyState: video.readyState,
        networkState: video.networkState,
        errorCode: err ? err.code : null,
        errorMessage: err && err.message ? String(err.message) : ""
      });
      if (window.__tvQaEvents.length > 200) window.__tvQaEvents.splice(0, 100);
    };
    for (const name of names) video.addEventListener(name, () => push(name));
    if (typeof video.requestVideoFrameCallback === "function") {
      const onFrame = () => {
        window.__tvQaFrames += 1;
        if (!video.__tvQaStopFrames) video.requestVideoFrameCallback(onFrame);
      };
      video.requestVideoFrameCallback(onFrame);
    }
  }
  window.__tvQaWatch = watch;
  function scan() {
    const video = document.getElementById("video");
    if (video) watch(video);
  }
  function boot() {
    const root = document.documentElement;
    if (!root || root.__tvQaObserver) return;
    root.__tvQaObserver = true;
    const observer = new MutationObserver(scan);
    observer.observe(root, {childList: true, subtree: true});
    scan();
  }
  if (document.documentElement) boot();
  document.addEventListener("DOMContentLoaded", () => { boot(); scan(); });
}
"""

ATTACH_JS = """
() => {
  const video = document.getElementById("video");
  if (!video || typeof window.__tvQaWatch !== "function") return false;
  window.__tvQaWatch(video);
  return true;
}
"""

STATE_JS = """
() => {
  const video = document.getElementById("video");
  if (!video) return null;
  const err = video.error;
  const quality = typeof video.getVideoPlaybackQuality === "function"
    ? video.getVideoPlaybackQuality()
    : null;
  const buffered = [];
  try {
    for (let i = 0; i < video.buffered.length; i += 1) {
      buffered.push([
        Number(video.buffered.start(i).toFixed(3)),
        Number(video.buffered.end(i).toFixed(3))
      ]);
    }
  } catch (e) {}
  const num = (value) => (typeof value === "number" && Number.isFinite(value) ? value : null);
  const playError = document.getElementById("play-error");
  return {
    currentTime: num(video.currentTime),
    duration: num(video.duration),
    paused: !!video.paused,
    ended: !!video.ended,
    seeking: !!video.seeking,
    readyState: video.readyState,
    networkState: video.networkState,
    videoWidth: video.videoWidth || 0,
    videoHeight: video.videoHeight || 0,
    frames: window.__tvQaFrames || 0,
    decoded: quality ? quality.totalVideoFrames : null,
    hasFrameCallback: typeof video.requestVideoFrameCallback === "function",
    hasQuality: !!quality,
    errorCode: err ? err.code : null,
    errorMessage: err && err.message ? String(err.message) : "",
    buffered,
    playError: playError && playError.textContent ? playError.textContent.trim() : "",
    currentSrc: video.currentSrc || ""
  };
}
"""

CAPTION_JS = """
async (timeoutMs) => {
  const video = document.getElementById("video");
  if (!video) return [];
  const elements = [...video.querySelectorAll("track")].filter((el) => {
    const kind = (el.kind || "subtitles").toLowerCase();
    return kind === "captions" || kind === "subtitles";
  });
  const tracks = [];
  for (const el of elements) {
    const track = el.track;
    if (track && track.mode === "disabled") track.mode = "hidden";
    tracks.push({el, track});
  }
  const seen = new Set(tracks.map((item) => item.track).filter(Boolean));
  if (video.textTracks) {
    for (const track of video.textTracks) {
      const kind = (track.kind || "").toLowerCase();
      if ((kind !== "captions" && kind !== "subtitles") || seen.has(track)) continue;
      if (track.mode === "disabled") track.mode = "hidden";
      tracks.push({el: null, track});
    }
  }
  const pending = () => tracks.some((item) => {
    const track = item.track;
    if (!track) return true;
    return track.readyState === 0 || track.readyState === 1;
  });
  const start = performance.now();
  while (pending() && performance.now() - start < timeoutMs) {
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  return tracks.map((item) => {
    const track = item.track;
    const el = item.el;
    const cues = track && track.cues ? [...track.cues] : [];
    const first = cues.length ? cues[0].startTime : null;
    const last = cues.length ? cues[cues.length - 1].endTime : null;
    const finite = (value) => (typeof value === "number" && Number.isFinite(value) ? value : null);
    let readyState = 0;
    if (el && typeof el.readyState === "number") readyState = el.readyState;
    if (track && typeof track.readyState === "number") readyState = Math.max(readyState, track.readyState);
    if (cues.length > 0 && readyState < 2) readyState = 2;
    return {
      kind: (el && el.kind) || (track && track.kind) || "captions",
      language: (el && el.srclang) || (track && track.language) || "",
      label: (el && el.label) || (track && track.label) || "",
      readyState,
      cues: cues.length,
      first: finite(first),
      last: finite(last)
    };
  });
}
"""

PLAY_JS = """
async () => {
  const video = document.getElementById("video");
  if (!video) return "missing video";
  if (!video.paused && !video.ended) return "playing";
  try {
    await video.play();
    return "playing";
  } catch (err) {
    return String(err && err.message ? err.message : err);
  }
}
"""

SEEK_JS = """
(target) => {
  const video = document.getElementById("video");
  if (!video) return "missing video";
  try {
    video.currentTime = target;
    return "ok";
  } catch (err) {
    return String(err && err.message ? err.message : err);
  }
}
"""

PAGE_DIAG_JS = """
() => {
  const num = (value) => (typeof value === "number" && Number.isFinite(value) ? value : null);
  const video = document.getElementById("video");
  let videoState = null;
  if (video) {
    const err = video.error;
    const buffered = [];
    try {
      for (let i = 0; i < video.buffered.length; i += 1) {
        buffered.push([
          Number(video.buffered.start(i).toFixed(3)),
          Number(video.buffered.end(i).toFixed(3))
        ]);
      }
    } catch (e) {}
    videoState = {
      currentTime: num(video.currentTime),
      duration: num(video.duration),
      paused: !!video.paused,
      ended: !!video.ended,
      seeking: !!video.seeking,
      readyState: video.readyState,
      networkState: video.networkState,
      buffered,
      errorCode: err ? err.code : null,
      errorMessage: err && err.message ? String(err.message).slice(0, 300) : "",
      currentSrc: video.currentSrc || ""
    };
  }
  return {
    title: document.title || "",
    url: location.href,
    readyState: document.readyState,
    video: videoState,
    hlsErrors: Array.isArray(window.__tvQaHls) ? window.__tvQaHls.slice(-20) : []
  };
}
"""

DRAIN_JS = """
() => {
  const events = window.__tvQaEvents || [];
  window.__tvQaEvents = [];
  return events;
}
"""


class _Fail(Exception):
    pass


@dataclass
class _Hit:
    url: str
    status: int | None
    error: str | None
    kind: str
    label: str | None
    at: float
    used: bool = False

    def message(self) -> str:
        return problem_message(status=self.status, error=self.error, kind=self.kind, label=self.label)


class BrowserSession:
    def __init__(self, config: QaConfig, origins: list[str]) -> None:
        self.config = config
        self.origins = list(origins)
        self.version = ""
        self.browser = None
        self._playwright = None
        self.names: set[str] = set()

    def start(self) -> None:
        ensure_playwright()
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        try:
            self.browser = self._playwright.chromium.launch(
                channel="chrome",
                headless=not self.config.headed,
            )
        except PlaywrightError as exc:
            self.close()
            detail = str(exc).splitlines()[0] if str(exc) else "unknown error"
            from tvutil.qa import CHROME_HINT

            raise BrowserError(f"{CHROME_HINT}\n{detail}") from exc
        version = self.browser.version or ""
        self.version = version if version.lower().startswith("chrome") else f"Chrome {version}".strip()

    def close(self) -> None:
        if self.browser is not None:
            try:
                self.browser.close()
            except Exception:
                pass
            self.browser = None
        if self._playwright is not None:
            try:
                self._playwright.stop()
            except Exception:
                pass
            self._playwright = None

    def test_video(self, item: WorkItem, clock: Clock) -> VideoResult:
        return _Tester(self, item, clock).run()


class _Tester:
    def __init__(self, session: BrowserSession, item: WorkItem, clock: Clock) -> None:
        self.session = session
        self.item = item
        self.clock = clock
        self.config = session.config
        self.page = None
        self.events: list[dict] = []
        self.hits: list[_Hit] = []
        self.phase = "open"
        self.sample_started = time.monotonic()
        self.duration = 0.0
        self.playback_failures: list[str] = []
        self.caption_failures: list[str] = []
        self.caption_warnings: list[str] = []
        self._logged_size = False
        self._play_error = ""
        self.failure_phase: str | None = None
        self.wall_start = datetime.now().astimezone()
        self.network = NetworkLog(wall_start=self.wall_start, mono_start=clock.t0)
        self.console_messages: list[dict] = []
        self.js_exceptions: list[dict] = []
        self.page_snapshot: dict | None = None
        self._frozen_requests: list[dict] = []
        self.result = VideoResult(
            identifier=item.identifier,
            title=item.title,
            url=item.url,
            status="fail",
            elapsed=0.0,
            index=item.index,
            feed_id=item.feed_id,
        )

    def run(self) -> VideoResult:
        from playwright.sync_api import Error as PlaywrightError

        context = None
        try:
            assert self.session.browser is not None
            context = self.session.browser.new_context(viewport={"width": 1280, "height": 720})
            timeout_ms = int(self.config.timeout * 1000)
            context.set_default_timeout(timeout_ms)
            context.add_init_script(INIT_JS)
            self._install_route(context)
            self.page = context.new_page()
            self.page.set_default_timeout(timeout_ms)
            self.page.on("console", self._on_console)
            self.page.on("pageerror", self._on_pageerror)
            self.page.on("request", self._on_request)
            self.page.on("response", self._on_response)
            self.page.on("requestfinished", self._on_requestfinished)
            self.page.on("requestfailed", self._on_requestfailed)
            if self._open() and self._metadata():
                self._captions()
                self._play()
            return self._finish()
        except KeyboardInterrupt:
            raise
        except PlaywrightError as exc:
            self._fail_playback(f"Browser error: {exc}")
            return self._finish()
        except Exception as exc:
            if self.config.debug:
                traceback.print_exc()
            self._fail_playback(f"Internal error: {exc}")
            return self._finish()
        finally:
            # Snapshot happens in _finish, while the page is still open.
            # Closing the context aborts whatever is left in flight.
            self.network.teardown = True
            self.page = None
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass
            self.network.release()

    def _install_route(self, context) -> None:
        origins = set(self.session.origins)
        item_origin = origin_of(self.item.url)
        if item_origin:
            origins.add(item_origin)
            if item_origin not in self.session.origins:
                self.session.origins.append(item_origin)

        def handle(route) -> None:
            request = route.request
            try:
                tagged = origin_of(request.url) in origins
                headers = None
                if tagged:
                    headers = {
                        str(key).lower(): str(value)
                        for key, value in apply_qa_header(dict(request.headers), request.url, origins).items()
                        if str(key).lower() not in {
                            "host",
                            "connection",
                            "content-length",
                            "transfer-encoding",
                            "keep-alive",
                            "upgrade",
                        }
                    }
                if (
                    self.config.debug
                    and origin_of(request.url)
                    and not is_ignorable_url(request.url)
                    and not is_expected_csp(request.url)
                ):
                    shown = redact_url(request.url)
                    if tagged:
                        self.clock.trace(
                            f"{QA_HEADER}: {QA_HEADER_VALUE}  {request.method} {request.resource_type} {shown}"
                        )
                    else:
                        self.clock.trace(f"other origin  {request.method} {request.resource_type} {shown}")
                if headers is None:
                    route.continue_()
                else:
                    route.continue_(headers=headers)
            except Exception:
                try:
                    route.continue_()
                except Exception:
                    pass

        context.route("**/*", handle)

    def _fail_playback(self, message: str) -> None:
        if not self.playback_failures:
            self.failure_phase = self.phase
        self.playback_failures += [message]

    def _on_console(self, msg) -> None:
        try:
            raw = msg.text or ""
        except Exception:
            raw = ""
        if is_expected_csp(text=raw):
            return
        try:
            text = redact_text(raw)[:500]
        except Exception:
            text = ""
        if msg.type in {"error", "warning"} and len(self.console_messages) < 100:
            self.console_messages.append(
                {"type": msg.type, "text": text, "elapsed_seconds": round(self.clock.elapsed(), 3)}
            )
        if msg.type in {"error", "warning"} or self.config.debug:
            self.clock.trace(f"console {msg.type}: {text}")

    def _on_pageerror(self, error) -> None:
        text = redact_text(str(error))[:500]
        if len(self.js_exceptions) < 50:
            self.js_exceptions.append({"text": text, "elapsed_seconds": round(self.clock.elapsed(), 3)})
        self.clock.trace(f"pageerror {text}")

    def _on_request(self, request) -> None:
        try:
            if is_expected_csp(getattr(request, "url", "") or ""):
                return
            self.network.start(
                _request_key(request),
                method=str(getattr(request, "method", "GET") or "GET"),
                url=redact_url(getattr(request, "url", "") or ""),
                resource_type=str(getattr(request, "resource_type", "") or ""),
                now=time.monotonic(),
                phase=self.phase,
            )
        except Exception:
            return

    def _on_response(self, response) -> None:
        if is_expected_csp(getattr(response, "url", "") or ""):
            return
        request = response.request
        cache_status = None
        age = None
        size = None
        fields = diagnostic_header_fields(None)
        try:
            headers = response.headers
            fields = diagnostic_header_fields(headers)
            cache_status = headers.get("cf-cache-status")
            age = parse_age(headers.get("age"))
            size = parse_content_length(headers.get("content-length"))
        except Exception:
            pass
        try:
            self.network.headers(
                _request_key(request),
                status=response.status,
                fields=fields,
                now=time.monotonic(),
                method=str(getattr(request, "method", "GET") or "GET"),
                url=redact_url(getattr(request, "url", "") or ""),
                resource_type=str(getattr(request, "resource_type", "") or ""),
                phase=self.phase,
            )
        except Exception:
            pass
        self._note(
            response.url,
            response.status,
            None,
            getattr(request, "resource_type", ""),
            cache_status=cache_status,
            age=age,
            size=size,
        )

    def _on_requestfinished(self, request) -> None:
        try:
            if is_expected_csp(getattr(request, "url", "") or ""):
                return
            self.network.finish(_request_key(request), now=time.monotonic())
        except Exception:
            return

    def _on_requestfailed(self, request) -> None:
        failure = request.failure
        if callable(failure):
            failure = failure()
        error = str(failure or "")
        if is_expected_csp(getattr(request, "url", "") or "", error):
            return
        try:
            self.network.fail(
                _request_key(request),
                error=error,
                now=time.monotonic(),
                expected=is_abort(error),
                method=str(getattr(request, "method", "GET") or "GET"),
                url=redact_url(getattr(request, "url", "") or ""),
                resource_type=str(getattr(request, "resource_type", "") or ""),
                phase=self.phase,
            )
        except Exception:
            pass
        self._note(request.url, None, error, getattr(request, "resource_type", ""))

    def _note(
        self,
        url: str,
        status: int | None,
        error: str | None,
        resource_type: str,
        cache_status: str | None = None,
        age: int | None = None,
        size: int | None = None,
    ) -> None:
        shown = redact_url(url)
        annotation = cache_annotation(cache_status, age) if not error else ""
        if error:
            line = f"FAILED {error} {resource_type} {shown}"
        else:
            line = f"HTTP {status}{annotation} {resource_type} {shown}"
        if is_ignorable_url(url):
            if self.config.debug:
                self.clock.trace(line)
            return
        self.clock.trace(line)
        origin = origin_of(url)
        origins = set(self.session.origins)
        item_origin = origin_of(self.item.url)
        if item_origin:
            origins.add(item_origin)
        if origin not in origins:
            return
        if not error:
            note_cache(
                self.result.cache,
                kind=cache_kind(url, resource_type),
                status=normalize_cache_status(cache_status),
                age=age,
                size=size,
            )
        if error and is_abort(error):
            return
        kind = media_kind(url)
        bad_status = status is not None and status >= 400
        if not kind or not (bad_status or error):
            return
        self.hits.append(
            _Hit(
                url=shown,
                status=status,
                error=error,
                kind=kind,
                label=self._position_label(),
                at=time.monotonic(),
            )
        )

    def _position_label(self) -> str | None:
        if self.phase in {"open", "metadata", "captions", ""}:
            return None
        return self.phase

    def _open(self) -> bool:
        from playwright.sync_api import TimeoutError as PlaywrightTimeout

        assert self.page is not None
        self.phase = "open"
        self.sample_started = time.monotonic()
        self.clock.event("Opening embed page")
        timeout_ms = int(self.config.timeout * 1000)
        try:
            response = self.page.goto(self.item.url, wait_until="domcontentloaded", timeout=timeout_ms)
        except PlaywrightTimeout:
            self._fail_playback("Timed out opening embed page")
            self._dump_timeout(self._state())
            return False
        status = response.status if response is not None else 0
        self.clock.event(f"HTTP {status}" if status else "No HTTP response")
        if status < 200 or status >= 400:
            self._fail_playback(f"HTTP {status}" if status else "No HTTP response")
            return False
        deadline = time.monotonic() + self.config.timeout
        while time.monotonic() < deadline:
            found = self.page.evaluate("() => !!document.getElementById('video')")
            if found:
                self.page.evaluate(ATTACH_JS)
                self.clock.event("Found video#video")
                return True
            time.sleep(0.1)
        self._fail_playback("Player did not create video#video")
        self._dump_timeout(self._state())
        return False

    def _metadata(self) -> bool:
        assert self.page is not None
        self.phase = "metadata"
        self.sample_started = time.monotonic()
        deadline = time.monotonic() + self.config.timeout
        while time.monotonic() < deadline:
            state = self._state()
            self._drain_events()
            if state is None:
                time.sleep(0.1)
                continue
            if state["errorCode"]:
                self._fail_playback(format_media_error(state["errorCode"], state["errorMessage"]))
                return False
            if state["playError"]:
                self._play_error = state["playError"]
            if state["duration"] and state["duration"] > 0:
                self.duration = float(state["duration"])
                self.result.duration = self.duration
                self.clock.event("Metadata loaded")
                self.clock.detail(f"Duration {self.duration:.1f} seconds")
                self._maybe_log_size(state)
                return True
            time.sleep(0.1)
        if self._play_error:
            self._fail_playback(self._play_error)
        else:
            hit = self._latest_hit(("playlist", "segment", "init", "script"))
            if hit is not None:
                hit.used = True
                self._fail_playback(hit.message())
            else:
                self._fail_playback("Timed out waiting for metadata")
        self._dump_timeout(self._state())
        return False

    def _captions(self) -> None:
        assert self.page is not None
        self.phase = "captions"
        raw = self.page.evaluate(CAPTION_JS, int(self.config.timeout * 1000))
        tracks: list[CaptionTrack] = []
        for item in raw or []:
            tracks.append(
                CaptionTrack(
                    kind=str(item.get("kind") or "captions"),
                    language=str(item.get("language") or ""),
                    label=str(item.get("label") or ""),
                    ready_state=int(item.get("readyState") or 0),
                    cues=int(item.get("cues") or 0),
                    first=item.get("first"),
                    last=item.get("last"),
                )
            )
        self.result.captions = [track.as_dict() for track in tracks]
        self.clock.detail(caption_summary(tracks))
        failures, warnings = judge_captions(tracks, require=self.config.require_captions)
        annotated = []
        for message in failures:
            if message.startswith("Caption track failed") or message.startswith("Caption track did not"):
                hit = self._latest_hit(("caption",))
                if hit is not None and "HTTP" not in message:
                    hit.used = True
                    message = f"{message}: {hit.message()}"
            annotated.append(message)
        self.caption_failures.extend(annotated)
        self.caption_warnings.extend(warnings)

    def _play(self) -> None:
        points = points_for_mode(self.config.mode, self.duration)
        if not points:
            self._fail_playback("Duration is not a finite video")
            return
        if self.config.mode == "full":
            self.clock.event("Playing the entire video")
        for point in points:
            self.phase = point.label
            seek_seconds = None
            state = self._state()
            current = (state or {}).get("currentTime") or 0.0
            if point.seconds > 0.25 and current < point.seconds - 0.25:
                self.clock.event(f"Seeking to {point.label} ({point.seconds:.1f}s)")
                if point.play_to_end:
                    self.clock.detail("Playing through the end")
                try:
                    seek_seconds = self._seek(point.seconds)
                except _Fail as exc:
                    self._fail_playback(str(exc))
                    return
                self.clock.event("Seek completed")
            else:
                self.clock.event("Starting playback")
                if point.play_to_end and self.config.mode != "full":
                    self.clock.detail("Playing through the end")
                if not self._start_playback():
                    return
            if not self._watch(point, seek_seconds):
                return

    def _start_playback(self) -> bool:
        assert self.page is not None
        self.playback_mark = time.monotonic()
        timeout_ms = int(self.config.timeout * 1000)
        try:
            self.page.locator("#video").click(timeout=timeout_ms)
        except Exception as exc:
            self.clock.trace(f"click failed: {exc}")
        time.sleep(0.15)
        result = self.page.evaluate(PLAY_JS)
        state = self._state()
        if result in {None, "playing"} or (state and not state["paused"] and not state["ended"]):
            return True
        if state and state["errorCode"]:
            self._fail_playback(format_media_error(state["errorCode"], state["errorMessage"]))
            return False
        self._fail_playback(f"Playback did not start: {result}")
        return False

    def _seek(self, target: float) -> float:
        assert self.page is not None
        started = time.monotonic()
        self.sample_started = started
        result = self.page.evaluate(SEEK_JS, target)
        if result not in {None, "ok"}:
            raise _Fail(f"Seek to {self.phase} failed: {result}")
        deadline = time.monotonic() + self.config.timeout
        while time.monotonic() < deadline:
            state = self._state()
            self._drain_events()
            if state is None:
                raise _Fail("Video element disappeared")
            if state["errorCode"]:
                raise _Fail(format_media_error(state["errorCode"], state["errorMessage"]))
            current = state["currentTime"] if state["currentTime"] is not None else 0.0
            close_enough = not state["seeking"] and abs(current - target) <= 8.0
            if close_enough:
                if state["ended"]:
                    return time.monotonic() - started
                if state["paused"]:
                    play_result = self.page.evaluate(PLAY_JS)
                    time.sleep(0.15)
                    state = self._state() or state
                    if state["paused"] and not state["ended"]:
                        raise _Fail(f"Playback did not resume after seeking to {self.phase}: {play_result}")
                if not state["seeking"] and (not state["paused"] or state["ended"]):
                    return time.monotonic() - started
            time.sleep(0.1)
        state = self._state()
        landed = state["currentTime"] if state and state["currentTime"] is not None else 0.0
        if state and not state["seeking"] and abs(landed - target) > 8.0:
            raise _Fail(f"Seek to {self.phase} landed at {landed:.1f}s")
        hit = self._latest_hit(("segment", "playlist", "init"))
        if hit is not None:
            hit.used = True
            raise _Fail(hit.message())
        raise _Fail(f"Timed out seeking to {self.phase} ({target:.1f}s)")

    def _watch(self, point: SamplePoint, seek_seconds: float | None) -> bool:
        assert self.page is not None
        state = self._state()
        if state is None:
            self._fail_playback("Video element disappeared")
            return False
        baseline = state["currentTime"] or 0.0
        base_frames = state["frames"] or 0
        base_decoded = state["decoded"]
        advanced = 0.0
        last_time = baseline
        now = time.monotonic()
        last_progress = now
        last_poll = now
        self.sample_started = now
        event_mark = len(self.events)
        near_end_since = None
        last_debug = 0.0
        last_progress_print = now
        resumed = False
        duration = state["duration"] or self.duration or 0.0
        remaining = max(0.0, duration - baseline)
        needed = min(SAMPLE_SECONDS - 0.3, max(0.35, remaining - 0.25))

        while True:
            time.sleep(0.2)
            now = time.monotonic()
            state = self._state()
            self._drain_events()
            if state is None:
                self._fail_playback("Video element disappeared")
                return False
            if state["errorCode"]:
                self._fail_playback(format_media_error(state["errorCode"], state["errorMessage"]))
                return False
            self._maybe_log_size(state)
            if self.config.debug and now - last_debug >= 1.0:
                self.clock.trace("state " + _format_state(state))
                last_debug = now
            if now - last_progress > self.config.timeout:
                self._dump_timeout(state)
                self._fail_playback(self._stall_message(state))
                return False
            if state["seeking"]:
                continue
            current = state["currentTime"]
            if current is None:
                continue
            delta = current - last_time
            wall = max(0.05, now - last_poll)
            last_poll = now
            if delta < -0.2 or delta > max(1.5, wall * 2.5):
                last_time = current
                continue
            if delta > 0.01:
                advanced += delta
                last_time = current
                last_progress = now
                if self.result.startup_seconds is None and _moved(state, base_frames, base_decoded):
                    mark = getattr(self, "playback_mark", None) or self.sample_started
                    self.result.startup_seconds = now - mark
                    presented, decoded = _frame_delta(state, base_frames, base_decoded)
                    if presented > 0:
                        self.clock.event("First frame presented")
                    elif decoded and decoded > 0:
                        self.clock.event("First frame decoded")
            ended = bool(state["ended"]) or self._saw_since("ended", event_mark)
            if (
                state["paused"]
                and not ended
                and not state["seeking"]
                and advanced < needed
                and not resumed
            ):
                resumed = True
                self.page.evaluate(PLAY_JS)
            presented, decoded = _frame_delta(state, base_frames, base_decoded)
            if point.play_to_end:
                if ended and advanced + 0.05 < 0.2:
                    self._fail_playback(f"Ended at {current:.1f} seconds without playback")
                    return False
                if ended and advanced + 0.15 >= needed:
                    self._log_advance(advanced, presented, decoded, state)
                    if self._saw_since("ended", event_mark):
                        self.clock.event("Ended event received")
                    else:
                        self.clock.event("Ended state reached")
                    self._record_sample(point, baseline, advanced, presented, decoded, seek_seconds, True)
                    return self._frames_ok(state, presented, decoded)
                near = duration > 0 and current >= duration - 0.45 and advanced + 0.15 >= needed
                if near:
                    if near_end_since is None:
                        near_end_since = now
                    elif now - near_end_since >= 1.5:
                        self._log_advance(advanced, presented, decoded, state)
                        self.clock.event("Ended state reached")
                        self._record_sample(point, baseline, advanced, presented, decoded, seek_seconds, True)
                        return self._frames_ok(state, presented, decoded)
                else:
                    near_end_since = None
                if now - last_progress_print >= 30 and advanced > 0:
                    message = f"Playback at {current:.1f}s / {duration:.1f}s"
                    if self.config.verbose:
                        self.clock.event(message)
                    else:
                        print(f"  ... {message}", flush=True)
                        self.clock.lines.append(f"           {message}")
                    last_progress_print = now
            elif advanced + 0.05 >= needed or (ended and advanced + 0.15 >= min(needed, max(0.35, remaining - 0.2))):
                self._log_advance(advanced, presented, decoded, state)
                self._record_sample(point, baseline, advanced, presented, decoded, seek_seconds, ended)
                return self._frames_ok(state, presented, decoded)

    def _log_advance(self, advanced: float, presented: int, decoded: int | None, state: dict) -> None:
        if state.get("hasFrameCallback") and presented > 0:
            extra = f", {presented} frames"
        elif decoded is not None and decoded > 0:
            extra = f", {decoded} frames decoded"
        else:
            extra = ""
        self.clock.event(f"Playback advanced {advanced:.2f}s{extra}")

    def _record_sample(
        self,
        point: SamplePoint,
        at: float,
        advanced: float,
        presented: int,
        decoded: int | None,
        seek_seconds: float | None,
        ended: bool,
    ) -> None:
        from tvutil.qa import _round

        self.result.samples.append(
            {
                "label": point.label,
                "requested": _round(point.seconds),
                "at": _round(at),
                "advanced": _round(advanced),
                "frames": presented if presented else None,
                "decoded": decoded,
                "seek_seconds": _round(seek_seconds) if seek_seconds is not None else None,
                "ended": ended,
            }
        )

    def _frames_ok(self, state: dict, presented: int, decoded: int | None) -> bool:
        if state["videoWidth"] <= 0 or state["videoHeight"] <= 0:
            self._fail_playback(f"Video dimensions are {state['videoWidth']}x{state['videoHeight']}")
            return False
        if state["hasFrameCallback"] or state["hasQuality"]:
            decoded_ok = decoded is not None and decoded > 0
            if presented <= 0 and not decoded_ok:
                self._fail_playback("Playback time advanced but no video frames were presented")
                return False
        return True

    def _stall_message(self, state: dict | None) -> str:
        hit = self._latest_hit(("segment", "playlist", "init", "script"))
        if hit is not None:
            hit.used = True
            return hit.message()
        at = 0.0 if not state or state["currentTime"] is None else state["currentTime"]
        return f"Playback stalled at {at:.1f} seconds"

    def _latest_hit(self, kinds: tuple[str, ...]) -> _Hit | None:
        recent = [hit for hit in self.hits if hit.at >= self.sample_started and hit.kind in kinds and not hit.used]
        if recent:
            return recent[-1]
        older = [hit for hit in self.hits if hit.kind in kinds and not hit.used]
        return older[-1] if older else None

    def _finish(self) -> VideoResult:
        warnings = list(self.item.warnings) + list(self.caption_warnings)
        if (
            self.result.startup_seconds is not None
            and self.result.startup_seconds > SLOW_STARTUP_SECONDS
            and not self.playback_failures
        ):
            warnings.append("Slow startup")
        for hit in self.hits:
            if hit.used:
                continue
            if hit.kind == "caption" and self.caption_failures:
                continue
            message = hit.message()
            if self.playback_failures:
                if message not in self.playback_failures:
                    self._fail_playback(message)
            else:
                recovered = f"Recovered {message}"
                if recovered not in warnings:
                    warnings.append(recovered)
        failures = self.playback_failures + self.caption_failures
        self.result.warnings = warnings
        self.result.failures = failures
        from tvutil.qa import classify

        self.result.status = classify(failures, warnings)
        self.result.elapsed = self.clock.elapsed()
        self.result.network_errors = [
            {
                "url": hit.url,
                "status": hit.status,
                "error": hit.error,
                "kind": hit.kind,
                "message": hit.message(),
            }
            for hit in self.hits
        ]
        try:
            self._remember_diagnostics(failed=bool(failures))
        except Exception as exc:
            self.clock.trace(f"diagnostics failed: {exc}")
        if self.result.status == "fail":
            self._capture()
        self._frozen_requests = []
        self._page_html = None
        self.page_snapshot = None
        self.console_messages.clear()
        self.js_exceptions.clear()
        return self.result

    def _remember_diagnostics(self, *, failed: bool) -> None:
        """Copy the network log, and on a failure the page, before the context closes."""
        now = time.monotonic()
        if failed:
            self.network.freeze(now)
            self._collect_page()
        view = self.network.view(now)
        if not failed:
            view = dict(view)
            view["outstanding"] = []
        self._frozen_requests = list(view.get("requests") or [])
        browser = self.page_snapshot or {}
        info = browser.get("info") if isinstance(browser.get("info"), dict) else None
        page_url = ""
        title = ""
        html = browser.get("html") if isinstance(browser.get("html"), str) else ""
        if info:
            page_url = redact_url(str(info.get("url") or ""))
            title = str(info.get("title") or "")
            info = dict(info)
            info["url"] = page_url
            if isinstance(info.get("video"), dict) and info["video"].get("currentSrc"):
                info["video"] = dict(info["video"])
                info["video"]["currentSrc"] = redact_url(str(info["video"]["currentSrc"]))
        challenge = cloudflare_challenge(
            requests=self._frozen_requests,
            title=title,
            page_url=page_url,
            html=html or "",
        )
        phase = None
        if failed:
            phase = (self.failure_phase or self.phase) if self.playback_failures else "captions"
        finished = datetime.now().astimezone()
        browser_errors = sum(1 for item in self.console_messages if item.get("type") == "error")
        browser_warnings = sum(1 for item in self.console_messages if item.get("type") == "warning")
        self.result.diagnostics = compact_diagnostics(
            view,
            video_id=self.item.identifier,
            phase=phase,
            started_at=self.wall_start.isoformat(timespec="seconds"),
            finished_at=finished.isoformat(timespec="seconds"),
            challenge=challenge,
            browser_errors=browser_errors,
            browser_warnings=browser_warnings,
            js_exceptions=len(self.js_exceptions),
        )
        self._browser_document = browser_snapshot(info, error=browser.get("error"))
        self._console_snapshot = list(self.console_messages)
        self._exception_snapshot = list(self.js_exceptions)
        self._page_html = html or None
        self._page_html_error = browser.get("error")

    def _collect_page(self) -> None:
        """Best-effort page read. A timeout here is recorded and then ignored."""
        info = None
        html = None
        error = None
        if self.page is None:
            self.page_snapshot = {"info": None, "html": None, "error": "page already closed"}
            return
        try:
            self.page.set_default_timeout(3000)
        except Exception as exc:
            self.page_snapshot = {"info": None, "html": None, "error": _clip_error(exc)}
            return
        try:
            try:
                info = self.page.evaluate(PAGE_DIAG_JS)
            except Exception as exc:
                error = _clip_error(exc)
            try:
                html = self.page.evaluate(
                    "() => document.documentElement ? document.documentElement.outerHTML : ''"
                )
            except Exception as exc:
                html_error = _clip_error(exc)
                error = f"{error}; html: {html_error}" if error else html_error
        finally:
            try:
                self.page.set_default_timeout(int(self.config.timeout * 1000))
            except Exception:
                pass
        if not isinstance(info, dict):
            info = None
        if not isinstance(html, str):
            html = None
        self.page_snapshot = {"info": info, "html": html, "error": error}

    def _capture(self) -> None:
        from pathlib import Path

        import json

        directory = Path(self.config.artifacts)
        directory.mkdir(parents=True, exist_ok=True)
        stem = safe_filename(self.item.identifier)
        name = stem
        suffix = 2
        while name in self.session.names:
            name = f"{stem}-{suffix}"
            suffix += 1
        self.session.names.add(name)
        screenshot = directory / f"{name}.png"
        log_path = directory / f"{name}.log"
        json_path = directory / f"{name}.json"
        html_path = directory / f"{name}.html"
        try:
            document = failure_document(
                identification={
                    "id": self.item.identifier,
                    "index": self.item.index,
                    "feed_id": self.item.feed_id,
                    "title": self.item.title,
                    "url": redact_url(self.item.url),
                    "elapsed_seconds": round(self.result.elapsed, 3),
                    "timeout_seconds": self.config.timeout,
                },
                failures=self.result.failures,
                warnings=self.result.warnings,
                diagnostics=self.result.diagnostics or {},
                requests=self._frozen_requests,
                browser=getattr(self, "_browser_document", browser_snapshot(None, error="page was not read")),
                console=getattr(self, "_console_snapshot", []),
                exceptions=getattr(self, "_exception_snapshot", []),
            )
            json_path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
            self.result.diagnostics_path = display_path(json_path)
        except Exception as exc:
            self.clock.trace(f"diagnostics json failed: {exc}")
        try:
            html_path.write_text(
                page_html(
                    getattr(self, "_page_html", None),
                    error=getattr(self, "_page_html_error", None),
                    redact=redact_text,
                ),
                encoding="utf-8",
            )
            self.result.page_path = display_path(html_path)
        except Exception as exc:
            self.clock.trace(f"page html failed: {exc}")
        if self.page is not None:
            try:
                self.page.screenshot(path=str(screenshot), timeout=5000)
                self.result.screenshot = display_path(screenshot)
            except Exception as exc:
                self.clock.trace(f"screenshot failed: {exc}")
        lines = [
            f"url: {redact_url(self.item.url)}",
            f"title: {self.item.title}",
            "status: fail",
            f"phase: {(self.result.diagnostics or {}).get('phase') or ''}",
            f"origins: {', '.join(self.session.origins)}",
            f"header: {QA_HEADER}: {QA_HEADER_VALUE}",
            format_cache_line(self.result.cache) or "cache: CF-Cache-Status was not seen",
            "",
            *self.clock.lines,
            "",
            "failures:",
            *(self.result.failures or ["Failed"]),
            "warnings:",
            *self.result.warnings,
        ]
        log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.result.log_path = display_path(log_path)

    def _state(self) -> dict | None:
        assert self.page is not None
        try:
            return self.page.evaluate(STATE_JS)
        except Exception:
            return None

    def _drain_events(self) -> None:
        assert self.page is not None
        try:
            events = self.page.evaluate(DRAIN_JS) or []
        except Exception:
            return
        for event in events:
            self.events.append(event)
            name = event.get("name")
            if self.config.debug or name in {"error", "waiting", "stalled"}:
                current = event.get("time") or 0
                self.clock.trace(f"media {name} t={current:.2f} ready={event.get('readyState')}")

    def _saw_since(self, name: str, mark: int) -> bool:
        return any(event.get("name") == name for event in self.events[mark:])

    def _maybe_log_size(self, state: dict) -> None:
        width = int(state.get("videoWidth") or 0)
        height = int(state.get("videoHeight") or 0)
        if not width or not height:
            return
        self.result.width = width
        self.result.height = height
        if not self._logged_size:
            self.clock.detail(f"Dimensions {width}x{height}")
            self._logged_size = True

    def _dump_timeout(self, state: dict | None) -> None:
        if not state:
            self.clock.trace("timeout video element missing")
            return
        self.clock.trace("timeout " + _format_state(state))


def _frame_delta(state: dict, base_frames: int, base_decoded: int | None) -> tuple[int, int | None]:
    presented = int(state.get("frames") or 0) - int(base_frames or 0)
    if state.get("decoded") is None or base_decoded is None:
        return presented, None
    return presented, int(state["decoded"]) - int(base_decoded)


def _moved(state: dict, base_frames: int, base_decoded: int | None) -> bool:
    presented, decoded = _frame_delta(state, base_frames, base_decoded)
    if presented > 0 or (decoded is not None and decoded > 0):
        return True
    return bool(state.get("videoWidth")) and bool(state.get("currentTime"))


def _request_key(request) -> str:
    impl = getattr(request, "_impl_obj", None)
    guid = getattr(impl, "_guid", None) if impl is not None else None
    if guid:
        return str(guid)
    return f"id:{id(request)}"


def _clip_error(exc: BaseException) -> str:
    text = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
    return text[:300]


def _format_state(state: dict) -> str:
    duration = state.get("duration")
    duration_text = f"{duration:.2f}" if isinstance(duration, (int, float)) else "?"
    current = state.get("currentTime")
    current_text = f"{current:.2f}" if isinstance(current, (int, float)) else "?"
    return (
        f"t={current_text}/{duration_text} paused={state.get('paused')} seeking={state.get('seeking')} "
        f"ended={state.get('ended')} ready={state.get('readyState')} network={state.get('networkState')} "
        f"size={state.get('videoWidth')}x{state.get('videoHeight')} frames={state.get('frames')} "
        f"decoded={state.get('decoded')} buffered={state.get('buffered')} "
        f"src={redact_url(state.get('currentSrc') or '')}"
    )
