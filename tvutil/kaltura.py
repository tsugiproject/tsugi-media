"""Download Kaltura captions into a folder that mirrors captions/.

The collection's media.yaml already names the partner, service URL, and
playlist. Matching uses a stored kaltura_id when it is set. Otherwise the
Kaltura title or file name is compared with the local title and file name,
and the durations have to be close.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from tvutil.catalog import Folder, as_int, entry_map, text_of, videos_in
from tvutil.yamlio import YamlError

DEFAULT_SERVICE = "https://www.kaltura.com"
USER_AGENT = "tsugi-media kaltura"
TIMEOUT = 60
DURATION_SLACK = 2
CLOCK_SUFFIX = re.compile(r"\s*\(\d{1,2}:\d{2}(?::\d{2})?\)\s*$")
VIDEO_SUFFIX = re.compile(r"\.(?:m4v|mp4|mov|webm|mkv|avi|mpg|mpeg)$", re.IGNORECASE)
NON_ALNUM = re.compile(r"[^a-z0-9]+")
CUE_MARK = re.compile(r"-->")


class KalturaError(RuntimeError):
    pass


@dataclass
class LocalVideo:
    rel: str
    title: str
    duration: int | None
    kaltura_id: str


@dataclass
class RemoteEntry:
    id: str
    name: str
    duration: int | None


@dataclass
class Match:
    local: LocalVideo
    remote: RemoteEntry | None
    how: str


class KalturaClient:
    """Anonymous widget session. No partner secret."""

    def __init__(self, partner_id: str, service_url: str = DEFAULT_SERVICE) -> None:
        self.partner_id = str(partner_id).strip()
        self.service_url = (service_url or DEFAULT_SERVICE).rstrip("/")
        self.api_base = self.service_url
        if not self.api_base.endswith("/api_v3"):
            self.api_base += "/api_v3"
        self.ks = ""

    def start(self) -> None:
        payload = self._post(
            "session",
            "startWidgetSession",
            {"widgetId": f"_{self.partner_id}", "format": 1},
            with_ks=False,
        )
        ks = payload.get("ks") if isinstance(payload, dict) else None
        if not ks:
            raise KalturaError("Kaltura did not return a widget session")
        self.ks = str(ks)

    def playlist(self, playlist_id: str) -> list[RemoteEntry]:
        payload = self._post("playlist", "execute", {"id": playlist_id})
        if not isinstance(payload, list):
            raise KalturaError("Kaltura playlist response was not a list of entries")
        found: list[RemoteEntry] = []
        for item in payload:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            found.append(
                RemoteEntry(
                    id=str(item["id"]),
                    name=str(item.get("name") or ""),
                    duration=as_int(item.get("duration")),
                )
            )
        return found

    def captions(self, entry_id: str) -> list[dict]:
        payload = self._post(
            "caption_captionasset",
            "list",
            {
                "filter:objectType": "KalturaCaptionAssetFilter",
                "filter:entryIdEqual": entry_id,
                "pager:pageSize": 100,
            },
        )
        if not isinstance(payload, dict):
            raise KalturaError(f"{entry_id}: caption list was not an object")
        objects = payload.get("objects") or []
        if not isinstance(objects, list):
            raise KalturaError(f"{entry_id}: caption list had no objects")
        return [item for item in objects if isinstance(item, dict)]

    def serve(self, caption_id: str) -> bytes:
        query = urllib.parse.urlencode({"captionAssetId": caption_id, "ks": self.ks})
        url = f"{self.api_base}/service/caption_captionasset/action/serve?{query}"
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                return response.read()
        except urllib.error.URLError as exc:
            raise KalturaError(f"caption download failed: {exc.reason}") from exc

    def _post(self, service: str, action: str, params: dict, *, with_ks: bool = True) -> object:
        data = dict(params)
        data.setdefault("format", 1)
        if with_ks:
            if not self.ks:
                raise KalturaError("Kaltura session is not started")
            data["ks"] = self.ks
        encoded = urllib.parse.urlencode(data).encode()
        url = f"{self.api_base}/service/{service}/action/{action}"
        request = urllib.request.Request(
            url,
            data=encoded,
            headers={"User-Agent": USER_AGENT},
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise KalturaError(f"Kaltura request failed: {exc.reason}") from exc
        except json.JSONDecodeError as exc:
            raise KalturaError("Kaltura returned unreadable JSON") from exc
        if isinstance(payload, dict) and payload.get("objectType") == "KalturaAPIException":
            code = payload.get("code") or "error"
            message = payload.get("message") or "Kaltura request failed"
            raise KalturaError(f"Kaltura API {code}: {message}")
        return payload


def collection_kaltura(folder: Folder) -> tuple[str, str, str]:
    partner = text_of(folder.doc.get("kaltura_partner_id"))
    service = text_of(folder.doc.get("kaltura_service_url")) or DEFAULT_SERVICE
    playlist = text_of(folder.doc.get("kaltura_playlist_id"))
    if not partner:
        raise KalturaError("media.yaml has no kaltura_partner_id")
    if not playlist:
        raise KalturaError("media.yaml has no kaltura_playlist_id")
    return partner, service, playlist


def local_videos(folder: Folder, only: list[str] | None = None) -> list[LocalVideo]:
    wanted = set(only or [])
    found: list[LocalVideo] = []
    on_disk = set(videos_in(folder.path))
    for rel in videos_in(folder.path):
        if wanted and rel not in wanted:
            continue
        title = ""
        duration = None
        kaltura_id = ""
        raw = folder.entries.get(rel)
        if raw is not None:
            try:
                entry = entry_map(raw, rel)
            except YamlError:
                entry = {}
            title = text_of(entry.get("title"))
            duration = as_int(entry.get("duration"))
            kaltura_id = text_of(entry.get("kaltura_id"))
        found.append(LocalVideo(rel=rel, title=title, duration=duration, kaltura_id=kaltura_id))
    if wanted:
        missing = sorted(wanted - on_disk)
        for rel in missing:
            raise KalturaError(f"{rel} is not a video in this collection")
    return found


def normalize_name(text: str) -> str:
    text = CLOCK_SUFFIX.sub("", text or "")
    text = VIDEO_SUFFIX.sub("", text.strip())
    text = NON_ALNUM.sub(" ", text.lower())
    return " ".join(text.split())


def file_stem(rel: str) -> str:
    return VIDEO_SUFFIX.sub("", Path(rel).name)


def durations_close(left: int | None, right: int | None) -> bool:
    if left is None or right is None:
        return True
    return abs(left - right) <= DURATION_SLACK


def match_videos(local: list[LocalVideo], remote: list[RemoteEntry]) -> list[Match]:
    unused = {item.id: item for item in remote}
    matches: list[Match] = []
    pending: list[LocalVideo] = []

    for video in local:
        if video.kaltura_id and video.kaltura_id in unused:
            matches.append(Match(video, unused.pop(video.kaltura_id), "id"))
        else:
            pending.append(video)

    leftover: list[LocalVideo] = []
    for video in pending:
        chosen = _unique_name_match(video, list(unused.values()))
        if chosen is None:
            leftover.append(video)
            continue
        unused.pop(chosen.id)
        how = "title" if normalize_name(video.title) == normalize_name(chosen.name) else "file"
        matches.append(Match(video, chosen, how))

    for video in leftover:
        matches.append(Match(video, None, "none"))

    matches.sort(key=lambda item: item.local.rel)
    return matches


def unmatched_remote(remote: list[RemoteEntry], matches: list[Match]) -> list[RemoteEntry]:
    used = {item.remote.id for item in matches if item.remote is not None}
    return [item for item in remote if item.id not in used]


def pick_caption(assets: list[dict], language: str = "en") -> dict | None:
    ready = []
    for asset in assets:
        if str(asset.get("status")) != "2":
            continue
        lang = str(asset.get("languageCode") or "")
        if language != "all" and lang != language:
            continue
        if not asset.get("id"):
            continue
        ready.append(asset)
    if not ready:
        return None

    def score(asset: dict) -> tuple[int, int, int]:
        label = str(asset.get("label") or "").lower()
        automatic = 1 if "automatic" in label else 0
        accuracy = as_int(asset.get("accuracy")) or 0
        default = 1 if asset.get("isDefault") or asset.get("default") else 0
        return (automatic, -accuracy, -default)

    return sorted(ready, key=score)[0]


def caption_suffix(asset: dict) -> str:
    ext = re.sub(r"[^a-zA-Z0-9]", "", str(asset.get("fileExt") or "srt")).lower()
    if ext in {"vtt", "srt"}:
        return f".{ext}"
    return ".srt"


def kaltura_rel(video_rel: str, suffix: str = ".srt") -> str:
    stem = re.sub(r"\.[^/]+$", "", video_rel)
    return f"kaltura/{stem}{suffix}"


def caption_bytes_ok(raw: bytes, suffix: str) -> str | None:
    if not raw or raw.lstrip().startswith((b"<html", b"<!DOCTYPE", b'{"objectType":"KalturaAPIException"')):
        return "invalid caption response"
    text = raw.lstrip(b"\xef\xbb\xbf")
    if suffix == ".vtt" and not text.startswith(b"WEBVTT"):
        return "response was not WebVTT"
    if suffix == ".srt" and not re.search(rb"\d\d:\d\d:\d\d,\d{3}\s*-->\s*\d\d:", raw):
        return "response was not an SRT caption"
    return None


def cue_count(path: Path) -> int | None:
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return None
    return len(CUE_MARK.findall(text))


def local_caption_path(folder: Path, video_rel: str) -> Path | None:
    stem = folder / "captions" / re.sub(r"\.[^/]+$", "", video_rel)
    for suffix in (".srt", ".vtt"):
        path = stem.with_suffix(suffix)
        if path.is_file():
            return path
    return None


def pull(
    folder: Folder,
    client: KalturaClient,
    *,
    apply: bool,
    force: bool,
    only: list[str] | None = None,
) -> int:
    _partner, _service, playlist_id = collection_kaltura(folder)
    client.start()
    remote = client.playlist(playlist_id)
    videos = local_videos(folder, only=only)
    matches = match_videos(videos, remote)
    extras = [] if only else unmatched_remote(remote, matches)
    failures = 0
    downloaded = 0
    kept = 0

    print(folder.path)
    print(f"playlist {playlist_id}: {len(remote)} entries, {len(videos)} local videos")

    for item in matches:
        video = item.local
        if item.remote is None:
            print(f"miss   {video.rel}")
            print("       no Kaltura match by id, title, or file name")
            continue
        remote_entry = item.remote
        dest_stem = folder.path / "kaltura" / re.sub(r"\.[^/]+$", "", video.rel)
        existing = _existing_caption(dest_stem)
        print(f"match  {video.rel}")
        print(f"       {remote_entry.id}  {remote_entry.name}  ({item.how})")
        if existing is not None and not force:
            print(f"have   {existing.relative_to(folder.path).as_posix()}")
            kept += 1
            _print_compare(folder.path, video.rel, existing)
            continue
        if not apply:
            print(f"get    {kaltura_rel(video.rel)}")
            continue
        try:
            asset = pick_caption(client.captions(remote_entry.id))
            if asset is None:
                raise KalturaError("no ready English captions")
            suffix = caption_suffix(asset)
            raw = client.serve(str(asset["id"]))
            problem = caption_bytes_ok(raw, suffix)
            if problem:
                raise KalturaError(problem)
            dest = dest_stem.with_suffix(suffix)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
            downloaded += 1
            label = text_of(asset.get("label")) or "English"
            print(f"wrote  {dest.relative_to(folder.path).as_posix()}  {label}")
            _print_compare(folder.path, video.rel, dest)
        except KalturaError as exc:
            print(f"fail   {video.rel}")
            print(f"       {exc}")
            failures += 1

    for item in extras:
        print(f"extra  {item.id}  {item.name}")

    matched = sum(1 for item in matches if item.remote is not None)
    print(
        f"{matched} matched, {len(matches) - matched} unmatched, "
        f"{len(extras)} extra Kaltura entries"
    )
    if apply:
        print(f"{downloaded} downloaded, {kept} already present")
    else:
        print("Dry run. Pass --apply to download captions into kaltura/.")
    return 1 if failures else 0


def _unique_name_match(video: LocalVideo, candidates: list[RemoteEntry]) -> RemoteEntry | None:
    title = normalize_name(video.title)
    stem = normalize_name(file_stem(video.rel))
    hits: list[RemoteEntry] = []
    for item in candidates:
        name = normalize_name(item.name)
        if not name:
            continue
        if name not in {title, stem}:
            continue
        if not durations_close(video.duration, item.duration):
            continue
        hits.append(item)
    if len(hits) == 1:
        return hits[0]
    return None


def _existing_caption(stem: Path) -> Path | None:
    for suffix in (".srt", ".vtt"):
        path = stem.with_suffix(suffix)
        if path.is_file():
            return path
    return None


def _print_compare(root: Path, video_rel: str, kaltura_path: Path) -> None:
    local = local_caption_path(root, video_rel)
    remote_cues = cue_count(kaltura_path)
    if local is None or remote_cues is None:
        return
    local_cues = cue_count(local)
    if local_cues is None:
        return
    print(
        f"compare  {video_rel}  kaltura {remote_cues} cues  "
        f"{local.relative_to(root).as_posix()} {local_cues} cues"
    )
