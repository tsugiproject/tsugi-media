"""Download Kaltura captions into a folder that mirrors captions/.

The collection's media.yaml already names the partner, service URL, and
playlist. Matching uses a stored kaltura_id when it is set. Otherwise the
Kaltura title or file name is compared with the local title and file name,
and the durations have to be close.

Each pull can run again after a new upload. --apply writes a blank
kaltura_id, stores the hash of the raw Kaltura caption, and records
whether that caption was automatic or edited. captions/ stays put unless
--adopt is also set. Edited captions are then adopted after the
collection replacements. caption_by records where captions/ came from:
whisper, kaltura, or rev. kaltura_caption_by records whether the Kaltura
track is automatic or edited. A Rev caption stays until it is replaced
on purpose.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from tvutil.captions import (
    apply_rules,
    find_replacement_sidecars,
    load_rules,
    note_caption,
    print_replacement_count,
    srt_cues_changed,
)
from tvutil.catalog import Folder, as_int, caption_rel, entry_map, text_of, videos_in
from tvutil.cleanup import parse_srt, parse_vtt
from tvutil.segment import segment_written
from tvutil.yamlio import YamlError

DEFAULT_SERVICE = "https://www.kaltura.com"
USER_AGENT = "tsugi-media kaltura"
TIMEOUT = 60
DURATION_SLACK = 2
CLOCK_SUFFIX = re.compile(r"\s*\(\d{1,2}:\d{2}(?::\d{2})?\)\s*$")
VIDEO_SUFFIX = re.compile(r"\.(?:m4v|mp4|mov|webm|mkv|avi|mpg|mpeg)$", re.IGNORECASE)
NON_ALNUM = re.compile(r"[^a-z0-9]+")
CUE_MARK = re.compile(r"-->")
KALTURA_ENTRY_FIELDS = (
    "kaltura_id",
    "kaltura_caption_sha256",
    "kaltura_caption_by",
)


class KalturaError(RuntimeError):
    pass


@dataclass
class LocalVideo:
    rel: str
    title: str
    duration: int | None
    kaltura_id: str
    caption_by: str = ""
    kaltura_caption_sha256: str = ""
    kaltura_caption_by: str = ""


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
        caption_by = ""
        caption_sha = ""
        caption_source_by = ""
        raw = folder.entries.get(rel)
        if raw is not None:
            try:
                entry = entry_map(raw, rel)
            except YamlError:
                entry = {}
            title = text_of(entry.get("title"))
            duration = as_int(entry.get("duration"))
            kaltura_id = text_of(entry.get("kaltura_id"))
            caption_by = text_of(entry.get("caption_by"))
            caption_sha = text_of(entry.get("kaltura_caption_sha256")).lower()
            caption_source_by = text_of(entry.get("kaltura_caption_by"))
        found.append(
            LocalVideo(
                rel=rel,
                title=title,
                duration=duration,
                kaltura_id=kaltura_id,
                caption_by=caption_by,
                kaltura_caption_sha256=caption_sha,
                kaltura_caption_by=caption_source_by,
            )
        )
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
        automatic = 1 if caption_source(asset) == "automatic" else 0
        accuracy = as_int(asset.get("accuracy")) or 0
        default = 1 if asset.get("isDefault") or asset.get("default") else 0
        return (automatic, -accuracy, -default)

    return sorted(ready, key=score)[0]


def caption_source(asset: dict) -> str:
    """automatic when the Kaltura label says so, otherwise edited."""
    label = str(asset.get("label") or "").lower()
    if "automatic" in label:
        return "automatic"
    return "edited"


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


def caption_sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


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


def has_local_caption(folder: Path, video_rel: str) -> bool:
    return (folder / caption_rel(video_rel)).is_file() or local_caption_path(folder, video_rel) is not None


def rev_is_sticky(video: LocalVideo) -> bool:
    """True when captions/ already holds a Rev caption.

    Recording kaltura_caption_by: edited is not enough. --apply can store
    that field before --adopt writes captions/. Edited Kaltura is still
    Kaltura, not Rev.
    """
    return video.caption_by == "rev"


def should_adopt(
    video: LocalVideo,
    *,
    source: str,
    hash_changed: bool,
    force: bool,
    has_caption: bool,
) -> bool:
    """Whether captions/ should take this Kaltura track.

    A Rev caption is left alone. Automatic captions fill a missing local
    caption. They do not replace Whisper. Edited captions are adopted when
    they first appear, when the raw Kaltura hash changes, or when --force
    asks to run replacements again.
    """
    if rev_is_sticky(video):
        return False
    if source == "automatic":
        if has_caption and video.caption_by != "kaltura":
            return False
        if has_caption and not hash_changed and not force:
            return False
        return True
    if has_caption and video.caption_by == "kaltura" and not hash_changed and not force:
        return False
    return True


def pull(
    folder: Folder,
    client: KalturaClient,
    *,
    apply: bool,
    force: bool,
    adopt: bool = False,
    only: list[str] | None = None,
) -> tuple[int, bool]:
    _partner, _service, playlist_id = collection_kaltura(folder)
    client.start()
    remote = client.playlist(playlist_id)
    videos = local_videos(folder, only=only)
    matches = match_videos(videos, remote)
    extras = [] if only else unmatched_remote(remote, matches)
    rules = load_rules(find_replacement_sidecars(folder)) if apply and adopt else []
    failures = 0
    downloaded = 0
    adopted = 0
    unchanged = 0
    waiting = 0
    wrote_yaml = False

    print(folder.path)
    print(f"playlist {playlist_id}: {len(remote)} entries, {len(videos)} local videos")

    for item in matches:
        video = item.local
        if item.remote is None:
            print(f"miss   {video.rel}")
            print("       no Kaltura match by id, title, or file name")
            continue
        remote_entry = item.remote
        print(f"match  {video.rel}")
        print(f"       {remote_entry.id}  {remote_entry.name}  ({item.how})")
        if apply and _bootstrap_id(folder, video, remote_entry.id):
            wrote_yaml = True
            print(f"       kaltura_id {remote_entry.id}")
        elif not video.kaltura_id:
            print(f"       would set kaltura_id {remote_entry.id}")
        try:
            asset = pick_caption(client.captions(remote_entry.id))
        except KalturaError as exc:
            print(f"fail   {video.rel}")
            print(f"       {exc}")
            failures += 1
            continue
        if asset is None:
            print("wait   no ready English captions")
            waiting += 1
            continue
        source = caption_source(asset)
        label = text_of(asset.get("label")) or "English"
        print(f"       {label}  {source}")
        if source == "automatic" and (
            rev_is_sticky(video) or video.kaltura_caption_by == "edited"
        ):
            print("keep   edited caption stays; automatic is ignored")
            unchanged += 1
            continue
        suffix = caption_suffix(asset)
        dest = folder.path / kaltura_rel(video.rel, suffix)
        has_caption = has_local_caption(folder.path, video.rel)
        if not apply:
            print(f"get    {kaltura_rel(video.rel, suffix)}")
            print(f"       {_adopt_plan(video, source=source, has_caption=has_caption, adopt=adopt)}")
            continue
        try:
            raw = client.serve(str(asset["id"]))
            problem = caption_bytes_ok(raw, suffix)
            if problem:
                raise KalturaError(problem)
            digest = caption_sha256(raw)
            hash_changed = digest != video.kaltura_caption_sha256
            source_changed = source != video.kaltura_caption_by
            existing = dest if dest.is_file() else _existing_caption(dest.with_suffix(""))
            if existing is not None and existing != dest and existing.is_file() and (hash_changed or force):
                existing.unlink()
            if hash_changed or force or not dest.is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(raw)
                downloaded += 1
                print(f"wrote  {dest.relative_to(folder.path).as_posix()}  {label}")
            else:
                unchanged += 1
                print(f"have   {dest.relative_to(folder.path).as_posix()}  hash unchanged")
            if _store_caption_meta(folder, video.rel, digest, source):
                wrote_yaml = True
            if not adopt:
                print("keep   captions/")
            elif should_adopt(
                video,
                source=source,
                hash_changed=hash_changed or source_changed,
                force=force,
                has_caption=has_caption,
            ):
                _adopt_caption(folder, video.rel, raw, suffix, source, rules)
                adopted += 1
                if note_caption(folder, video.rel, by="kaltura"):
                    wrote_yaml = True
            else:
                print("keep   captions/")
            _print_compare(folder.path, video.rel, dest)
        except (KalturaError, ValueError, OSError) as exc:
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
    if waiting:
        print(f"{waiting} waiting for captions")
    if apply:
        print(f"{downloaded} downloaded, {unchanged} unchanged, {adopted} adopted")
        if not adopt:
            print("captions/ unchanged. Pass --adopt to write adopted tracks.")
    elif adopt:
        print("Dry run. Pass --apply --adopt to download captions and adopt into captions/.")
    else:
        print("Dry run. Pass --apply to write kaltura_id and download captions. Pass --adopt to also write captions/.")
    return (1 if failures else 0), wrote_yaml


def _adopt_plan(video: LocalVideo, *, source: str, has_caption: bool, adopt: bool) -> str:
    if not adopt:
        return "keep captions/"
    if rev_is_sticky(video):
        return "keep captions/"
    if source == "edited" and video.caption_by != "kaltura":
        return "would adopt into captions/ after replacements"
    if source == "edited":
        return "would adopt if the raw Kaltura hash changed"
    if not has_caption:
        return "would adopt automatic captions; none are local yet"
    return "keep captions/"


def _bootstrap_id(folder: Folder, video: LocalVideo, remote_id: str) -> bool:
    if video.kaltura_id == remote_id:
        return False
    if video.rel not in folder.entries:
        return False
    entry = entry_map(folder.entries[video.rel], video.rel)
    stored = text_of(entry.get("kaltura_id"))
    if stored == remote_id:
        return False
    entry["kaltura_id"] = remote_id
    folder.entries[video.rel] = entry
    video.kaltura_id = remote_id
    return True


def _store_caption_meta(folder: Folder, rel: str, digest: str, source: str) -> bool:
    if rel not in folder.entries:
        return False
    entry = entry_map(folder.entries[rel], rel)
    changed = False
    if text_of(entry.get("kaltura_caption_sha256")).lower() != digest:
        entry["kaltura_caption_sha256"] = digest
        changed = True
    if text_of(entry.get("kaltura_caption_by")) != source:
        entry["kaltura_caption_by"] = source
        changed = True
    if changed:
        folder.entries[rel] = entry
        print(f"       kaltura_caption_by {source}  kaltura_caption_sha256 {digest}")
    return changed


def _adopt_caption(
    folder: Folder,
    rel: str,
    raw: bytes,
    suffix: str,
    source: str,
    rules: list[tuple[str, str]],
) -> None:
    text = raw.decode("utf-8-sig")
    stem = re.sub(r"\.[^/]+$", "", rel)
    dest_stem = folder.path / "captions" / stem
    dest_stem.parent.mkdir(parents=True, exist_ok=True)
    if suffix == ".vtt":
        srt = _srt_from_vtt(text)
    else:
        srt = text if text.endswith("\n") else text + "\n"
    replaced = apply_rules(srt, rules, ".srt")
    dest_stem.with_suffix(".srt").write_text(replaced, encoding="utf-8")
    cues = parse_srt(replaced)
    texts = [cue.flat for cue in cues]
    dest_stem.with_suffix(".vtt").write_text(_vtt_from_cues(cues, texts), encoding="utf-8")
    dest_stem.with_suffix(".txt").write_text("\n".join(texts) + "\n", encoding="utf-8")
    print_replacement_count(srt_cues_changed(srt, replaced), "from Kaltura")
    segment_written(dest_stem)
    print(f"adopt  {caption_rel(rel)}  {source}")


def _vtt_from_cues(cues: list, texts: list[str]) -> str:
    blocks = ["WEBVTT"]
    for cue, spoken in zip(cues, texts):
        timing = cue.timing.replace(",", ".")
        blocks.append(f"{timing}\n{spoken}")
    return "\n\n".join(blocks) + "\n"


def _srt_from_vtt(text: str) -> str:
    cues = parse_vtt(text)
    blocks = []
    for index, cue in enumerate(cues, start=1):
        timing = cue.timing.replace(".", ",")
        if re.match(r"^\d{2}:\d{2}\.\d{3}", timing.strip()):
            timing = "00:" + timing.strip()
        spoken = "\n".join(line for line in cue.text_lines if line.strip()) or cue.flat
        blocks.append(f"{index}\n{timing}\n{spoken}")
    return "\n\n".join(blocks) + "\n"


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
