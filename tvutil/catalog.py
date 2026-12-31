"""Scan one folder of videos and keep media.yaml in step with the files."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from tvutil.yamlio import YamlError, load_file, sorted_entry_paths, write_file

VIDEO_EXT = {".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi", ".mpg", ".mpeg"}
SKIP_COLLECTION_DIRS = {"captions", "whisper", "kaltura", "kaltura-upload", "caption-sources"}
CAPTION_EXT = {".vtt", ".srt"}
CAPTION_HEAD_LINES = 12
VTT_CUE = re.compile(
    r"(?:\d{1,2}:)?\d{2}:\d{2}\.\d{3}\s+-->\s+(?:\d{1,2}:)?\d{2}:\d{2}\.\d{3}"
)
SRT_CUE = re.compile(
    r"\d{1,2}:\d{2}:\d{2},\d{3}\s+-->\s+\d{1,2}:\d{2}:\d{2},\d{3}"
)
STILL_FORMATS = {
    "bmp_pipe",
    "gif",
    "image2",
    "image2pipe",
    "jpeg_pipe",
    "jpegls_pipe",
    "pam_pipe",
    "pgm_pipe",
    "pgmyuv_pipe",
    "png_pipe",
    "ppm_pipe",
    "sgi_pipe",
    "sunrast_pipe",
    "tiff_pipe",
    "webp_pipe",
    "xbm_pipe",
    "xwd_pipe",
}
NEW_FILE_COMMENT = [
    "# Drop this folder on Upload. Tsugi Video reads media.yaml.",
    "# collection is omitted so the selected collection is used.",
]


@dataclass
class Folder:
    path: Path
    preamble: list[str] = field(default_factory=list)
    doc: dict[str, Any] = field(default_factory=dict)
    exists: bool = False

    @property
    def yaml_path(self) -> Path:
        return self.path / "media.yaml"

    @property
    def entries(self) -> dict[str, Any]:
        entries = self.doc.get("entries")
        if entries is None:
            self.doc["entries"] = {}
            return self.doc["entries"]
        if not isinstance(entries, dict):
            raise YamlError("entries must be a mapping")
        return entries


def open_folder(folder: Path) -> Folder:
    folder = folder.expanduser().resolve()
    if not folder.is_dir():
        raise SystemExit(f"Not a folder: {folder}")
    found = Folder(path=folder)
    if found.yaml_path.is_file():
        found.preamble, found.doc = load_file(found.yaml_path)
        found.exists = True
        if "entries" not in found.doc or found.doc["entries"] is None:
            found.doc["entries"] = {}
        if not isinstance(found.doc["entries"], dict):
            raise YamlError("entries must be a mapping")
        drop_legacy_fields(found)
    else:
        found.preamble = list(NEW_FILE_COMMENT)
        found.doc = {"entries": {}}
    return found


def drop_legacy_fields(folder: Folder) -> None:
    """Forget leftover keys that the catalog no longer uses.

    The file on disk is left alone until the next save.
    """
    entries = folder.doc.get("entries")
    if not isinstance(entries, dict):
        return
    for entry in entries.values():
        if isinstance(entry, dict):
            entry.pop("ai_title", None)


def videos_in(folder: Path) -> list[str]:
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(folder):
        rel_dir = Path(dirpath).relative_to(folder)
        skip = set(SKIP_COLLECTION_DIRS)
        if rel_dir == Path("."):
            skip.add("archive")
        dirnames[:] = sorted(name for name in dirnames if not name.startswith(".") and name not in skip)
        for name in filenames:
            if name.startswith("."):
                continue
            if Path(name).suffix.lower() not in VIDEO_EXT:
                continue
            found.append((Path(dirpath) / name).relative_to(folder).as_posix())
    return sorted(found)


def caption_files_in(folder: Path) -> list[str]:
    """Every .vtt and .srt in the collection, including captions/ and whisper/."""
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(folder):
        rel_dir = Path(dirpath).relative_to(folder)
        dirnames[:] = sorted(name for name in dirnames if not name.startswith("."))
        if rel_dir == Path("."):
            dirnames[:] = [
                name
                for name in dirnames
                if name not in {"archive", "kaltura", "kaltura-upload", "caption-sources"}
            ]
        for name in filenames:
            if name.startswith("."):
                continue
            if Path(name).suffix.lower() not in CAPTION_EXT:
                continue
            found.append((Path(dirpath) / name).relative_to(folder).as_posix())
    return sorted(found)


def caption_problem(path: Path) -> str | None:
    """None when the first lines look like WebVTT or SRT. Otherwise why they do not."""
    try:
        raw = path.read_bytes()[:8192]
    except OSError as exc:
        return f"cannot read file: {exc}"
    if b"\0" in raw:
        return "file is not text"
    lines = raw.decode("utf-8-sig", errors="replace").splitlines()[:CAPTION_HEAD_LINES]
    suffix = path.suffix.lower()
    if suffix == ".vtt":
        return _vtt_problem(lines)
    if suffix == ".srt":
        return _srt_problem(lines)
    return None


def _vtt_problem(lines: list[str]) -> str | None:
    if not lines or all(line.strip() == "" for line in lines):
        return "empty file"
    first = lines[0].strip()
    if not re.match(r"WEBVTT(?:\s|$)", first):
        if first.isdigit() or any(SRT_CUE.search(line) for line in lines):
            return "looks like SRT; WebVTT must start with WEBVTT"
        return "does not start with WEBVTT"
    if any(VTT_CUE.search(line) for line in lines):
        return None
    if any(SRT_CUE.search(line) for line in lines):
        return "cue timing uses a comma; WebVTT uses a period"
    return "no WebVTT cue timing in the first lines"


def _srt_problem(lines: list[str]) -> str | None:
    nonempty = [line.strip() for line in lines if line.strip()]
    if not nonempty:
        return "empty file"
    if re.match(r"WEBVTT(?:\s|$)", nonempty[0]):
        return "looks like WebVTT; SRT starts with a cue number"
    if not re.fullmatch(r"\d+", nonempty[0]):
        return "does not start with a cue number"
    if len(nonempty) < 2:
        return "no cue timing in the first lines"
    if SRT_CUE.search(nonempty[1]):
        return None
    if VTT_CUE.search(nonempty[1]) or "-->" in nonempty[1]:
        return "cue timing uses a period; SRT uses a comma"
    return "second line is not an SRT cue timing"


def logical_key_from_path(relative: str) -> str:
    """Same key Tsugi Video builds when media.yaml leaves logical_key blank."""
    relative = relative.replace("\\", "/").strip().strip("/")
    slash = relative.rfind("/")
    directory = "" if slash < 0 else relative[:slash]
    base = relative if slash < 0 else relative[slash + 1 :]
    dot = base.rfind(".")
    if dot > 0:
        base = base[:dot]
    stem = base if directory == "" else f"{directory}/{base}"
    key = re.sub(r"[^A-Za-z0-9]", "_", stem).strip("_")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}", key):
        raise ValueError(f"{relative} cannot be a logical key")
    return key


def caption_rel(video_rel: str) -> str:
    stem = re.sub(r"\.[^/]+$", "", video_rel)
    return f"captions/{stem}.vtt"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def still_kind(path: Path) -> str | None:
    """A still image or document hiding behind a video suffix, from the first bytes."""
    try:
        with path.open("rb") as handle:
            head = handle.read(16)
    except OSError:
        return None
    if head.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        return "GIF"
    if head.startswith(b"BM"):
        return "BMP"
    if len(head) >= 12 and head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "WebP"
    if head.startswith(b"%PDF"):
        return "PDF"
    if head.startswith(b"PK"):
        return "ZIP"
    return None


def video_problem(path: Path, *, probe: bool = True) -> str | None:
    """None when the file is a video Tsugi Video can encode. Otherwise why it is not."""
    kind = still_kind(path)
    if kind:
        return f"file is a {kind}, not a video"
    if not probe:
        return None
    if shutil.which("ffprobe") is None:
        return "ffprobe is not installed; cannot confirm this is a video"
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except subprocess.TimeoutExpired:
        return "ffprobe timed out"
    if result.returncode != 0:
        err = (result.stderr or result.stdout).strip().splitlines()
        detail = err[-1] if err else "ffprobe could not read this file"
        return f"not a video: {detail}"
    try:
        data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return "ffprobe returned unreadable JSON"
    if not isinstance(data, dict):
        return "ffprobe returned unreadable JSON"
    fmt = data.get("format") if isinstance(data.get("format"), dict) else {}
    format_name = str(fmt.get("format_name") or "")
    names = {part.strip() for part in format_name.split(",") if part.strip()}
    if names & STILL_FORMATS:
        shown = format_name or "still image"
        return f"ffprobe sees {shown}, not a video"
    streams = data.get("streams") if isinstance(data.get("streams"), list) else []
    has_video = any(
        isinstance(stream, dict) and stream.get("codec_type") == "video" for stream in streams
    )
    if not has_video:
        return "no video stream"
    raw_duration = fmt.get("duration")
    try:
        duration = float(raw_duration)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0:
        return "no readable duration"
    return None


def probe_duration(path: Path) -> int | None:
    seconds, _created = probe_format(path)
    return seconds


def probe_container_creation(path: Path) -> str | None:
    _seconds, created = probe_format(path)
    return created


def probe_format(path: Path) -> tuple[int | None, str | None]:
    """Duration in whole seconds, and the container creation_time, when ffprobe can read them."""
    if shutil.which("ffprobe") is None:
        return None, None
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:format_tags=creation_time:stream_tags=creation_time",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None, None
    try:
        data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return None, None
    if not isinstance(data, dict):
        return None, None
    fmt = data.get("format") if isinstance(data.get("format"), dict) else {}
    seconds = _duration_seconds(fmt.get("duration"))
    created = _creation_time(fmt.get("tags"))
    if created is None:
        streams = data.get("streams") if isinstance(data.get("streams"), list) else []
        for stream in streams:
            if isinstance(stream, dict):
                created = _creation_time(stream.get("tags"))
                if created is not None:
                    break
    return seconds, created


def _duration_seconds(raw: Any) -> int | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if text == "" or text.upper() == "N/A":
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def _creation_time(tags: Any) -> str | None:
    if not isinstance(tags, dict):
        return None
    text = str(tags.get("creation_time") or "").strip()
    if text == "" or text.upper() == "N/A":
        return None
    return text


def duration_text(seconds: int) -> str:
    hours, rem = divmod(max(seconds, 0), 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def title_clock(seconds: int) -> str:
    hours, rem = divmod(max(seconds, 0), 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


# Trailing clock already written into a catalog title, as in "Owned rows (7:54)".
TITLE_CLOCK = re.compile(r"\s*\((?:\d+:)+\d+\)\s*$")


def retitle_duration(title: str, seconds: int) -> str:
    """Keep a title's words and replace a trailing duration clock.

    A title with no trailing clock is returned unchanged.
    """
    if TITLE_CLOCK.search(title) is None:
        return title
    bare = TITLE_CLOCK.sub("", title).rstrip()
    clock = title_clock(seconds)
    if bare == "":
        return f"({clock})"
    return f"{bare} ({clock})"


def as_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
        return int(value.strip())
    return None


def text_of(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def format_elapsed(seconds: float) -> str:
    """Clock text for a caption timing line: m:ss or h:mm:ss."""
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def entry_archived(entry: dict[str, Any]) -> bool:
    """True when media.yaml keeps the slot after the video was moved out."""
    value = entry.get("archived")
    if value is True:
        return True
    if isinstance(value, str) and value.strip().casefold() in {"true", "yes", "1"}:
        return True
    return False


def entry_map(entry: Any, rel: str) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise YamlError(f"{rel} is not a mapping")
    return entry


@dataclass
class Finding:
    kind: str
    rel: str
    detail: str


def check_folder(folder: Folder, *, hashes: bool, probe: bool = True) -> list[Finding]:
    findings: list[Finding] = []
    on_disk = videos_in(folder.path)
    disk_set = set(on_disk)
    entries = folder.entries
    keys_seen: dict[str, str] = {}
    probed: set[str] = set()
    have_ffprobe = shutil.which("ffprobe") is not None
    if probe and on_disk and not have_ffprobe:
        findings.append(
            Finding("media", ".", "ffprobe is not installed; video contents were not probed")
        )

    def note_video(rel: str) -> None:
        if not probe or rel in probed:
            return
        probed.add(rel)
        path = folder.path / rel
        if not path.is_file():
            return
        detail = video_problem(path, probe=have_ffprobe)
        if detail:
            findings.append(Finding("media", rel, detail))

    for rel, raw in entries.items():
        if _unsafe(rel):
            findings.append(Finding("unsafe", rel, "path leaves the folder"))
            continue
        try:
            entry = entry_map(raw, rel)
        except YamlError as exc:
            findings.append(Finding("bad", rel, str(exc)))
            continue
        key = text_of(entry.get("logical_key"))
        if key:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}", key):
                findings.append(Finding("key", rel, f"logical_key {key} uses characters Tsugi Video rejects"))
            elif key in keys_seen:
                findings.append(Finding("key", rel, f"logical_key {key} is also used by {keys_seen[key]}"))
            else:
                keys_seen[key] = rel
        collection = text_of(entry.get("collection"))
        if collection:
            findings.append(
                Finding(
                    "collection",
                    rel,
                    f"collection is {collection}; Tsugi Video skips an entry that names a different collection",
                )
            )
        path = folder.path / rel
        if rel not in disk_set:
            if not path.is_file():
                if entry_archived(entry):
                    continue
                findings.append(Finding("missing", rel, "named in media.yaml, not in the folder"))
            continue
        note_video(rel)
        disk_size = path.stat().st_size
        yaml_size = as_int(entry.get("size"))
        if yaml_size is None:
            findings.append(Finding("size", rel, f"size is blank; file is {disk_size} bytes"))
        elif yaml_size != disk_size:
            findings.append(Finding("size", rel, f"yaml {yaml_size} bytes; file is {disk_size}"))
        if hashes and (yaml_size is None or yaml_size == disk_size):
            yaml_sha = text_of(entry.get("sha256")).lower()
            actual = file_sha256(path)
            if yaml_sha == "":
                findings.append(Finding("sha256", rel, "sha256 is blank"))
            elif yaml_sha != actual:
                findings.append(Finding("sha256", rel, f"yaml {yaml_sha}; file is {actual}"))
        caption = folder.path / caption_rel(rel)
        if not caption.is_file():
            findings.append(Finding("captions", rel, "no captions file; Tsugi Video will transcribe"))
        else:
            caption_size = as_int(entry.get("caption_media_size"))
            if caption_size is not None and caption_size != disk_size:
                findings.append(
                    Finding(
                        "captions",
                        rel,
                        f"caption_media_size {caption_size}; file is {disk_size}; tv captions whisper, then tv captions adopt --force",
                    )
                )
        transcript = folder.path / Path(caption_rel(rel)).with_suffix(".txt")
        stored_ai = text_of(entry.get("ai_caption_sha256")).lower()
        if transcript.is_file() and stored_ai and stored_ai != file_sha256(transcript):
            findings.append(
                Finding(
                    "describe",
                    rel,
                    "ai_caption_sha256 does not match the caption transcript; tv describe will draft again",
                )
            )
        findings.extend(_source_hash_findings(folder, rel, entry))
    for rel in on_disk:
        note_video(rel)
        if rel not in entries:
            findings.append(Finding("new", rel, "in the folder, not in media.yaml"))
    for rel in caption_files_in(folder.path):
        detail = caption_problem(folder.path / rel)
        if detail:
            findings.append(Finding("caption", rel, detail))
    return findings


def _source_hash_findings(folder: Folder, rel: str, entry: dict) -> list[Finding]:
    """Warn when a stored caption-source hash no longer matches the file."""
    from tvutil.sources import (
        CAPTION_SOURCE_SHA,
        OLLAMA_FAILED_WHISPER_SHA,
        OLLAMA_STATUS,
        OLLAMA_WHISPER_SHA,
        SOURCE_NAMES,
        SOURCE_SHA,
        source_digest,
        source_hash_stale,
        stored_caption_by,
        stored_field,
        stored_sha,
        valid_source_file,
    )

    findings: list[Finding] = []
    for source in SOURCE_NAMES:
        if not source_hash_stale(folder, rel, source):
            continue
        field = SOURCE_SHA[source]
        findings.append(
            Finding(
                "sources",
                rel,
                f"{field} does not match caption-sources/{source}; the {source} file changed",
            )
        )
    by = stored_caption_by(folder, rel)
    adopted = stored_sha(folder, rel, CAPTION_SOURCE_SHA)
    current = source_digest(folder.path, by, rel) if by in SOURCE_NAMES else ""
    if adopted and current and adopted != current:
        findings.append(
            Finding(
                "sources",
                rel,
                f"{CAPTION_SOURCE_SHA} does not match caption-sources/{by}; tv captions adopt will republish",
            )
        )
    stored_from = text_of(entry.get(OLLAMA_WHISPER_SHA)).lower()
    whisper_hash = source_digest(folder.path, "whisper", rel)
    if stored_from and whisper_hash and stored_from != whisper_hash:
        findings.append(
            Finding(
                "sources",
                rel,
                "ollama_whisper_sha256 does not match the Whisper source; tv captions ollama will clean again",
            )
        )
    if stored_field(folder, rel, OLLAMA_STATUS).lower() == "failed":
        if valid_source_file(folder.path, "ollama", rel) is None:
            failed_from = stored_sha(folder, rel, OLLAMA_FAILED_WHISPER_SHA)
            if failed_from and whisper_hash and failed_from != whisper_hash:
                findings.append(
                    Finding(
                        "sources",
                        rel,
                        "ollama_status is failed and the Whisper source changed; tv captions ollama will clean again",
                    )
                )
            else:
                findings.append(
                    Finding(
                        "sources",
                        rel,
                        "ollama_status is failed; tv captions ollama --force will try again",
                    )
                )
    return findings


def problems(findings: list[Finding]) -> list[Finding]:
    """Captions, source hashes, and a stale AI draft are warnings. The catalog can still match the files."""
    return [item for item in findings if item.kind not in ("captions", "describe", "sources")]


def check_summary_lines(folder: Folder, findings: list[Finding]) -> list[str]:
    """Counts of videos probed and caption files whose opening lines were read."""
    videos = videos_in(folder.path)
    captions = caption_files_in(folder.path)
    vtt = [rel for rel in captions if Path(rel).suffix.lower() == ".vtt"]
    srt = [rel for rel in captions if Path(rel).suffix.lower() == ".srt"]
    media_failed = {item.rel for item in findings if item.kind == "media" and item.rel != "."}
    caption_failed = {item.rel for item in findings if item.kind == "caption"}
    probed = not any(item.kind == "media" and item.rel == "." for item in findings)
    lines: list[str] = []
    if videos and not probed:
        lines.append(
            f"{len(videos)} video file{'s' if len(videos) != 1 else ''} not probed; ffprobe is not installed"
        )
    else:
        ok = sum(1 for rel in videos if rel not in media_failed)
        lines.append(_checked_line(ok, len(videos), "file validated as video", "files validated as video"))
    vtt_ok = sum(1 for rel in vtt if rel not in caption_failed)
    srt_ok = sum(1 for rel in srt if rel not in caption_failed)
    lines.append(_checked_line(vtt_ok, len(vtt), "vtt file format checked", "vtt files format checked"))
    lines.append(
        _checked_line(srt_ok, len(srt), "srt file format checked", "srt files format checked")
    )
    return lines


def _checked_line(ok: int, total: int, one: str, many: str) -> str:
    noun = one if total == 1 else many
    if ok == total:
        return f"{total} {noun}"
    return f"{ok} of {total} {noun}"


def apply_meta(folder: Folder, *, only: list[str], everything: bool) -> list[str]:
    """Refresh size, sha256, duration, and container_creation, and fill a blank logical_key.

    Tags, descriptions, and every other field stay as they are. A title
    or AI title that already ends with a duration clock gets that clock
    from the newly read length. A title with no clock is left alone.
    A key that is already set is not replaced. A matching size keeps the
    existing sha256 unless --all is set. A size change is treated as a
    replaced file: duration and container_creation are read again and
    added_at is set to today.
    """
    notes: list[str] = []
    wanted = set(only)
    for rel, raw in list(folder.entries.items()):
        if wanted and rel not in wanted:
            continue
        if _unsafe(rel):
            notes.append(f"skip  {rel}  unsafe path")
            continue
        path = folder.path / rel
        if not path.is_file():
            notes.append(f"miss  {rel}")
            continue
        entry = entry_map(raw, rel)
        disk_size = path.stat().st_size
        yaml_size = as_int(entry.get("size"))
        have_sha = text_of(entry.get("sha256")) != ""
        have_key = text_of(entry.get("logical_key")) != ""
        have_duration = as_int(entry.get("duration")) is not None and text_of(entry.get("duration_text")) != ""
        have_container = text_of(entry.get("container_creation")) != ""
        size_differs = yaml_size != disk_size
        if (
            not everything
            and not size_differs
            and have_sha
            and have_duration
            and have_key
            and have_container
        ):
            notes.append(f"ok    {rel}")
            continue
        reasons = []
        if size_differs:
            reasons.append(f"size {yaml_size} -> {disk_size}")
        entry["size"] = disk_size
        if not have_key:
            entry["logical_key"] = logical_key_from_path(rel)
            reasons.append("logical_key")
        if everything or size_differs or not have_sha:
            entry["sha256"] = file_sha256(path)
            reasons.append("sha256")
        if everything or size_differs or not have_duration or not have_container:
            seconds, created = probe_format(path)
            if everything or size_differs or not have_duration:
                if seconds is None:
                    reasons.append("duration unread")
                else:
                    entry["duration"] = seconds
                    entry["duration_text"] = duration_text(seconds)
                    reasons.append(f"duration {entry['duration_text']}")
                    for field, label in (
                        ("title", "title duration"),
                        ("title_ai", "AI title duration"),
                    ):
                        current = text_of(entry.get(field))
                        if current == "":
                            continue
                        updated = retitle_duration(current, seconds)
                        if updated != current:
                            entry[field] = updated
                            reasons.append(label)
            if everything or size_differs or not have_container:
                if created is None:
                    reasons.append("Could not read container creation time; not essential")
                else:
                    entry["container_creation"] = created
                    reasons.append("container_creation")
        if size_differs:
            entry["added_at"] = today()
            reasons.append("added_at")
        folder.entries[rel] = entry
        notes.append(f"meta  {rel}  " + ", ".join(reasons))
    if wanted:
        for rel in only:
            if rel not in folder.entries:
                notes.append(f"miss  {rel}  not in media.yaml")
    return notes


def add_missing(folder: Folder, *, hint: str | None) -> list[str]:
    """Add an entry for each video that media.yaml does not already name."""
    notes: list[str] = []
    if hint:
        folder.doc["course_hint"] = hint
        notes.append("course_hint set")
    for rel in videos_in(folder.path):
        if rel in folder.entries:
            notes.append(f"ok    {rel}")
            continue
        path = folder.path / rel
        entry = new_entry(path, rel)
        folder.entries[rel] = entry
        notes.append(f"add   {rel}  {entry['logical_key']}  {entry['title']}")
    return notes


def default_title(rel: str, seconds: int | None) -> str:
    """Filename stem used when a video is first added to the catalog."""
    title = Path(rel).stem
    if seconds is not None:
        title = f"{title} ({title_clock(seconds)})"
    return title


def new_entry(path: Path, rel: str) -> dict[str, Any]:
    """Catalog fields for a video that is being added to the collection."""
    seconds, created = probe_format(path)
    title = default_title(rel, seconds)
    entry: dict[str, Any] = {
        "logical_key": logical_key_from_path(rel),
        "title": title,
        "size": path.stat().st_size,
        "sha256": file_sha256(path),
        "added_at": today(),
    }
    if seconds is not None:
        entry["duration"] = seconds
        entry["duration_text"] = duration_text(seconds)
    if created is not None:
        entry["container_creation"] = created
    return entry


def today() -> str:
    return date.today().isoformat()


def save(folder: Folder) -> None:
    write_file(folder.yaml_path, folder.preamble, folder.doc)
    entries = folder.entries
    if isinstance(entries, dict):
        folder.doc["entries"] = {path: entries[path] for path in sorted_entry_paths(entries)}


def save_progress(folder: Folder) -> None:
    """Write media.yaml after one lecture so an abort leaves hashes matching disk."""
    save(folder)


def _unsafe(relative: str) -> bool:
    relative = relative.replace("\\", "/").strip()
    if relative == "" or relative.startswith("/") or "\0" in relative:
        return True
    if relative.startswith("./"):
        relative = relative[2:]
    return any(part in ("", ".", "..") for part in relative.split("/"))
