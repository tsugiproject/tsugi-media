"""Caption source paths, generation, adoption, and status.

Generation writes caption-sources/. Adoption publishes captions/.
Tsugi Video reads only the published files.
"""

from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

from tvutil.captions import (
    apply_rules,
    build_prompt,
    caption_elapsed_line,
    caption_settings_line,
    find_replacement_sidecars,
    find_sidecar,
    load_rules,
    note_caption,
    print_replacement_count,
    replacement_files_line,
    require_ffmpeg,
    srt_cues_changed,
    stored_caption_size,
    supports_prompt,
    transcribe_to,
    video_seconds,
    whisper_bin,
    whisper_model,
)
from tvutil.catalog import (
    Folder,
    caption_rel,
    entry_map,
    file_sha256,
    format_elapsed,
    save_progress,
    text_of,
    title_clock,
    videos_in,
)
from tvutil.cleanup import cleanup_written, ollama_settings, parse_srt, parse_vtt
from tvutil.ready import ollama_unavailable, ollama_unconfigured, reason_text
from tvutil.segment import segment_written

SOURCE_ROOT = "caption-sources"
SOURCE_NAMES = ("whisper", "ollama", "kaltura", "rev")
DEFAULT_PRECEDENCE = ("rev", "kaltura", "ollama", "whisper")
CAPTION_SUFFIXES = (".srt", ".vtt", ".txt")
VIDEO_SUFFIX = re.compile(r"\.[^/]+$")
SOURCE_SHA = {
    "whisper": "whisper_caption_sha256",
    "ollama": "ollama_caption_sha256",
    "kaltura": "kaltura_caption_sha256",
    "rev": "rev_caption_sha256",
}
OLLAMA_WHISPER_SHA = "ollama_whisper_sha256"
OLLAMA_STATUS = "ollama_status"
OLLAMA_FAILED_REASON = "ollama_failed_reason"
OLLAMA_FAILED_WHISPER_SHA = "ollama_failed_whisper_sha256"
CAPTION_SOURCE_SHA = "caption_source_sha256"


def video_stem(rel: str) -> str:
    return VIDEO_SUFFIX.sub("", rel)


def published_stem(root: Path, rel: str) -> Path:
    return root / "captions" / video_stem(rel)


def source_stem(root: Path, source: str, rel: str) -> Path:
    return root / SOURCE_ROOT / source / video_stem(rel)


def source_rel(source: str, rel: str, suffix: str = ".vtt") -> str:
    return f"{SOURCE_ROOT}/{source}/{video_stem(rel)}{suffix}"


def source_stems(root: Path, source: str, rel: str) -> list[Path]:
    """Candidate stems for one source."""
    return [source_stem(root, source, rel)]


def existing_caption_file(stem: Path) -> Path | None:
    for suffix in (".srt", ".vtt"):
        path = stem.with_suffix(suffix)
        if path.is_file():
            return path
    return None


def caption_file_ok(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        text = path.read_text(encoding="utf-8-sig")
        if path.suffix.lower() == ".vtt":
            parse_vtt(text)
        elif path.suffix.lower() == ".srt":
            parse_srt(text)
        else:
            return False
    except (OSError, ValueError):
        return False
    return True


def find_source_file(root: Path, source: str, rel: str) -> Path | None:
    """First valid caption file for this source, or None."""
    invalid: Path | None = None
    for stem in source_stems(root, source, rel):
        path = existing_caption_file(stem)
        if path is None:
            continue
        if caption_file_ok(path):
            return path
        invalid = path
    if invalid is not None:
        return invalid
    return None


def valid_source_file(root: Path, source: str, rel: str) -> Path | None:
    path = find_source_file(root, source, rel)
    if path is None or not caption_file_ok(path):
        return None
    return path


def source_sidecars(root: Path, rel: str) -> list[Path]:
    """Every source caption file for this video."""
    found: list[Path] = []
    stems = [source_stem(root, source, rel) for source in SOURCE_NAMES]
    for stem in stems:
        for suffix in CAPTION_SUFFIXES:
            path = stem.with_suffix(suffix)
            if path.is_file():
                found.append(path)
    return found


def published_exists(root: Path, rel: str) -> bool:
    stem = published_stem(root, rel)
    return any(stem.with_suffix(suffix).is_file() for suffix in (".vtt", ".srt"))


def parse_precedence(raw: str | None) -> tuple[str, ...]:
    if raw is None or str(raw).strip() == "":
        return DEFAULT_PRECEDENCE
    names: list[str] = []
    for part in str(raw).split(","):
        name = part.strip().lower()
        if not name:
            continue
        if name not in SOURCE_NAMES:
            raise ValueError(f"unknown caption source {name}")
        if name not in names:
            names.append(name)
    return tuple(names) if names else DEFAULT_PRECEDENCE


def collection_precedence(folder: Folder) -> tuple[str, ...]:
    return parse_precedence(text_of(folder.doc.get("caption_precedence")) or None)


def selected_videos(folder: Folder, only: list[str] | None) -> list[str]:
    wanted = set(only or [])
    names = list(folder.entries) if folder.entries else videos_in(folder.path)
    if not names:
        names = videos_in(folder.path)
    rows: list[str] = []
    on_disk = set(videos_in(folder.path))
    for rel in names:
        if wanted and rel not in wanted:
            continue
        rows.append(rel)
    if wanted:
        missing = sorted(wanted - on_disk - set(rows))
        if missing:
            raise ValueError(f"{missing[0]} is not a video in this collection")
    return rows


def media_size_stale(folder: Folder, rel: str) -> tuple[bool, int | None, int]:
    path = folder.path / rel
    disk_size = path.stat().st_size
    stored = stored_caption_size(folder, rel)
    stale = stored is not None and stored != disk_size
    return stale, stored, disk_size


def source_digest(root: Path, source: str, rel: str) -> str:
    path = valid_source_file(root, source, rel)
    if path is None:
        return ""
    return file_sha256(path)


def stored_sha(folder: Folder, rel: str, field: str) -> str:
    raw = folder.entries.get(rel) if isinstance(folder.entries, dict) else None
    if not isinstance(raw, dict):
        return ""
    return text_of(raw.get(field)).lower()


def stored_field(folder: Folder, rel: str, field: str) -> str:
    raw = folder.entries.get(rel) if isinstance(folder.entries, dict) else None
    if not isinstance(raw, dict):
        return ""
    return text_of(raw.get(field))


def stored_caption_by(folder: Folder, rel: str) -> str:
    raw = folder.entries.get(rel) if isinstance(folder.entries, dict) else None
    if not isinstance(raw, dict):
        return ""
    return text_of(raw.get("caption_by")).lower()


def planned_source(state: str) -> str | None:
    """Source name from an adopt plan line, or None."""
    marker = " from "
    if marker not in state:
        return None
    name = state.rsplit(marker, 1)[-1].strip()
    return name if name in SOURCE_NAMES else None


def note_sha(folder: Folder, rel: str, field: str, digest: str) -> bool:
    if not digest or rel not in folder.entries:
        return False
    entry = entry_map(folder.entries[rel], rel)
    if text_of(entry.get(field)).lower() == digest:
        return False
    entry[field] = digest
    folder.entries[rel] = entry
    return True


def note_field(folder: Folder, rel: str, field: str, value: str) -> bool:
    """Set or clear one media.yaml field. An empty value removes the field."""
    if rel not in folder.entries:
        return False
    entry = entry_map(folder.entries[rel], rel)
    current = text_of(entry.get(field))
    if value:
        if current == value:
            return False
        entry[field] = value
    else:
        if field not in entry:
            return False
        entry.pop(field, None)
    folder.entries[rel] = entry
    return True


def ollama_failed(folder: Folder, rel: str) -> bool:
    return stored_field(folder, rel, OLLAMA_STATUS).lower() == "failed"


def note_ollama_failed(folder: Folder, rel: str, reason: str, whisper_hash: str) -> bool:
    """Record a failed Ollama cleanup so a later run can skip it."""
    changed = note_field(folder, rel, OLLAMA_STATUS, "failed")
    changed = note_field(folder, rel, OLLAMA_FAILED_REASON, reason) or changed
    if whisper_hash:
        changed = note_sha(folder, rel, OLLAMA_FAILED_WHISPER_SHA, whisper_hash) or changed
    return changed


def clear_ollama_failed(folder: Folder, rel: str) -> bool:
    changed = note_field(folder, rel, OLLAMA_STATUS, "")
    changed = note_field(folder, rel, OLLAMA_FAILED_REASON, "") or changed
    changed = note_field(folder, rel, OLLAMA_FAILED_WHISPER_SHA, "") or changed
    return changed


def note_source_sha(folder: Folder, rel: str, source: str) -> bool:
    return note_sha(folder, rel, SOURCE_SHA[source], source_digest(folder.path, source, rel))


def source_hash_stale(folder: Folder, rel: str, source: str) -> bool:
    """True when a stored source hash no longer matches the file on disk."""
    stored = stored_sha(folder, rel, SOURCE_SHA[source])
    current = source_digest(folder.path, source, rel)
    return bool(stored and current and stored != current)


def adopt_whisper_hashes(folder: Folder, *, only: list[str]) -> bool:
    """Fill blank whisper hashes. Does not transcribe."""
    wrote = False
    for rel, state in whisper_plan(folder, only=only, force=False):
        if not state.startswith("adopt hash"):
            continue
        if note_source_sha(folder, rel, "whisper"):
            wrote = True
            save_progress(folder)
            print(f"adopt  {rel}  {SOURCE_SHA['whisper']}")
    return wrote


def record_blank_source_hashes(folder: Folder, rel: str) -> bool:
    """Fill blank source hashes from files already on disk. Does not replace a stored hash."""
    changed = False
    for source in SOURCE_NAMES:
        if valid_source_file(folder.path, source, rel) is None:
            continue
        if stored_sha(folder, rel, SOURCE_SHA[source]):
            continue
        if note_source_sha(folder, rel, source):
            changed = True
    if (
        valid_source_file(folder.path, "ollama", rel) is not None
        and valid_source_file(folder.path, "whisper", rel) is not None
        and not stored_sha(folder, rel, OLLAMA_WHISPER_SHA)
    ):
        if note_sha(folder, rel, OLLAMA_WHISPER_SHA, source_digest(folder.path, "whisper", rel)):
            changed = True
    return changed


def whisper_plan(folder: Folder, *, only: list[str], force: bool) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for rel in selected_videos(folder, only):
        path = folder.path / rel
        if not path.is_file():
            rows.append((rel, "missing"))
            continue
        dest = source_rel("whisper", rel)
        source = valid_source_file(folder.path, "whisper", rel)
        stale, stored, disk_size = media_size_stale(folder, rel)
        if source is not None and not force and not stale:
            if not stored_sha(folder, rel, SOURCE_SHA["whisper"]):
                rows.append((rel, "adopt hash " + dest))
            else:
                rows.append((rel, "have " + dest))
            continue
        state = "transcribe -> " + dest
        if stale:
            state += f"  size {stored} -> {disk_size}"
        rows.append((rel, state))
    return rows


def generate_whisper(folder: Folder, *, only: list[str], force: bool) -> tuple[int, bool]:
    """Run Whisper into caption-sources/whisper/. Does not publish captions/.

    Returns ``(failures, wrote_yaml)``. A source that already exists keeps its
    file. A blank ``whisper_caption_sha256`` is filled from that file.
    """
    rows = whisper_plan(folder, only=only, force=force)
    need_whisper = any(state.startswith("transcribe") for _rel, state in rows)
    whisper = ""
    model = Path()
    prompt = ""
    kept = 0
    skipped = 0
    use_prompt = False
    if need_whisper:
        whisper = whisper_bin()
        require_ffmpeg()
        model = whisper_model()
        prompt, kept, skipped = build_prompt(folder)
    if need_whisper:
        vocab = find_sidecar(folder, "whisper_vocabulary", "whisper-vocabulary")
        print(f"whisper: {whisper}")
        print(f"model:   {model}")
        print(caption_settings_line())
        if prompt:
            print(f"prompt:  {kept} vocabulary terms" + (f", {skipped} skipped for length" if skipped else ""))
        else:
            print("prompt:  (none)")
        if vocab:
            print("vocabulary: " + ", ".join(str(path.relative_to(folder.path)) for path in vocab))
        else:
            print("vocabulary: not found")
        print("replacements: deferred until adopt")
        use_prompt = supports_prompt(whisper)
    failures = 0
    wrote = False
    for rel, state in rows:
        if state == "missing":
            print(f"miss  {rel}")
            failures += 1
            continue
        if state.startswith("have "):
            print(f"skip  {rel}  {state}")
            continue
        if state.startswith("adopt hash"):
            if note_source_sha(folder, rel, "whisper"):
                wrote = True
                save_progress(folder)
                print(f"adopt  {rel}  {SOURCE_SHA['whisper']}")
            else:
                print(f"skip  {rel}  {state}")
            continue
        length = video_seconds(folder, rel)
        print(f"run   {rel}" + (f"  {title_clock(length)}" if length is not None else ""))
        dest_stem = source_stem(folder.path, "whisper", rel)
        try:
            whisper_s, _ollama_s = transcribe_to(
                folder.path / rel,
                dest_stem,
                whisper,
                model,
                prompt if use_prompt else "",
                [],
                replace=False,
                run_cleanup=False,
            )
        except SystemExit as exc:
            print(f"fail  {rel}  {reason_text(exc)}")
            failures += 1
            continue
        if note_source_sha(folder, rel, "whisper"):
            wrote = True
        save_progress(folder)
        print(f"      {source_rel('whisper', rel)}")
        print("      time  " + caption_elapsed_line(whisper_s, 0.0, length, include_ollama=False))
    return failures, wrote


def ollama_plan(folder: Folder, *, only: list[str], force: bool) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for rel in selected_videos(folder, only):
        path = folder.path / rel
        if not path.is_file():
            rows.append((rel, "missing"))
            continue
        whisper = valid_source_file(folder.path, "whisper", rel)
        if whisper is None:
            rows.append((rel, "missing caption-sources/whisper"))
            continue
        dest = source_rel("ollama", rel)
        existing = valid_source_file(folder.path, "ollama", rel)
        whisper_hash = file_sha256(whisper)
        from_hash = stored_sha(folder, rel, OLLAMA_WHISPER_SHA)
        if existing is not None and not force:
            if not from_hash or not stored_sha(folder, rel, SOURCE_SHA["ollama"]):
                rows.append((rel, "adopt hash " + dest))
                continue
            if from_hash == whisper_hash:
                rows.append((rel, "have " + dest))
                continue
            rows.append((rel, "clean -> " + dest + "  whisper hash changed"))
            continue
        if existing is None and ollama_failed(folder, rel) and not force:
            failed_from = stored_sha(folder, rel, OLLAMA_FAILED_WHISPER_SHA)
            if failed_from and failed_from != whisper_hash:
                rows.append((rel, "clean -> " + dest + "  whisper hash changed"))
                continue
            reason = stored_field(folder, rel, OLLAMA_FAILED_REASON)
            state = "failed " + dest
            if reason:
                state += "  " + reason
            rows.append((rel, state))
            continue
        rows.append((rel, "clean -> " + dest))
    return rows


def generate_ollama(folder: Folder, *, only: list[str], force: bool) -> tuple[int, bool]:
    """Clean Whisper sources into caption-sources/ollama/. Does not publish captions/.

    Returns ``(failures, wrote_yaml)``. An Ollama source is kept when the
    Whisper hash it was made from still matches, unless ``force`` is set.
    A failed cleanup is recorded and skipped until ``force``, unless the
    Whisper hash changed.
    """
    rows = ollama_plan(folder, only=only, force=force)
    need_model = any(state.startswith("clean ") for _rel, state in rows)
    blocked = ollama_unconfigured()
    if blocked:
        raise SystemExit(blocked)
    if need_model:
        blocked = ollama_unavailable(folder.path)
        if blocked:
            raise SystemExit(blocked)
        settings = ollama_settings()
        if settings is None:
            raise SystemExit("OLLAMA_MODEL is unset. Set it in media.env before tv captions ollama.")
        url, model = settings
        print(f"ollama: {model}")
        print(f"url:    {url}")
        print("replacements: deferred until adopt")
    failures = 0
    yaml_wrote = False
    for rel, state in rows:
        if state == "missing":
            print(f"miss  {rel}")
            failures += 1
            continue
        if state.startswith("missing caption-sources/whisper"):
            print(f"skip  {rel}  {state}")
            failures += 1
            continue
        if state.startswith("have "):
            print(f"skip  {rel}  {state}")
            continue
        if state.startswith("failed "):
            print(f"skip  {rel}  {state}")
            continue
        if state.startswith("adopt hash"):
            changed = note_source_sha(folder, rel, "whisper")
            changed = note_sha(folder, rel, OLLAMA_WHISPER_SHA, source_digest(folder.path, "whisper", rel)) or changed
            changed = note_source_sha(folder, rel, "ollama") or changed
            changed = clear_ollama_failed(folder, rel) or changed
            if changed:
                yaml_wrote = True
                save_progress(folder)
                print(f"adopt  {rel}  {SOURCE_SHA['ollama']}")
            else:
                print(f"skip  {rel}  {state}")
            continue
        length = video_seconds(folder, rel)
        print(f"run   {rel}" + (f"  {title_clock(length)}" if length is not None else ""))
        started = time.monotonic()
        try:
            enhance_one(folder.path, rel)
        except (OSError, ValueError) as exc:
            print(f"fail  {rel}  {exc}")
            print("      time  " + ollama_elapsed_line(time.monotonic() - started, length))
            failures += 1
            if valid_source_file(folder.path, "ollama", rel) is None:
                if note_ollama_failed(
                    folder,
                    rel,
                    str(exc),
                    source_digest(folder.path, "whisper", rel),
                ):
                    yaml_wrote = True
                    save_progress(folder)
            continue
        if note_source_sha(folder, rel, "whisper"):
            yaml_wrote = True
        if note_sha(folder, rel, OLLAMA_WHISPER_SHA, source_digest(folder.path, "whisper", rel)):
            yaml_wrote = True
        if note_source_sha(folder, rel, "ollama"):
            yaml_wrote = True
        if clear_ollama_failed(folder, rel):
            yaml_wrote = True
        save_progress(folder)
        print(f"      {source_rel('ollama', rel)}")
        print("      time  " + ollama_elapsed_line(time.monotonic() - started, length))
    return failures, yaml_wrote


def ollama_elapsed_line(ollama_s: float, video_s: int | None = None) -> str:
    """Video length and Ollama cleanup time for one lecture."""
    parts: list[str] = []
    if video_s is not None:
        parts.append(f"video {title_clock(video_s)}")
    parts.append(f"ollama {format_elapsed(ollama_s)}")
    return "  ".join(parts)


def enhance_one(root: Path, rel: str) -> None:
    """Copy the Whisper source, run Ollama, and keep a successful result.

    A successful cleanup is kept even when the caption text is unchanged.
    A failure restores any previous Ollama source. Raises ValueError with
    the failure reason. Replacements and segmentation wait until adopt.
    """
    src_stem = source_stem(root, "whisper", rel)
    dest_stem = source_stem(root, "ollama", rel)
    dest_stem.parent.mkdir(parents=True, exist_ok=True)
    previous = _stem_snapshot(dest_stem)
    try:
        copied = False
        for suffix in CAPTION_SUFFIXES:
            src = src_stem.with_suffix(suffix)
            if not src.is_file():
                continue
            shutil.copy2(src, dest_stem.with_suffix(suffix))
            copied = True
        if not copied or not dest_stem.with_suffix(".srt").is_file():
            raise ValueError("whisper source has no SRT")
        _seconds, reason = cleanup_written(dest_stem)
        if reason:
            raise ValueError(reason)
        if not caption_file_ok(dest_stem.with_suffix(".srt")):
            raise ValueError("ollama source is not valid SRT")
    except Exception:
        if previous:
            _restore_stem(dest_stem, previous)
        else:
            _remove_stem(dest_stem)
        raise


def adopt_plan(
    folder: Folder,
    *,
    only: list[str],
    force: bool,
    source: str | None,
) -> list[tuple[str, str]]:
    precedence = (source,) if source else collection_precedence(folder)
    rows: list[tuple[str, str]] = []
    for rel in selected_videos(folder, only):
        path = folder.path / rel
        if not path.is_file():
            rows.append((rel, "missing"))
            continue
        published = published_exists(folder.path, rel)
        if published and not force:
            kept = _keep_published(folder, rel, source)
            if kept is not None:
                rows.append((rel, kept))
                continue
            by = stored_caption_by(folder, rel)
            rows.append((rel, f"replace {caption_rel(rel)} from {by}"))
            continue
        chosen, chosen_path, problem = choose_source(folder.path, rel, precedence)
        if chosen is None:
            rows.append((rel, problem or "no valid caption source"))
            continue
        action = "adopt" if not published else "replace"
        rows.append((rel, f"{action} {caption_rel(rel)} from {chosen}"))
    return rows


def _keep_published(folder: Folder, rel: str, source: str | None) -> str | None:
    """Plan line when a published caption should stay, or None to republish.

    The same source is kept when ``caption_source_sha256`` still matches that
    source file. A changed hash republishes from that same source. A different
    source still needs ``--force``.
    """
    by = stored_caption_by(folder, rel)
    current = source_digest(folder.path, by, rel) if by in SOURCE_NAMES else ""
    stored = stored_sha(folder, rel, CAPTION_SOURCE_SHA)
    dest = caption_rel(rel)
    if by in SOURCE_NAMES and current:
        if source is not None and source != by:
            return "keep " + dest
        if stored and stored == current:
            return "keep " + dest
        if stored and stored != current:
            return None
        return f"adopt hash {dest} from {by}"
    return "keep " + dest


def choose_source(
    root: Path,
    rel: str,
    precedence: tuple[str, ...],
) -> tuple[str | None, Path | None, str | None]:
    missing: list[str] = []
    invalid: list[str] = []
    for name in precedence:
        path = find_source_file(root, name, rel)
        if path is None:
            missing.append(name)
            continue
        if not caption_file_ok(path):
            invalid.append(name)
            continue
        return name, path, None
    if invalid:
        return None, None, "invalid " + ", ".join(invalid)
    if len(precedence) == 1:
        return None, None, f"missing {precedence[0]} source"
    return None, None, "no valid caption source"


def adopt_captions(
    folder: Folder,
    *,
    apply: bool,
    only: list[str],
    force: bool,
    source: str | None,
) -> tuple[int, bool]:
    """Publish captions/ from the chosen source. Never runs Whisper or Ollama."""
    if source is not None and source not in SOURCE_NAMES:
        raise ValueError(f"unknown caption source {source}")
    rules_paths = find_replacement_sidecars(folder)
    rules = load_rules(rules_paths)
    print(folder.path)
    print("precedence: " + ", ".join((source,) if source else collection_precedence(folder)))
    print(replacement_files_line(rules_paths, rules, folder.path))
    failures = 0
    wrote = False
    adopted = 0
    kept = 0
    missing = 0
    for rel, state in adopt_plan(folder, only=only, force=force, source=source):
        if state == "missing":
            print(f"miss     {rel}")
            failures += 1
            continue
        if state.startswith("keep "):
            print(f"keep     {rel}  {state}")
            kept += 1
            if apply and record_blank_source_hashes(folder, rel):
                wrote = True
                save_progress(folder)
            continue
        if state.startswith("adopt hash"):
            print(f"adopt    {rel}  {state}")
            kept += 1
            if apply:
                by = planned_source(state) or stored_caption_by(folder, rel)
                changed = False
                if by in SOURCE_NAMES and note_sha(
                    folder, rel, CAPTION_SOURCE_SHA, source_digest(folder.path, by, rel)
                ):
                    wrote = True
                    changed = True
                if record_blank_source_hashes(folder, rel):
                    wrote = True
                    changed = True
                if changed:
                    save_progress(folder)
            continue
        if state.startswith(("no valid", "missing ", "invalid ")):
            print(f"miss     {rel}  {state}")
            missing += 1
            continue
        print(f"{'adopt' if apply else 'would adopt'}    {rel}  {state}")
        if not apply:
            adopted += 1
            continue
        chosen_name = planned_source(state)
        chosen, chosen_path, _problem = choose_source(
            folder.path,
            rel,
            (chosen_name,) if chosen_name else ((source,) if source else collection_precedence(folder)),
        )
        if chosen is None or chosen_path is None:
            print(f"miss     {rel}  no valid caption source")
            missing += 1
            continue
        try:
            write_published(folder.path, rel, chosen_path, rules)
        except (OSError, ValueError) as exc:
            print(f"fail     {rel}  {exc}")
            failures += 1
            continue
        if note_caption(folder, rel, by=chosen):
            wrote = True
        digest = source_digest(folder.path, chosen, rel)
        if note_sha(folder, rel, CAPTION_SOURCE_SHA, digest):
            wrote = True
            print(f"      {CAPTION_SOURCE_SHA} {digest}")
        if note_source_sha(folder, rel, chosen):
            wrote = True
        if record_blank_source_hashes(folder, rel):
            wrote = True
        save_progress(folder)
        adopted += 1
    print(f"{adopted} adopted, {kept} kept, {missing} missing sources")
    if not apply:
        print("Dry run. Pass --apply to write captions/.")
    return (1 if failures else 0), wrote


def write_published(
    root: Path,
    rel: str,
    source_path: Path,
    rules: list[tuple[str, str]],
) -> None:
    """Convert one source caption, apply replacements, and write captions/."""
    text = source_path.read_text(encoding="utf-8-sig")
    suffix = source_path.suffix.lower()
    dest_stem = published_stem(root, rel)
    dest_stem.parent.mkdir(parents=True, exist_ok=True)
    if suffix == ".vtt":
        srt = srt_from_vtt(text)
    elif suffix == ".srt":
        srt = text if text.endswith("\n") else text + "\n"
    else:
        raise ValueError(f"{source_path.name} is not an SRT or WebVTT caption")
    replaced = apply_rules(srt, rules, ".srt")
    dest_stem.with_suffix(".srt").write_text(replaced, encoding="utf-8")
    cues = parse_srt(replaced)
    texts = [cue.flat for cue in cues]
    dest_stem.with_suffix(".vtt").write_text(vtt_from_cues(cues, texts), encoding="utf-8")
    dest_stem.with_suffix(".txt").write_text("\n".join(texts) + "\n", encoding="utf-8")
    print_replacement_count(srt_cues_changed(srt, replaced), "at adopt")
    segment_written(dest_stem)


def caption_status(folder: Folder) -> int:
    names = videos_in(folder.path)
    print(folder.path)
    print(f"media: {len(names)}")
    for source in SOURCE_NAMES:
        count = sum(1 for rel in names if valid_source_file(folder.path, source, rel) is not None)
        print(f"{source}: {count}")
    failed = sum(
        1
        for rel in names
        if ollama_failed(folder, rel) and valid_source_file(folder.path, "ollama", rel) is None
    )
    print(f"ollama failed: {failed}")
    adopted: dict[str, int] = {}
    missing = 0
    published = 0
    for rel in names:
        if not published_exists(folder.path, rel):
            missing += 1
            continue
        published += 1
        raw = folder.entries.get(rel) if isinstance(folder.entries, dict) else None
        by = text_of(raw.get("caption_by")) if isinstance(raw, dict) else ""
        label = by or "unknown"
        adopted[label] = adopted.get(label, 0) + 1
    print(f"published: {published}")
    for label in sorted(adopted):
        print(f"adopted {label}: {adopted[label]}")
    print(f"missing published: {missing}")
    return 0


def srt_from_vtt(text: str) -> str:
    cues = parse_vtt(text)
    blocks = []
    for index, cue in enumerate(cues, start=1):
        timing = cue.timing.replace(".", ",")
        if re.match(r"^\d{2}:\d{2}\.\d{3}", timing.strip()):
            timing = "00:" + timing.strip()
        spoken = "\n".join(line for line in cue.text_lines if line.strip()) or cue.flat
        blocks.append(f"{index}\n{timing}\n{spoken}")
    return "\n\n".join(blocks) + "\n"


def vtt_from_cues(cues: list, texts: list[str]) -> str:
    blocks = ["WEBVTT"]
    for cue, spoken in zip(cues, texts):
        timing = cue.timing.replace(",", ".")
        blocks.append(f"{timing}\n{spoken}")
    return "\n\n".join(blocks) + "\n"


def _stem_snapshot(stem: Path) -> dict[str, bytes]:
    saved: dict[str, bytes] = {}
    for suffix in CAPTION_SUFFIXES:
        path = stem.with_suffix(suffix)
        if path.is_file():
            saved[suffix] = path.read_bytes()
    return saved


def _restore_stem(stem: Path, saved: dict[str, bytes]) -> None:
    _remove_stem(stem)
    stem.parent.mkdir(parents=True, exist_ok=True)
    for suffix, data in saved.items():
        stem.with_suffix(suffix).write_bytes(data)


def _remove_stem(stem: Path) -> None:
    for suffix in CAPTION_SUFFIXES:
        path = stem.with_suffix(suffix)
        if path.is_file():
            path.unlink()
