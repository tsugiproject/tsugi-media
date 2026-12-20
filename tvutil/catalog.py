"""Scan one folder of videos and keep media.yaml in step with the files."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tvutil.yamlio import YamlError, load_file, write_file

VIDEO_EXT = {".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi", ".mpg", ".mpeg"}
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
    else:
        found.preamble = list(NEW_FILE_COMMENT)
        found.doc = {"entries": {}}
    return found


def videos_in(folder: Path) -> list[str]:
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(folder):
        rel_dir = Path(dirpath).relative_to(folder)
        skip = {"captions", "whisper"}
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


def probe_duration(path: Path) -> int | None:
    if shutil.which("ffprobe") is None:
        return None
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    raw = result.stdout.strip()
    if not raw or raw.upper() == "N/A":
        return None
    try:
        return int(float(raw))
    except ValueError:
        return None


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


def check_folder(folder: Folder, *, hashes: bool) -> list[Finding]:
    findings: list[Finding] = []
    on_disk = videos_in(folder.path)
    disk_set = set(on_disk)
    entries = folder.entries
    keys_seen: dict[str, str] = {}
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
                        f"caption_media_size {caption_size}; file is {disk_size}; tv captions will transcribe again",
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
    for rel in on_disk:
        if rel not in entries:
            findings.append(Finding("new", rel, "in the folder, not in media.yaml"))
    return findings


def problems(findings: list[Finding]) -> list[Finding]:
    """Captions and a stale AI draft are warnings. The catalog can still match the files."""
    return [item for item in findings if item.kind not in ("captions", "describe")]


def apply_meta(folder: Folder, *, only: list[str], everything: bool) -> list[str]:
    """Refresh size, sha256, and duration, and fill a blank logical_key.

    Titles, tags, descriptions, and every other field stay as they are.
    A key that is already set is not replaced. A matching size keeps the
    existing sha256 unless --all is set.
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
        size_differs = yaml_size != disk_size
        if not everything and not size_differs and have_sha and have_duration and have_key:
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
        if everything or not have_duration:
            seconds = probe_duration(path)
            if seconds is None:
                reasons.append("duration unread")
            else:
                entry["duration"] = seconds
                entry["duration_text"] = duration_text(seconds)
                reasons.append(f"duration {entry['duration_text']}")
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
        seconds = probe_duration(path)
        title = Path(rel).stem
        if seconds is not None:
            title = f"{title} ({title_clock(seconds)})"
        entry: dict[str, Any] = {
            "logical_key": logical_key_from_path(rel),
            "title": title,
            "size": path.stat().st_size,
            "sha256": file_sha256(path),
        }
        if seconds is not None:
            entry["duration"] = seconds
            entry["duration_text"] = duration_text(seconds)
        folder.entries[rel] = entry
        notes.append(f"add   {rel}  {entry['logical_key']}  {title}")
    return notes


def save(folder: Folder) -> None:
    write_file(folder.yaml_path, folder.preamble, folder.doc)


def _unsafe(relative: str) -> bool:
    relative = relative.replace("\\", "/").strip()
    if relative == "" or relative.startswith("/") or "\0" in relative:
        return True
    if relative.startswith("./"):
        relative = relative[2:]
    return any(part in ("", ".", "..") for part in relative.split("/"))
