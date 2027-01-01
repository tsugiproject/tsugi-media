"""Open, inspect, edit, and safely save one media collection.

This module has no Qt imports. The desktop app and the tests both call it.
Catalog scanning, caption paths, and media.yaml reading stay in the existing
tvutil modules.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from tvutil.captions import caption_end_seconds, video_seconds
from tvutil.describe import caption_hash_stale, describe, drafts_broken
from tvutil.sources import (
    SOURCE_NAMES,
    SOURCE_ROOT,
    adopt_captions,
    adopt_plan,
    adopt_whisper_hashes,
    generate_whisper,
    published_exists,
    published_stem,
    source_sidecars,
    source_stem,
    stored_caption_by,
    valid_source_file,
    video_stem,
    whisper_plan,
)
from tvutil.catalog import (
    NEW_FILE_COMMENT,
    Folder,
    add_missing,
    apply_meta,
    new_entry,
    today,
    as_int,
    VIDEO_EXT,
    caption_rel,
    check_folder,
    check_summary_lines,
    Finding,
    drop_legacy_fields,
    entry_archived,
    entry_map,
    logical_key_from_path,
    problems,
    text_of,
    videos_in,
)
from tvutil.yamlio import YamlError, dumps, entries_are_sorted, load_file, sorted_entry_paths, write_file

LOGICAL_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}")
ARCHIVE_ENV = "MEDIA_ARCHIVE"
ARCHIVE_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
CAPTION_SUFFIXES = (".vtt", ".srt", ".txt")
_ENV_ASSIGN = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
COLLECTION_FIELDS = (
    "course_hint",
    "extra_tags",
    "extra_description",
    "whisper_vocabulary",
    "whisper_replacements",
    "captions_replacements",
    "caption_cleanup",
    "caption_precedence",
)
KALTURA_COLLECTION_FIELDS = (
    "kaltura_partner_id",
    "kaltura_service_url",
    "kaltura_category_id",
    "kaltura_playlist_id",
)
ENTRY_TEXT_FIELDS = (
    "logical_key",
    "title",
    "title_ai",
    "tags",
    "tags_ai",
    "caption_at",
    "caption_by",
    "caption_source_sha256",
    "whisper_caption_sha256",
    "ollama_caption_sha256",
    "ollama_whisper_sha256",
    "ollama_status",
    "ollama_failed_reason",
    "ollama_failed_whisper_sha256",
    "rev_caption_sha256",
    "ai_caption_sha256",
    "added_at",
    "container_creation",
    "youtube_id",
    "md5",
)
ENTRY_INT_FIELDS = ("size", "duration", "caption_media_size")
ENTRY_BLOCK_FIELDS = ("description", "description_ai")
ENTRY_KNOWN_FIELDS = ENTRY_TEXT_FIELDS + ENTRY_INT_FIELDS + ENTRY_BLOCK_FIELDS + (
    "sha256",
    "duration_text",
)


class CollectionError(ValueError):
    """The selected path cannot be opened as a media collection."""


class ManifestConflict(RuntimeError):
    """media.yaml changed on disk after this collection was loaded."""


class ManifestInvalid(ValueError):
    """The in-memory manifest cannot be written."""


class ArchiveError(ValueError):
    """The video cannot be moved into the archive folder."""


class CaptionError(RuntimeError):
    """Captions could not be made for the selected video."""


class DescribeError(RuntimeError):
    """AI title, description, and tags could not be drafted."""


@dataclass
class MediaItem:
    rel: str
    in_manifest: bool
    video_exists: bool
    logical_key: str
    title: str
    duration_text: str
    caption_status: str
    video_status: str
    manifest_status: str
    status: str
    findings: list[str] = field(default_factory=list)
    problem: bool = False
    warning: bool = False


@dataclass
class ArchiveMove:
    rel: str
    day: str
    video: Path
    captions: list[Path]


HUMAN_CAPTION_SOURCES = ("rev", "kaltura")
CAPTION_END_SLACK = 2
CAPTION_TRAIL_SECONDS = 20


@dataclass
class HumanCaptionCheck:
    """Kaltura or Rev captions that Generate Captions would overwrite."""

    source: str
    video_seconds: int | None
    caption_seconds: float | None
    matches: bool
    published: bool


@dataclass
class Collection:
    folder: Folder
    saved_text: str
    disk_digest: str | None
    disk_mtime_ns: int | None
    archive_value: str = ""
    archive_saved: str = ""

    @property
    def path(self) -> Path:
        return self.folder.path

    @property
    def yaml_path(self) -> Path:
        return self.folder.yaml_path

    @property
    def name(self) -> str:
        return self.path.name


def find_collection(path: Path) -> Path:
    """Return the collection folder for a selected path.

    media.yaml lives at the collection root. A selected subfolder walks up
    until that file is found. A folder with videos and no media.yaml yet is
    opened as itself, the same way ``tv`` does.
    """
    path = path.expanduser()
    if path.is_file():
        path = path.parent
    if not path.exists():
        raise CollectionError(f"Not found: {path}")
    if not path.is_dir():
        raise CollectionError(f"Not a folder: {path}")
    current = path.resolve()
    if (current / "media.yaml").is_file():
        return current
    walker = current
    while True:
        parent = walker.parent
        if parent == walker:
            break
        walker = parent
        if (walker / "media.yaml").is_file():
            return walker
    return current


def open_collection(path: Path) -> Collection:
    """Load a collection. Does not create media.yaml."""
    root = find_collection(path)
    folder = Folder(path=root)
    yaml_path = folder.yaml_path
    if yaml_path.is_file():
        try:
            folder.preamble, folder.doc = load_file(yaml_path)
        except YamlError as exc:
            raise CollectionError(f"media.yaml: {exc}") from exc
        folder.exists = True
        if "entries" not in folder.doc or folder.doc["entries"] is None:
            folder.doc["entries"] = {}
        if not isinstance(folder.doc["entries"], dict):
            raise CollectionError("media.yaml: entries must be a mapping")
        drop_legacy_fields(folder)
    else:
        folder.preamble = list(NEW_FILE_COMMENT)
        folder.doc = {"entries": {}}
    digest, mtime = _disk_stamp(yaml_path)
    archive_value = media_archive_value_from_text(media_env_text_at(root))
    return Collection(
        folder=folder,
        saved_text=_dump(folder),
        disk_digest=digest,
        disk_mtime_ns=mtime,
        archive_value=archive_value,
        archive_saved=archive_value,
    )


def reload_collection(collection: Collection) -> Collection:
    return open_collection(collection.path)


def is_dirty(collection: Collection) -> bool:
    if collection.folder.entries and not entries_are_sorted(collection.folder.entries):
        return True
    return _dump(collection.folder) != collection.saved_text or collection.archive_value != collection.archive_saved


def current_text(collection: Collection) -> str:
    return _dump(collection.folder)


def inventory(
    collection: Collection,
    *,
    probe: bool = True,
    previous: list[MediaItem] | None = None,
) -> list[MediaItem]:
    """Rows for the media table: manifest entries plus videos only on disk.

    probe=False skips ffprobe. Pass the last rows as previous so media
    findings from the last probe stay on the table.
    """
    folder = collection.folder
    findings = check_folder(folder, hashes=False, probe=probe)
    if not probe and previous:
        findings.extend(_kept_media_findings(previous, findings))
    by_rel: dict[str, list] = {}
    for item in findings:
        by_rel.setdefault(item.rel, []).append(item)
    names = set(folder.entries) | set(videos_in(folder.path))
    rows: list[MediaItem] = []
    for rel in sorted(names):
        rows.append(_item(folder, rel, by_rel.get(rel, [])))
    return rows


def _kept_media_findings(previous: list[MediaItem], findings: list[Finding]) -> list[Finding]:
    have = {(item.kind, item.rel, item.detail) for item in findings}
    kept: list[Finding] = []
    for row in previous:
        for text in row.findings:
            if not text.startswith("media: "):
                continue
            detail = text[7:]
            key = ("media", row.rel, detail)
            if key in have:
                continue
            kept.append(Finding("media", row.rel, detail))
            have.add(key)
    return kept


def collection_values(collection: Collection) -> dict[str, str]:
    values: dict[str, str] = {}
    for key in collection_keys(collection):
        values[key] = _display(collection.folder.doc.get(key))
    return values


def collection_keys(collection: Collection) -> list[str]:
    keys: list[str] = []
    for key in COLLECTION_FIELDS:
        keys.append(key)
    for key in collection.folder.doc:
        if key != "entries" and key not in keys:
            keys.append(key)
    return keys


def visible_collection_keys(collection: Collection) -> list[str]:
    """Collection keys for the editor. Kaltura stays hidden until one value is set."""
    keys = collection_keys(collection)
    if kaltura_in_use(collection):
        for key in KALTURA_COLLECTION_FIELDS:
            if key not in keys:
                keys.append(key)
        return keys
    return [key for key in keys if not key.startswith("kaltura_")]


def kaltura_in_use(collection: Collection) -> bool:
    """True when any collection or entry Kaltura field has a value."""
    for key, value in collection.folder.doc.items():
        if key.startswith("kaltura_") and _field_set(value):
            return True
    for raw in collection.folder.entries.values():
        if isinstance(raw, dict) and any(_field_set(raw.get(key)) for key in (
            "kaltura_id",
            "kaltura_caption_sha256",
            "kaltura_caption_by",
        )):
            return True
    return False


def _field_set(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str) and value.strip() == "":
        return False
    return True


def extra_collection_fields(collection: Collection) -> dict[str, Any]:
    skip = set(COLLECTION_FIELDS) | {"entries"}
    return {key: value for key, value in collection.folder.doc.items() if key not in skip}


def set_collection_field(collection: Collection, key: str, value: str) -> None:
    text = value.strip() if key != "extra_description" else value.rstrip()
    current = collection.folder.doc.get(key)
    if text == "":
        if key in collection.folder.doc and current is None:
            return
        collection.folder.doc.pop(key, None)
        return
    if isinstance(current, bool):
        lowered = text.casefold()
        if lowered in {"true", "false"}:
            collection.folder.doc[key] = lowered == "true"
            return
    if isinstance(current, int) and not isinstance(current, bool):
        number = as_int(text)
        if number is not None:
            collection.folder.doc[key] = number
            return
    collection.folder.doc[key] = text


def media_env_text(collection: Collection) -> str:
    return media_env_text_at(collection.path)


def media_env_text_at(folder: Path) -> str:
    path = folder / "media.env"
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def media_archive_value_from_text(text: str) -> str:
    found = ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped == "" or stripped.startswith("#"):
            continue
        match = _ENV_ASSIGN.match(stripped)
        if match and match.group(1) == ARCHIVE_ENV:
            found = _unquote_env(match.group(2).strip())
    return found


def set_media_archive(collection: Collection, value: str) -> None:
    collection.archive_value = value.strip()


def archive_root(collection: Collection) -> Path | None:
    raw = collection.archive_value.strip()
    if raw == "":
        return None
    path = Path(os.path.expandvars(raw)).expanduser()
    if not path.is_absolute():
        path = collection.path / path
    return path.resolve()


def archive_ready(collection: Collection) -> bool:
    """True when MEDIA_ARCHIVE is set and that folder exists."""
    root = archive_root(collection)
    return root is not None and root.is_dir()


def save_media_env(collection: Collection) -> bool:
    """Write MEDIA_ARCHIVE into media.env when that setting changed."""
    if collection.archive_value == collection.archive_saved:
        return False
    path = collection.path / "media.env"
    current = media_env_text(collection)
    updated = write_media_env_var(current, ARCHIVE_ENV, collection.archive_value)
    path.write_text(updated, encoding="utf-8")
    collection.archive_saved = collection.archive_value
    return True


def tsugi_media_root() -> Path:
    """The tsugi-media checkout that holds this package."""
    return Path(__file__).resolve().parent.parent


def media_env_template(root: Path) -> str:
    """Starter media.env for a new collection. MEDIA_ARCHIVE stays unset."""
    media_root = str(root.resolve())
    checkout = str(tsugi_media_root())
    return (
        "# Source from this folder before running tv or tv-media:\n"
        "#   source ./media.env\n"
        "\n"
        f"export MEDIA_ROOT={_quote_env(media_root)}\n"
        f"export TSUGI_MEDIA={_quote_env(checkout)}\n"
        'export LLAMA_CPP_MODEL="$HOME/models/Qwen3-4B-Q4_K_M.gguf"\n'
        "# Optional Ollama caption cleanup. Unset OLLAMA_MODEL skips the pass.\n"
        "# export OLLAMA_URL=http://localhost:11434\n"
        "# export OLLAMA_MODEL=qwen3-coder:30b\n"
        '# export OLLAMA_PROMPT="$MEDIA_ROOT/whisper/caption-cleanup.txt"\n'
        "# Caption segmentation defaults. Set WHISPER_MAX_LEN=0 or CAPTION_LINE_WIDTH=0 to disable.\n"
        "# export WHISPER_MAX_LEN=72\n"
        "# export WHISPER_SPLIT_ON_WORD=true\n"
        "# export CAPTION_LINE_WIDTH=36\n"
        "\n"
        'PWD_NOW="$(pwd -P)"\n'
        "\n"
        'case "$PWD_NOW" in\n'
        '  "$MEDIA_ROOT"|"$MEDIA_ROOT"/*) ;;\n'
        "  *)\n"
        '    echo "ERROR: media.env is for this folder; pwd is $PWD_NOW" >&2\n'
        '    echo "       expected under $MEDIA_ROOT" >&2\n'
        "    return 1 2>/dev/null || exit 1\n"
        "    ;;\n"
        "esac\n"
        "\n"
        'case ":$PATH:" in\n'
        '  *":$TSUGI_MEDIA/bin:"*) ;;\n'
        '  *) export PATH="$TSUGI_MEDIA/bin:$PATH" ;;\n'
        "esac\n"
        "\n"
        'echo "media.env: ready (pwd=$PWD_NOW); run tv help for commands"\n'
    )


def bootstrap_collection(path: Path) -> Path:
    """Create a collection folder with media.env and a starter media.yaml.

    An existing media.yaml is left alone. An existing media.env is refused.
    Videos already in the folder stay put. Archive, captions, and whisper
    folders are not created.
    """
    root = path.expanduser()
    if root.exists() and not root.is_dir():
        raise CollectionError(f"Not a folder: {root}")
    if (root / "media.env").is_file():
        raise CollectionError(f"{root} already has media.env. Open that collection instead.")
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    yaml_path = root / "media.yaml"
    if not yaml_path.is_file():
        write_file(yaml_path, list(NEW_FILE_COMMENT), {"entries": {}})
    (root / "media.env").write_text(media_env_template(root), encoding="utf-8")
    return root


def write_media_env_var(text: str, name: str, value: str) -> str:
    """Replace or insert one assignment. Leave the rest of media.env alone."""
    assignment = f'export {name}={_quote_env(value)}' if value else ""
    lines = text.splitlines()
    replaced = False
    out: list[str] = []
    insert_at: int | None = None
    for line in lines:
        stripped = line.strip()
        match = _ENV_ASSIGN.match(stripped) if stripped and not stripped.startswith("#") else None
        if match and match.group(1) == name:
            if not replaced and assignment:
                out.append(assignment)
            replaced = True
            continue
        out.append(line)
        if match and match.group(1) == "MEDIA_ROOT":
            insert_at = len(out)
    if not replaced and assignment:
        if insert_at is None:
            if out and out[-1] != "":
                out.append("")
            out.append(assignment)
        else:
            out.insert(insert_at, assignment)
    body = "\n".join(out)
    if body and not body.endswith("\n"):
        body += "\n"
    if not body and assignment:
        body = assignment + "\n"
    return body


def entry_values(collection: Collection, rel: str) -> dict[str, Any]:
    raw = collection.folder.entries.get(rel)
    if raw is None:
        return {}
    return dict(entry_map(raw, rel))


def extra_entry_fields(collection: Collection, rel: str) -> dict[str, Any]:
    values = entry_values(collection, rel)
    extras = {key: value for key, value in values.items() if key not in ENTRY_KNOWN_FIELDS}
    if not kaltura_in_use(collection):
        extras.pop("kaltura_id", None)
        extras.pop("kaltura_caption_sha256", None)
        extras.pop("kaltura_caption_by", None)
    return extras


def set_entry_field(collection: Collection, rel: str, key: str, value: Any) -> None:
    if rel not in collection.folder.entries:
        raise CollectionError(f"{rel} is not in media.yaml")
    entry = entry_map(collection.folder.entries[rel], rel)
    if key in ENTRY_INT_FIELDS:
        if value is None or (isinstance(value, str) and value.strip() == ""):
            entry.pop(key, None)
        else:
            number = as_int(value) if not isinstance(value, int) else value
            if number is None:
                raise ManifestInvalid(f"{key} must be an integer")
            entry[key] = number
    elif key in ENTRY_BLOCK_FIELDS:
        text = "" if value is None else str(value)
        if text.strip() == "":
            entry.pop(key, None)
        else:
            if not text.endswith("\n"):
                text += "\n"
            entry[key] = text
    else:
        text = "" if value is None else str(value).strip()
        if text == "":
            entry.pop(key, None)
        else:
            entry[key] = text
    collection.folder.entries[rel] = entry


def add_discovered(collection: Collection, rels: list[str] | None = None) -> list[str]:
    """Add media.yaml entries for videos the file does not already name.

    Existing titles and keys stay as they are. Video files are not moved.
    """
    wanted = None if rels is None else set(rels)
    notes: list[str] = []
    if wanted is None:
        return add_missing(collection.folder, hint=None)
    for rel in videos_in(collection.folder.path):
        if rel not in wanted:
            continue
        if rel in collection.folder.entries:
            notes.append(f"ok    {rel}")
            continue
        notes.append(_add_one(collection.folder, rel))
    return notes


def discovered_files(collection: Collection) -> list[str]:
    return [rel for rel in videos_in(collection.folder.path) if rel not in collection.folder.entries]


RESERVED_FOLDERS = {"captions", "whisper", "kaltura", "kaltura-upload", "caption-sources", "archive"}


def folders_in(collection: Collection) -> list[str]:
    """Video folders in the collection, including empty ones."""
    found: list[str] = []
    root = collection.path
    for dirpath, dirnames, _filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root)
        skip = {"captions", "whisper", "kaltura", "kaltura-upload", "caption-sources"}
        if rel_dir == Path("."):
            skip.add("archive")
        dirnames[:] = sorted(name for name in dirnames if not name.startswith(".") and name not in skip)
        if rel_dir != Path("."):
            found.append(rel_dir.as_posix())
    return found


def add_folder(collection: Collection, name: str) -> str:
    """Create one folder at the collection root."""
    folder = name.strip().strip("/")
    if folder == "" or "/" in folder or "\\" in folder or folder.startswith("."):
        raise ArchiveError("folder name must be a single name")
    if folder in RESERVED_FOLDERS:
        raise ArchiveError(f"{folder} is reserved")
    if _unsafe(folder):
        raise ArchiveError(f"{folder}: path leaves the folder")
    dest = collection.path / folder
    if dest.exists():
        raise ArchiveError(f"{folder} is already in the collection")
    dest.mkdir()
    return folder


def add_video_file(collection: Collection, source: Path, *, folder: str = "") -> str:
    """Copy a video into the collection or one folder and catalog it.

    The source file is left where it is. A new media.yaml entry is written
    unless that path is already named. Size, sha256, duration, added_at,
    and container_creation come from the copied file. When the path is
    already named, a duration already in the title or AI title is updated
    from the copied file.
    """
    source = source.expanduser()
    if not source.is_file():
        raise ArchiveError(f"video is not a file: {source}")
    if source.suffix.lower() not in VIDEO_EXT:
        raise ArchiveError(f"{source.name} is not a video file")
    folder = folder.strip().strip("/")
    if folder:
        if _unsafe(folder) or folder.split("/")[0] in RESERVED_FOLDERS:
            raise ArchiveError(f"{folder}: path leaves the folder")
        dest_dir = collection.path / folder
        if not dest_dir.is_dir():
            raise ArchiveError(f"{folder} is not a folder in the collection")
        rel = f"{folder}/{source.name}"
    else:
        rel = source.name
    if _unsafe(rel):
        raise ArchiveError(f"{rel}: path leaves the folder")
    dest = collection.path / rel
    if dest.exists():
        raise ArchiveError(f"{rel} is already in the folder")
    if source.resolve() == dest.resolve():
        raise ArchiveError("choose a video from outside this slot")
    _ensure_unchanged(collection)
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copy2(source, dest)
        if rel in collection.folder.entries:
            entry = entry_map(collection.folder.entries[rel], rel)
            _clear_archived(entry)
            collection.folder.entries[rel] = entry
            _adopt_replaced_file(collection.folder, rel)
        else:
            collection.folder.entries[rel] = new_entry(dest, rel)
        save_collection(collection)
    except Exception:
        if dest.exists():
            dest.unlink()
        loaded = open_collection(collection.path)
        collection.folder.preamble = loaded.folder.preamble
        collection.folder.doc = loaded.folder.doc
        collection.folder.exists = loaded.folder.exists
        collection.saved_text = loaded.saved_text
        collection.disk_digest = loaded.disk_digest
        collection.disk_mtime_ns = loaded.disk_mtime_ns
        raise
    return rel


def delete_video(collection: Collection, rel: str) -> None:
    """Delete one video, its captions, and its media.yaml entry."""
    if _unsafe(rel):
        raise ArchiveError(f"{rel}: path leaves the folder")
    _ensure_unchanged(collection)
    video = collection.path / rel
    captions = caption_sidecars(collection, rel) + source_sidecars(collection.path, rel)
    try:
        if video.is_file():
            video.unlink()
        for caption in captions:
            caption.unlink()
        collection.folder.entries.pop(rel, None)
        save_collection(collection)
    except Exception:
        loaded = open_collection(collection.path)
        collection.folder.preamble = loaded.folder.preamble
        collection.folder.doc = loaded.folder.doc
        collection.folder.exists = loaded.folder.exists
        collection.saved_text = loaded.saved_text
        collection.disk_digest = loaded.disk_digest
        collection.disk_mtime_ns = loaded.disk_mtime_ns
        raise


def delete_folder(collection: Collection, folder: str) -> None:
    """Delete one folder, the videos and captions in it, and their media.yaml entries."""
    folder = folder.strip().strip("/")
    if folder == "" or _unsafe(folder) or folder.split("/")[0] in RESERVED_FOLDERS:
        raise ArchiveError(f"{folder}: path leaves the folder")
    path = collection.path / folder
    if not path.is_dir():
        raise ArchiveError(f"{folder} is not a folder in the collection")
    _ensure_unchanged(collection)
    prefix = folder + "/"
    rels = [rel for rel in list(collection.folder.entries) if rel == folder or rel.startswith(prefix)]
    rels.extend(rel for rel in videos_in(collection.path) if rel.startswith(prefix) and rel not in rels)
    try:
        for rel in rels:
            video = collection.path / rel
            if video.is_file():
                video.unlink()
            for caption in caption_sidecars(collection, rel) + source_sidecars(collection.path, rel):
                caption.unlink()
            collection.folder.entries.pop(rel, None)
        caption_dir = collection.path / "captions" / folder
        if caption_dir.is_dir():
            shutil.rmtree(caption_dir)
        for source in SOURCE_NAMES:
            source_dir = collection.path / SOURCE_ROOT / source / folder
            if source_dir.is_dir():
                shutil.rmtree(source_dir)
        shutil.rmtree(path)
        save_collection(collection)
    except Exception:
        loaded = open_collection(collection.path)
        collection.folder.preamble = loaded.folder.preamble
        collection.folder.doc = loaded.folder.doc
        collection.folder.exists = loaded.folder.exists
        collection.saved_text = loaded.saved_text
        collection.disk_digest = loaded.disk_digest
        collection.disk_mtime_ns = loaded.disk_mtime_ns
        raise


def missing_files(collection: Collection) -> list[str]:
    missing: list[str] = []
    for rel, raw in collection.folder.entries.items():
        if (collection.folder.path / rel).is_file():
            continue
        entry = raw if isinstance(raw, dict) else {}
        if entry_archived(entry):
            continue
        missing.append(rel)
    return missing


def archived_files(collection: Collection) -> list[str]:
    found: list[str] = []
    for rel, raw in collection.folder.entries.items():
        if (collection.folder.path / rel).is_file():
            continue
        entry = raw if isinstance(raw, dict) else {}
        if entry_archived(entry):
            found.append(rel)
    return found


def validate_save(collection: Collection) -> list[str]:
    """Problems that should block writing media.yaml."""
    errors: list[str] = []
    try:
        _dump(collection.folder)
    except YamlError as exc:
        errors.append(str(exc))
        return errors
    entries = collection.folder.doc.get("entries")
    if entries is None:
        return errors
    if not isinstance(entries, dict):
        return ["entries must be a mapping"]
    keys_seen: dict[str, str] = {}
    for rel, raw in entries.items():
        if _unsafe(rel):
            errors.append(f"{rel}: path leaves the folder")
            continue
        if not isinstance(raw, dict):
            errors.append(f"{rel}: entry must be a mapping")
            continue
        key = text_of(raw.get("logical_key"))
        if key:
            if not LOGICAL_KEY.fullmatch(key):
                errors.append(f"{rel}: logical_key {key} uses characters Tsugi Video rejects")
            elif key in keys_seen:
                errors.append(f"{rel}: logical_key {key} is also used by {keys_seen[key]}")
            else:
                keys_seen[key] = rel
        collection = text_of(raw.get("collection"))
        if collection:
            errors.append(
                f"{rel}: collection is {collection}; Tsugi Video skips an entry that names a different collection"
            )
    return errors


def check_messages(collection: Collection, *, hashes: bool = False) -> list[str]:
    messages, _summary = check_report(collection, hashes=hashes)
    return messages


def check_report(collection: Collection, *, hashes: bool = False) -> tuple[list[str], list[str]]:
    findings = check_folder(collection.folder, hashes=hashes)
    messages = [f"{item.kind}: {item.rel}: {item.detail}" for item in findings]
    return messages, check_summary_lines(collection.folder, findings)


def save_collection(collection: Collection, *, overwrite: bool = False) -> bool:
    """Write media.yaml when the in-memory catalog has changed.

    Returns True when the file was written. An unmodified catalog is left
    alone so Git sees no extra change. The write is atomic. If the file on
    disk changed since it was loaded, ManifestConflict is raised unless
    overwrite is true.
    """
    errors = validate_save(collection)
    if errors:
        raise ManifestInvalid("\n".join(errors))
    text = _dump(collection.folder)
    wrote = False
    if text != collection.saved_text or (
        collection.folder.entries and not entries_are_sorted(collection.folder.entries)
    ):
        if not overwrite:
            _ensure_unchanged(collection)
        write_file(collection.yaml_path, collection.folder.preamble, collection.folder.doc)
        _sort_entries(collection.folder)
        collection.folder.exists = True
        collection.saved_text = _dump(collection.folder)
        collection.disk_digest, collection.disk_mtime_ns = _disk_stamp(collection.yaml_path)
        wrote = True
    if save_media_env(collection):
        wrote = True
    return wrote


def video_path(collection: Collection, rel: str) -> Path:
    return collection.path / rel


def caption_path(collection: Collection, rel: str) -> Path:
    return collection.path / caption_rel(rel)


def transcript_path(collection: Collection, rel: str) -> Path:
    return caption_path(collection, rel).with_suffix(".txt")


def caption_sidecars(collection: Collection, rel: str) -> list[Path]:
    base = caption_path(collection, rel)
    found: list[Path] = []
    for suffix in CAPTION_SUFFIXES:
        path = base.with_suffix(suffix)
        if path.is_file():
            found.append(path)
    return found


def archived_filename(name: str, day: str) -> str:
    path = Path(name)
    return f"{path.stem}-{day}{path.suffix}"


def archive_destination(collection: Collection, rel: str, day: str) -> Path:
    root = archive_root(collection)
    if root is None:
        raise ArchiveError("Set MEDIA_ARCHIVE in media.env before archiving a video")
    relative = Path(rel)
    return root / relative.parent / archived_filename(relative.name, day)


def archive_item(collection: Collection, rel: str, *, when: date | None = None) -> ArchiveMove:
    """Move one video and its captions into the archive folder.

    The live names stay in media.yaml, marked archived, so the same path can
    receive the next recording. Folders under the archive root are created
    when they are missing. Existing archive files are never overwritten.
    """
    if _unsafe(rel):
        raise ArchiveError(f"{rel}: path leaves the folder")
    source = collection.path / rel
    if not source.is_file():
        raise ArchiveError(f"{rel} is not in the folder")
    root = archive_root(collection)
    if root is None:
        raise ArchiveError("Set MEDIA_ARCHIVE in media.env before archiving a video")
    if not root.is_dir():
        raise ArchiveError(f"MEDIA_ARCHIVE folder does not exist: {root}")
    if root == collection.path.resolve():
        raise ArchiveError("MEDIA_ARCHIVE cannot be the collection folder itself")
    day = (when or date.today()).isoformat()
    if not ARCHIVE_DATE.fullmatch(day):
        raise ArchiveError(f"archive date must be YYYY-MM-DD, not {day}")
    dest_video = archive_destination(collection, rel, day)
    moves: list[tuple[Path, Path]] = [(source, dest_video)]
    dest_captions: list[Path] = []
    for caption in caption_sidecars(collection, rel):
        dest = root / Path(caption_rel(rel)).parent / archived_filename(caption.name, day)
        moves.append((caption, dest))
        dest_captions.append(dest)
    for caption in source_sidecars(collection.path, rel):
        dest = _archived_source_dest(root, collection.path, caption, day)
        moves.append((caption, dest))
        dest_captions.append(dest)
    for _src, dest in moves:
        if dest.exists():
            raise ArchiveError(f"archive already has {dest}")
    _ensure_unchanged(collection)
    previous = collection.folder.entries.get(rel)
    previous_copy = dict(previous) if isinstance(previous, dict) else previous
    done: list[tuple[Path, Path]] = []
    try:
        for src, dest in moves:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            done.append((src, dest))
        _mark_archived(collection, rel, day, dest_video, root)
        save_collection(collection)
    except Exception:
        for src, dest in reversed(done):
            if dest.exists() and not src.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dest), str(src))
        if previous_copy is None:
            collection.folder.entries.pop(rel, None)
        else:
            collection.folder.entries[rel] = previous_copy
        raise
    return ArchiveMove(rel=rel, day=day, video=dest_video, captions=dest_captions)


def unarchive_item(collection: Collection, rel: str) -> ArchiveMove:
    """Move an archived video and its captions back to the live names.

    The media.yaml slot stays. archived, archived_at, and archived_file are
    cleared. A file already sitting in the live path is left alone.
    """
    if _unsafe(rel):
        raise ArchiveError(f"{rel}: path leaves the folder")
    if rel not in collection.folder.entries:
        raise ArchiveError(f"{rel} is not in media.yaml")
    entry = entry_map(collection.folder.entries[rel], rel)
    if not entry_archived(entry):
        raise ArchiveError(f"{rel} is not marked archived")
    live = collection.path / rel
    if live.exists():
        raise ArchiveError(f"{rel} is already in the folder; refresh instead of unarchiving")
    root = archive_root(collection)
    if root is None:
        raise ArchiveError("Set MEDIA_ARCHIVE in media.env before unarchiving a video")
    if not root.is_dir():
        raise ArchiveError(f"MEDIA_ARCHIVE folder does not exist: {root}")
    source_video = _archived_video_path(collection, rel, entry, root)
    if not source_video.is_file():
        raise ArchiveError(f"archived video is missing: {source_video}")
    day = text_of(entry.get("archived_at"))
    moves: list[tuple[Path, Path]] = [(source_video, live)]
    restored_captions: list[Path] = []
    for suffix in CAPTION_SUFFIXES:
        live_caption = caption_path(collection, rel).with_suffix(suffix)
        source_caption = _archived_caption_path(root, rel, suffix, day, source_video)
        if source_caption is None:
            continue
        if live_caption.exists():
            raise ArchiveError(f"live caption already exists: {live_caption}")
        moves.append((source_caption, live_caption))
        restored_captions.append(live_caption)
    for live_caption in source_sidecars(collection.path, rel):
        if live_caption.exists():
            raise ArchiveError(f"live caption already exists: {live_caption}")
    for live_caption, archived_caption in _archived_source_pairs(collection, rel, day, source_video, root):
        if live_caption.exists():
            raise ArchiveError(f"live caption already exists: {live_caption}")
        moves.append((archived_caption, live_caption))
        restored_captions.append(live_caption)
    for src, dest in moves:
        if dest.exists():
            raise ArchiveError(f"already has {dest}")
        if not src.is_file():
            raise ArchiveError(f"archived file is missing: {src}")
    _ensure_unchanged(collection)
    previous_copy = dict(entry)
    done: list[tuple[Path, Path]] = []
    try:
        for src, dest in moves:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            done.append((src, dest))
        _clear_archived(entry)
        collection.folder.entries[rel] = entry
        save_collection(collection)
    except Exception:
        for src, dest in reversed(done):
            if dest.exists() and not src.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dest), str(src))
        collection.folder.entries[rel] = previous_copy
        raise
    return ArchiveMove(rel=rel, day=day, video=live, captions=restored_captions)


def accept_replacements(collection: Collection) -> list[str]:
    """Keep an archived media.yaml entry when a replacement video appears.

    The same path reuses the slot as-is. The same stem with a new extension,
    such as .mp4 replaced by .mov, keeps the entry and changes only the path.
    Keys and descriptions stay. A title or AI title that already ends with
    a duration clock gets that clock from the new file. Size, sha256, duration,
    added_at, and container_creation are refreshed from the new file.
    """
    found: list[str] = []
    for rel, raw in list(collection.folder.entries.items()):
        if not isinstance(raw, dict) or not entry_archived(raw):
            continue
        if not (collection.path / rel).is_file():
            continue
        _clear_archived(raw)
        collection.folder.entries[rel] = raw
        _adopt_replaced_file(collection.folder, rel)
        found.append(rel)
    archived_by_stem: dict[str, list[str]] = {}
    for rel, raw in collection.folder.entries.items():
        if not isinstance(raw, dict) or not entry_archived(raw):
            continue
        if (collection.path / rel).is_file():
            continue
        archived_by_stem.setdefault(_slot_stem(rel), []).append(rel)
    for rel in videos_in(collection.path):
        if rel in collection.folder.entries:
            continue
        matches = archived_by_stem.get(_slot_stem(rel), [])
        if len(matches) != 1:
            continue
        old = matches[0]
        entry = collection.folder.entries.pop(old)
        _clear_archived(entry)
        collection.folder.entries[rel] = entry
        _adopt_replaced_file(collection.folder, rel)
        found.append(rel)
        archived_by_stem[_slot_stem(rel)] = []
    return found


def refresh_metadata(collection: Collection, rel: str) -> list[str]:
    """Update size, sha256, duration, and container_creation. Keys stay.

    A title or AI title that already ends with a duration clock gets that
    clock from the file.

    The catalog is left dirty so Save can write media.yaml.
    """
    if rel not in collection.folder.entries:
        raise CollectionError(f"{rel} is not in media.yaml")
    if not (collection.path / rel).is_file():
        raise CollectionError(f"{rel} is not in the folder")
    return apply_meta(collection.folder, only=[rel], everything=True)


def caption_duration_matches(video_s: int | None, caption_s: float | None) -> bool:
    """True when the caption timeline looks like it belongs to this video.

    Captions often end a few seconds before the video. A last cue more than
    ``CAPTION_TRAIL_SECONDS`` before the end, or more than
    ``CAPTION_END_SLACK`` past it, is treated as a different recording.
    """
    if video_s is None or caption_s is None:
        return False
    caption_i = int(round(caption_s))
    if caption_i > video_s + CAPTION_END_SLACK:
        return False
    return video_s - caption_i <= CAPTION_TRAIL_SECONDS


def human_caption_check(collection: Collection, rel: str) -> HumanCaptionCheck | None:
    """Return Kaltura or Rev captions that currently cover this video, if any.

    Published ``caption_by`` wins. When nothing is published yet, a Rev or
    Kaltura source is enough to ask before Whisper overwrite.
    """
    published = published_exists(collection.path, rel)
    by = stored_caption_by(collection.folder, rel)
    source = ""
    path: Path | None = None
    if published and by in HUMAN_CAPTION_SOURCES:
        source = by
        stem = published_stem(collection.path, rel)
        for suffix in (".vtt", ".srt"):
            candidate = stem.with_suffix(suffix)
            if candidate.is_file():
                path = candidate
                break
    if path is None and (not published or by not in ("whisper", "ollama")):
        for name in HUMAN_CAPTION_SOURCES:
            candidate = valid_source_file(collection.path, name, rel)
            if candidate is not None:
                source = name
                path = candidate
                break
    if not source or path is None:
        return None
    video_s = video_seconds(collection.folder, rel)
    caption_s = caption_end_seconds(path)
    return HumanCaptionCheck(
        source=source,
        video_seconds=video_s,
        caption_seconds=caption_s,
        matches=caption_duration_matches(video_s, caption_s),
        published=published and by == source,
    )


def make_captions(collection: Collection, rel: str, *, force: bool = False) -> str:
    """Transcribe with Whisper, publish replacements into captions/, then draft AI text.

    The desktop captions button writes a Whisper source, applies the collection
    replacement rules, and publishes ``captions/``. It does not run Ollama.
    The first AI draft fills a blank title, description, and tags. A
    filename title from init counts as blank. After that, existing title,
    description, and tags stay put; the new draft goes to ``title_ai``,
    ``description_ai``, and ``tags_ai``.
    """
    if not (collection.path / rel).is_file():
        raise CaptionError(f"{rel} is not in the folder")
    _ensure_tool_path()
    caption = collection.path / caption_rel(rel)
    planned = whisper_plan(collection.folder, only=[rel], force=force)
    published = published_exists(collection.path, rel)
    need_whisper = force or (
        not published and any(state.startswith("transcribe") for _rel, state in planned)
    )
    try:
        if need_whisper:
            failures, _wrote = generate_whisper(collection.folder, only=[rel], force=force)
            if failures:
                raise CaptionError(f"captions were not written for {rel}")
        else:
            adopt_whisper_hashes(collection.folder, only=[rel])
        adopt_rows = adopt_plan(collection.folder, only=[rel], force=force, source="whisper")
        need_adopt = force or any(
            state.startswith(("adopt ", "replace ")) for _name, state in adopt_rows
        )
        if need_adopt:
            adopt_captions(
                collection.folder,
                apply=True,
                only=[rel],
                force=force,
                source="whisper",
            )
        _accept_progress_save(collection)
        if is_dirty(collection):
            save_collection(collection)
    except SystemExit as exc:
        raise CaptionError(str(exc)) from exc
    except ValueError as exc:
        raise CaptionError(str(exc)) from exc
    if not caption.is_file():
        raise CaptionError(f"captions were not written for {rel}")
    transcript = transcript_path(collection, rel)
    if transcript.is_file():
        generate_ai_text(collection, rel, force=force)
    return str(caption)


def generate_ai_text(collection: Collection, rel: str, *, force: bool = False) -> str:
    """Draft title, description, and tags from the caption transcript.

    Uses the same llama.cpp path as ``tv describe --apply``.
    The first AI draft fills a blank title, description, and tags. A
    filename title from init counts as blank. After that, existing title,
    description, and tags stay put; the new draft goes to ``title_ai``,
    ``description_ai``, and ``tags_ai``. A finished draft is left alone unless ``force`` is set
    or the caption hash changed.
    """
    if rel not in collection.folder.entries:
        raise DescribeError(f"{rel} is not in media.yaml")
    transcript = transcript_path(collection, rel)
    if not transcript.is_file():
        raise DescribeError(f"Need {transcript.relative_to(collection.path)} before generating AI text")
    _ensure_tool_path()
    _apply_llama_model(collection)
    try:
        failures, wrote = describe(
            collection.folder,
            only=[rel],
            force=force,
            model=None,
            timeout=int(os.environ.get("LLAMA_TIMEOUT", "600")),
        )
    except SystemExit as exc:
        raise DescribeError(str(exc)) from exc
    _accept_progress_save(collection)
    if wrote or is_dirty(collection):
        save_collection(collection)
    if failures:
        raise DescribeError(f"AI text was not written for {rel}")
    entry = entry_map(collection.folder.entries[rel], rel)
    title = text_of(entry.get("title_ai")) or text_of(entry.get("title"))
    return title or rel


def replacement_destinations(rel: str, source: Path) -> tuple[str, str]:
    """Return the two live names a replacement can take.

    The first keeps the archived stem and uses the new file's suffix.
    The second keeps the incoming file's own name, in the same folder.
    """
    source = Path(source)
    former = Path(rel).with_suffix(source.suffix).as_posix()
    parent = Path(rel).parent
    original = source.name if parent.as_posix() in ("", ".") else (parent / source.name).as_posix()
    return former, original


def replace_archived(
    collection: Collection,
    rel: str,
    source: Path,
    *,
    dest_rel: str | None = None,
) -> str:
    """Copy a video into a catalog slot and keep the media.yaml entry.

    The slot may already hold a video, be archived, or be an entry whose
    file is missing. By default the live name keeps the existing stem and
    takes the new file's suffix. Pass dest_rel to keep the incoming file's
    own name instead. The source file is left where it is. A live file
    already in the slot is replaced. Keys and descriptions stay. A title
    or AI title that already ends with a duration clock gets that clock
    from the new file. Size, sha256, duration, added_at, and container_creation are
    refreshed from the new file. Returns the live relative path of the
    new file.
    """
    if _unsafe(rel):
        raise ArchiveError(f"{rel}: path leaves the folder")
    if rel not in collection.folder.entries:
        raise ArchiveError(f"{rel} is not in media.yaml")
    entry_map(collection.folder.entries[rel], rel)
    live = collection.path / rel
    if live.exists() and not live.is_file():
        raise ArchiveError(f"{rel} is already in the folder")
    source = source.expanduser()
    if not source.is_file():
        raise ArchiveError(f"replacement is not a file: {source}")
    suffix = source.suffix
    if suffix.lower() not in VIDEO_EXT:
        raise ArchiveError(f"{source.name} is not a video file")
    former, original = replacement_destinations(rel, source)
    if dest_rel is None:
        dest_rel = former
    elif dest_rel not in (former, original):
        raise ArchiveError(f"{dest_rel} is not a replacement name for {rel}")
    if _unsafe(dest_rel):
        raise ArchiveError(f"{dest_rel}: path leaves the folder")
    dest = collection.path / dest_rel
    replacing_live = live.is_file()
    if dest.exists() and not (replacing_live and dest.resolve() == live.resolve()):
        raise ArchiveError(f"{dest_rel} is already in the folder")
    if dest_rel != rel and dest_rel in collection.folder.entries:
        raise ArchiveError(f"{dest_rel} is already named in media.yaml")
    if source.resolve() == dest.resolve() or (replacing_live and source.resolve() == live.resolve()):
        raise ArchiveError("choose a different video file to copy in")
    caption_moves = (
        _replacement_caption_moves(collection, rel, dest_rel)
        + _replacement_source_moves(collection, rel, dest_rel)
        if replacing_live
        else []
    )
    _ensure_unchanged(collection)
    dest.parent.mkdir(parents=True, exist_ok=True)
    stash: Path | None = None
    moved_captions: list[tuple[Path, Path]] = []
    try:
        if replacing_live:
            stash = live.with_name(live.name + ".replacing")
            if stash.exists():
                raise ArchiveError(f"{stash.name} is already in the folder")
            live.replace(stash)
        shutil.copy2(source, dest)
        for src, caption_dest in caption_moves:
            caption_dest.parent.mkdir(parents=True, exist_ok=True)
            src.replace(caption_dest)
            moved_captions.append((src, caption_dest))
        moved = collection.folder.entries.pop(rel)
        attached = entry_map(moved, dest_rel)
        _clear_archived(attached)
        collection.folder.entries[dest_rel] = attached
        _adopt_replaced_file(collection.folder, dest_rel)
        save_collection(collection)
    except Exception:
        if dest.exists() and (stash is None or dest.resolve() != stash.resolve()):
            dest.unlink()
        for src, caption_dest in reversed(moved_captions):
            if caption_dest.exists() and not src.exists():
                caption_dest.replace(src)
        if stash is not None and stash.exists() and not live.exists():
            stash.replace(live)
        loaded = open_collection(collection.path)
        collection.folder.preamble = loaded.folder.preamble
        collection.folder.doc = loaded.folder.doc
        collection.folder.exists = loaded.folder.exists
        collection.saved_text = loaded.saved_text
        collection.disk_digest = loaded.disk_digest
        collection.disk_mtime_ns = loaded.disk_mtime_ns
        raise
    if stash is not None and stash.exists():
        stash.unlink()
    return dest_rel


def _replacement_caption_moves(collection: Collection, rel: str, dest_rel: str) -> list[tuple[Path, Path]]:
    if caption_rel(rel) == caption_rel(dest_rel):
        return []
    moves: list[tuple[Path, Path]] = []
    for suffix in CAPTION_SUFFIXES:
        src = caption_path(collection, rel).with_suffix(suffix)
        dest = caption_path(collection, dest_rel).with_suffix(suffix)
        if not src.is_file():
            continue
        if dest.exists():
            raise ArchiveError(f"{dest.relative_to(collection.path)} is already in the folder")
        moves.append((src, dest))
    return moves


def _replacement_source_moves(collection: Collection, rel: str, dest_rel: str) -> list[tuple[Path, Path]]:
    if rel == dest_rel:
        return []
    moves: list[tuple[Path, Path]] = []
    old_files = source_sidecars(collection.path, rel)
    new_files = {path.name: path for path in source_sidecars(collection.path, dest_rel)}
    for src in old_files:
        dest = _source_sidecar_dest(collection.path, dest_rel, src)
        if dest.exists() or dest.name in new_files:
            raise ArchiveError(f"{dest.relative_to(collection.path)} is already in the folder")
        moves.append((src, dest))
    return moves


def _source_sidecar_dest(root: Path, dest_rel: str, src: Path) -> Path:
    relative = src.relative_to(root)
    parts = relative.parts
    if parts[0] == SOURCE_ROOT and len(parts) >= 3:
        return source_stem(root, parts[1], dest_rel).with_suffix(src.suffix)
    return src.with_name(Path(dest_rel).name).with_suffix(src.suffix)


def _item(folder: Folder, rel: str, findings: list) -> MediaItem:
    in_manifest = rel in folder.entries
    video_exists = (folder.path / rel).is_file()
    raw = folder.entries.get(rel) if in_manifest else None
    entry = raw if isinstance(raw, dict) else {}
    logical_key = text_of(entry.get("logical_key"))
    title = text_of(entry.get("title"))
    duration = text_of(entry.get("duration_text"))
    if not logical_key and video_exists:
        try:
            logical_key = logical_key_from_path(rel)
        except ValueError:
            logical_key = ""
    if not title:
        title = Path(rel).stem
    caption = folder.path / caption_rel(rel)
    caption_status = _caption_status(folder, rel, entry, caption, video_exists)
    archived = in_manifest and isinstance(raw, dict) and entry_archived(entry) and not video_exists
    if video_exists:
        video_status = "present"
    elif archived:
        video_status = "archived"
    elif in_manifest:
        video_status = "missing"
    else:
        video_status = "missing"
    manifest_status = "yes" if in_manifest else "no"
    details = [f"{item.kind}: {item.detail}" for item in findings]
    problem_kinds = {item.kind for item in problems(findings)}
    warning = any(item.kind in ("captions", "describe", "sources") for item in findings)
    broken_ai = in_manifest and isinstance(raw, dict) and drafts_broken(entry)
    stale_ai = in_manifest and isinstance(raw, dict) and caption_hash_stale(folder, rel, entry)
    if broken_ai:
        warning = True
        details.append("AI draft is broken")
    if stale_ai:
        warning = True
        details.append("AI draft is older than the caption")
    problem = bool(problem_kinds) or (in_manifest and not isinstance(raw, dict))
    if archived:
        caption_status = "archived"
        warning = False
        problem = bool(problem_kinds)
        status = "archived"
        archived_file = text_of(entry.get("archived_file"))
        archived_at = text_of(entry.get("archived_at"))
        if archived_file or archived_at:
            details.append(
                "archived: "
                + ", ".join(part for part in (archived_at, archived_file) if part)
            )
    else:
        status = _status_label(
            in_manifest, video_exists, caption_status, problem_kinds, warning, broken_ai, stale_ai
        )
    return MediaItem(
        rel=rel,
        in_manifest=in_manifest,
        video_exists=video_exists,
        logical_key=logical_key,
        title=title,
        duration_text=duration,
        caption_status=caption_status,
        video_status=video_status,
        manifest_status=manifest_status,
        status=status,
        findings=details,
        problem=problem,
        warning=warning and not problem,
    )


def _caption_status(
    folder: Folder,
    rel: str,
    entry: dict[str, Any],
    caption: Path,
    video_exists: bool,
) -> str:
    if not caption.is_file():
        return "missing"
    if not video_exists:
        return "present"
    stored = as_int(entry.get("caption_media_size"))
    if stored is not None and stored != (folder.path / rel).stat().st_size:
        return "stale"
    return "present"


def _status_label(
    in_manifest: bool,
    video_exists: bool,
    caption_status: str,
    problem_kinds: set[str],
    warning: bool,
    broken_ai: bool = False,
    stale_ai: bool = False,
) -> str:
    labels: list[str] = []
    if not in_manifest:
        labels.append("not in media.yaml")
    if in_manifest and not video_exists:
        labels.append("file missing")
    if "size" in problem_kinds:
        labels.append("size mismatch")
    if "key" in problem_kinds:
        labels.append("bad key")
    if "unsafe" in problem_kinds:
        labels.append("unsafe path")
    if "collection" in problem_kinds:
        labels.append("collection set")
    if "bad" in problem_kinds:
        labels.append("bad entry")
    if caption_status == "missing":
        labels.append("no captions")
    elif caption_status == "stale":
        labels.append("stale captions")
    if broken_ai:
        labels.append("broken AI draft")
    if stale_ai:
        labels.append("stale AI draft")
    if not labels:
        return "ok"
    return ", ".join(labels)


def _add_one(folder: Folder, rel: str) -> str:
    path = folder.path / rel
    entry = new_entry(path, rel)
    folder.entries[rel] = entry
    return f"add   {rel}  {entry['logical_key']}  {entry['title']}"


def _adopt_replaced_file(folder: Folder, rel: str) -> None:
    """Scan the new file and stamp added_at. Keys and descriptions stay.

    A title or AI title that already ends with a duration clock gets that
    clock from the new file.
    """
    apply_meta(folder, only=[rel], everything=True)
    entry = entry_map(folder.entries[rel], rel)
    entry["added_at"] = today()
    folder.entries[rel] = entry


def _sort_entries(folder: Folder) -> None:
    entries = folder.entries
    if not isinstance(entries, dict):
        return
    folder.doc["entries"] = {path: entries[path] for path in sorted_entry_paths(entries)}


def _dump(folder: Folder) -> str:
    return dumps(folder.preamble, folder.doc)


def _disk_stamp(path: Path) -> tuple[str | None, int | None]:
    if not path.is_file():
        return None, None
    data = path.read_bytes()
    return hashlib.sha256(data).hexdigest(), path.stat().st_mtime_ns


def _ensure_unchanged(collection: Collection) -> None:
    digest, mtime = _disk_stamp(collection.yaml_path)
    if digest != collection.disk_digest or mtime != collection.disk_mtime_ns:
        raise ManifestConflict(f"{collection.yaml_path} changed on disk after it was opened")


def _accept_progress_save(collection: Collection) -> None:
    """Treat a caption-tool write of media.yaml as the collection's saved copy."""
    digest, mtime = _disk_stamp(collection.yaml_path)
    if digest == collection.disk_digest and mtime == collection.disk_mtime_ns:
        return
    if not collection.yaml_path.is_file():
        return
    try:
        preamble, doc = load_file(collection.yaml_path)
    except (OSError, YamlError):
        return
    if dumps(preamble, doc) != _dump(collection.folder):
        return
    collection.saved_text = _dump(collection.folder)
    collection.disk_digest = digest
    collection.disk_mtime_ns = mtime
    collection.folder.exists = True


def _display(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _mark_archived(collection: Collection, rel: str, day: str, dest_video: Path, root: Path) -> None:
    if rel not in collection.folder.entries:
        collection.folder.entries[rel] = {"logical_key": logical_key_from_path(rel)}
    entry = entry_map(collection.folder.entries[rel], rel)
    try:
        archived_file = dest_video.resolve().relative_to(root).as_posix()
    except ValueError:
        archived_file = dest_video.name
    entry["archived"] = True
    entry["archived_at"] = day
    entry["archived_file"] = archived_file
    collection.folder.entries[rel] = entry


def _apply_llama_model(collection: Collection) -> None:
    if os.environ.get("LLAMA_CPP_MODEL"):
        return
    for line in media_env_text(collection).splitlines():
        text = line.strip()
        if text.startswith("export "):
            text = text[7:].strip()
        if not text.startswith("LLAMA_CPP_MODEL="):
            continue
        value = text.split("=", 1)[1].strip().strip('"').strip("'")
        value = os.path.expandvars(value)
        if value:
            os.environ["LLAMA_CPP_MODEL"] = value
        return


def _ensure_tool_path() -> None:
    extras = ["/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / "bin")]
    parts = [part for part in os.environ.get("PATH", "").split(":") if part]
    for extra in extras:
        if extra not in parts and Path(extra).is_dir():
            parts.insert(0, extra)
    os.environ["PATH"] = ":".join(parts)


def _slot_stem(rel: str) -> str:
    path = Path(rel)
    parent = path.parent.as_posix()
    if parent in ("", "."):
        return path.stem
    return f"{parent}/{path.stem}"


def _clear_archived(entry: dict[str, Any]) -> None:
    entry.pop("archived", None)
    entry.pop("archived_at", None)
    entry.pop("archived_file", None)


def _archived_video_path(collection: Collection, rel: str, entry: dict[str, Any], root: Path) -> Path:
    stored = text_of(entry.get("archived_file"))
    if stored:
        if _unsafe(stored):
            raise ArchiveError(f"{rel}: archived_file leaves the archive folder")
        return root / stored
    day = text_of(entry.get("archived_at"))
    if not ARCHIVE_DATE.fullmatch(day):
        raise ArchiveError(f"{rel}: archived_at is missing")
    return archive_destination(collection, rel, day)


def _archived_source_dest(archive: Path, collection: Path, caption: Path, day: str) -> Path:
    relative = caption.relative_to(collection)
    return archive / relative.parent / archived_filename(caption.name, day)


def _archived_source_pairs(
    collection: Collection,
    rel: str,
    day: str,
    source_video: Path,
    root: Path,
) -> list[tuple[Path, Path]]:
    pairs: list[tuple[Path, Path]] = []
    stems: list[tuple[Path, Path]] = []
    for source in SOURCE_NAMES:
        stems.append(
            (
                source_stem(collection.path, source, rel),
                root / SOURCE_ROOT / source / Path(video_stem(rel)).parent,
            )
        )
    for live_stem, archive_folder in stems:
        for suffix in CAPTION_SUFFIXES:
            live = live_stem.with_suffix(suffix)
            archived = _archived_named_caption(archive_folder, live.name, suffix, day, source_video)
            if archived is None:
                continue
            pairs.append((live, archived))
    return pairs


def _archived_named_caption(
    folder: Path,
    live_name: str,
    suffix: str,
    day: str,
    source_video: Path,
) -> Path | None:
    dated = archived_filename(live_name, day) if ARCHIVE_DATE.fullmatch(day) else ""
    candidates = []
    if dated:
        candidates.append(folder / Path(dated).with_suffix(suffix).name)
    candidates.append(folder / Path(live_name).with_suffix(suffix).name)
    stem = source_video.stem
    candidates.append(folder / f"{stem}{suffix}")
    seen: set[Path] = set()
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        if path.is_file():
            return path
    return None


def _archived_caption_path(
    root: Path,
    rel: str,
    suffix: str,
    day: str,
    source_video: Path,
) -> Path | None:
    live_name = Path(caption_rel(rel)).name
    dated = archived_filename(live_name, day) if ARCHIVE_DATE.fullmatch(day) else ""
    folder = root / Path(caption_rel(rel)).parent
    candidates = []
    if dated:
        candidates.append(folder / Path(dated).with_suffix(suffix).name)
    candidates.append(folder / Path(live_name).with_suffix(suffix).name)
    # Same date stamp as the archived video, even if archived_at is blank.
    stem = source_video.stem
    candidates.append(folder / f"{stem}{suffix}")
    seen: set[Path] = set()
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        if path.is_file():
            return path
    return None


def _unquote_env(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    if " #" in value:
        value = value.split(" #", 1)[0].rstrip()
    return value


def _quote_env(value: str) -> str:
    if value == "":
        return '""'
    if re.fullmatch(r"[A-Za-z0-9_./:@%+-]+", value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _unsafe(relative: str) -> bool:
    relative = relative.replace("\\", "/").strip()
    if relative == "" or relative.startswith("/") or "\0" in relative:
        return True
    if relative.startswith("./"):
        relative = relative[2:]
    return any(part in ("", ".", "..") for part in relative.split("/"))
