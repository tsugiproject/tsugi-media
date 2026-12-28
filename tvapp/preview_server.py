"""Localhost server for caption preview pages, videos, and WebVTT tracks."""

from __future__ import annotations

import mimetypes
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from tvutil.catalog import open_folder
from tvutil.yamlio import YamlError
from tvutil.preview import (
    caption_as_vtt,
    caption_stem,
    inventory_preview,
    preview_caption_file,
    preview_html,
    safe_collection_path,
    video_type,
)
from tvutil.sources import SOURCE_NAMES

ASSET_DIR = Path(__file__).resolve().parent / "preview"
ASSET_TYPES = {
    "style.css": "text/css; charset=utf-8",
    "preview.js": "application/javascript; charset=utf-8",
}


class PreviewServer:
    """One localhost server for the collection currently open in the window."""

    def __init__(self) -> None:
        self.root: Path | None = None
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int | None:
        if self._httpd is None:
            return None
        return int(self._httpd.server_address[1])

    def origin(self) -> str:
        if self.port is None:
            raise RuntimeError("preview server is not running")
        return f"http://127.0.0.1:{self.port}"

    def ensure(self, root: Path) -> str:
        self.root = root.resolve()
        if self._httpd is None:
            handler = _handler_for(self)
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            thread = threading.Thread(target=httpd.serve_forever, name="tv-preview", daemon=True)
            thread.start()
            self._httpd = httpd
            self._thread = thread
        return self.origin()

    def stop(self) -> None:
        httpd = self._httpd
        self._httpd = None
        self._thread = None
        if httpd is None:
            return
        httpd.shutdown()
        httpd.server_close()


def _handler_for(server: PreviewServer):
    class Handler(PreviewHandler):
        preview = server

    return Handler


class PreviewHandler(BaseHTTPRequestHandler):
    preview: PreviewServer

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch(body=False)

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch(body=True)

    def _dispatch(self, *, body: bool) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        root = self.preview.root
        if root is None:
            self._send(404, b"No collection", "text/plain; charset=utf-8", body=body)
            return
        if path.startswith("/assets/"):
            self._serve_asset(path[len("/assets/") :], body=body)
            return
        if path.startswith("/preview/"):
            self._serve_preview(root, path[len("/preview/") :], parsed.query, body=body)
            return
        if path.startswith("/media/"):
            self._serve_media(root, path[len("/media/") :], body=body)
            return
        if path.startswith("/captions/"):
            self._serve_caption(root, path[len("/captions/") :], body=body)
            return
        self._send(404, b"Not found", "text/plain; charset=utf-8", body=body)

    def _serve_asset(self, name: str, *, body: bool) -> None:
        if name not in ASSET_TYPES:
            self._send(404, b"Not found", "text/plain; charset=utf-8", body=body)
            return
        path = ASSET_DIR / name
        if not path.is_file():
            self._send(404, b"Not found", "text/plain; charset=utf-8", body=body)
            return
        data = path.read_bytes()
        self._send(200, data, ASSET_TYPES[name], body=body)

    def _serve_preview(self, root: Path, rel: str, query: str, *, body: bool) -> None:
        video = safe_collection_path(root, rel)
        if video is None or not video.is_file():
            self._send(404, b"Video not found", "text/plain; charset=utf-8", body=body)
            return
        try:
            folder = open_folder(root)
            inventory = inventory_preview(folder, rel)
        except (OSError, YamlError, ValueError):
            self._send(500, b"Could not read this collection", "text/plain; charset=utf-8", body=body)
            return
        source = (parse_qs(query).get("source") or [""])[0]
        page = preview_html(inventory, source=source).encode("utf-8")
        self._send(200, page, "text/html; charset=utf-8", body=body)

    def _serve_media(self, root: Path, rel: str, *, body: bool) -> None:
        video = safe_collection_path(root, rel)
        if video is None or not video.is_file():
            self._send(404, b"Video not found", "text/plain; charset=utf-8", body=body)
            return
        self._send_file(video, video_type(video), body=body)

    def _serve_caption(self, root: Path, rest: str, *, body: bool) -> None:
        source, _, stem = rest.partition("/")
        if source not in ("production",) + SOURCE_NAMES or not stem.endswith(".vtt"):
            self._send(404, b"Caption not found", "text/plain; charset=utf-8", body=body)
            return
        rel_stem = stem[: -len(".vtt")]
        if safe_collection_path(root, rel_stem) is None:
            self._send(404, b"Caption not found", "text/plain; charset=utf-8", body=body)
            return
        path = preview_caption_file(caption_stem(root, source, rel_stem))
        if path is None:
            self._send(404, b"Caption not found", "text/plain; charset=utf-8", body=body)
            return
        try:
            data = caption_as_vtt(path).encode("utf-8")
        except (OSError, ValueError):
            self._send(404, b"Caption not found", "text/plain; charset=utf-8", body=body)
            return
        self._send(200, data, "text/vtt; charset=utf-8", body=body)

    def _send_file(self, path: Path, content_type: str, *, body: bool) -> None:
        size = path.stat().st_size
        start = 0
        end = size - 1
        status = 200
        range_header = self.headers.get("Range")
        if range_header:
            parsed = _parse_range(range_header, size)
            if parsed is None:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
                return
            start, end = parsed
            status = 206
        length = 0 if size == 0 else end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", content_type or mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if not body or length == 0:
            return
        with path.open("rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining:
                chunk = handle.read(min(1024 * 256, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def _send(self, status: int, data: bytes, content_type: str, *, body: bool) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if body:
            self.wfile.write(data)


def _parse_range(header: str, size: int) -> tuple[int, int] | None:
    if not header.startswith("bytes=") or size <= 0:
        return None
    spec = header[len("bytes=") :].strip()
    if "," in spec:
        return None
    start_text, _, end_text = spec.partition("-")
    try:
        if start_text == "":
            suffix = int(end_text)
            if suffix <= 0:
                return None
            start = max(0, size - suffix)
            end = size - 1
        else:
            start = int(start_text)
            end = int(end_text) if end_text else size - 1
    except ValueError:
        return None
    if start < 0 or end < start or start >= size:
        return None
    return start, min(end, size - 1)
