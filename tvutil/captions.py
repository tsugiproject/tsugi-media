"""Whisper, replacement rules, and caption file helpers.

Collection generation writes caption-sources/. Adoption publishes
captions/lesson/clip.vtt for Tsugi Video. whisper-one still writes captions
beside a single media file.
"""

from __future__ import annotations

import difflib
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import date
from pathlib import Path

from tvutil.catalog import (
    Folder,
    as_int,
    caption_rel,
    entry_map,
    format_elapsed,
    probe_duration,
    text_of,
    title_clock,
    videos_in,
)
from tvutil.cleanup import Cue, cleanup_written, ollama_settings, parse_srt, parse_vtt
from tvutil.segment import segment_written
from tvutil.wrap import caption_line_width

CROSS_CUE_GAP = 1.0
_CUE_TIME = re.compile(
    r"(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})"
)

PROMPT_LIMIT = 224
VOCAB_PREFIX = ". Technical vocabulary: "
DEFAULT_WHISPER_MAX_LEN = 72


def plan(folder: Folder, *, only: list[str], force: bool) -> list[tuple[str, str]]:
    """Return (relative video, caption state) for each selected video.

    A caption file is kept when it exists, unless --force is set or
    caption_media_size is set and the media file is a different size.
    A caption with no stored size is kept. That size is written the next
    time Whisper runs.
    """
    rows: list[tuple[str, str]] = []
    wanted = set(only)
    names = list(folder.entries) if folder.entries else videos_in(folder.path)
    for rel in names:
        if wanted and rel not in wanted:
            continue
        path = folder.path / rel
        if not path.is_file():
            rows.append((rel, "missing"))
            continue
        dest = caption_rel(rel)
        caption = folder.path / dest
        disk_size = path.stat().st_size
        stored = stored_caption_size(folder, rel)
        stale = stored is not None and stored != disk_size
        if caption.is_file() and not force and not stale:
            rows.append((rel, "have " + dest))
            continue
        state = "transcribe -> " + dest
        if stale:
            state += f"  size {stored} -> {disk_size}"
        rows.append((rel, state))
    return rows


def whisper_bin() -> str:
    """The whisper-cli binary, or WHISPER when that is set."""
    whisper = shutil.which(os.environ.get("WHISPER") or "whisper-cli")
    if whisper is None:
        wanted = os.environ.get("WHISPER") or "whisper-cli"
        raise SystemExit(f"{wanted} is not on PATH. Install whisper-cpp, or set WHISPER in media.env.")
    return whisper


def whisper_model() -> Path:
    """ggml model from WHISPER_MODEL, MODEL, or ~/models/ggml-medium.bin."""
    model = Path(
        os.environ.get("WHISPER_MODEL")
        or os.environ.get("MODEL")
        or (Path.home() / "models" / "ggml-medium.bin")
    ).expanduser()
    if not model.is_file():
        raise SystemExit(
            f"Whisper model not found: {model}. Set WHISPER_MODEL or MODEL in media.env, "
            "or put ggml-medium.bin in ~/models."
        )
    return model


def whisper_max_len() -> int:
    """Maximum Whisper segment length. WHISPER_MAX_LEN=0 turns the limit off."""
    return _env_int("WHISPER_MAX_LEN", DEFAULT_WHISPER_MAX_LEN)


def whisper_split_on_word() -> bool:
    """Whether Whisper should split segments on words. Default is true."""
    raw = os.environ.get("WHISPER_SPLIT_ON_WORD")
    if raw is None or raw.strip() == "":
        return True
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def whisper_cmd(
    whisper: str,
    model: Path,
    wav: Path,
    base: Path,
    prompt: str,
) -> list[str]:
    """whisper-cli arguments, including the configured segmentation flags."""
    cmd = [whisper, "-m", str(model), "-f", str(wav), "-of", str(base), "-otxt", "-ovtt", "-osrt"]
    max_len = whisper_max_len()
    if max_len > 0:
        cmd.extend(["--max-len", str(max_len)])
    if whisper_split_on_word():
        cmd.append("--split-on-word")
    if prompt:
        cmd.extend(["--prompt", prompt])
    return cmd


def require_ffmpeg() -> None:
    if shutil.which("ffmpeg") is None:
        raise SystemExit("ffmpeg is not on PATH. Install ffmpeg before this pass.")


def transcribe(folder: Folder, *, only: list[str], force: bool) -> tuple[int, bool]:
    """Run Whisper for videos plan() would transcribe.

    Returns ``(failures, wrote)``. ``wrote`` is true when an entry gained
    caption_media_size, caption_at, and caption_by.
    """
    whisper = whisper_bin()
    require_ffmpeg()
    model = whisper_model()

    prompt, kept, skipped = build_prompt(folder)
    vocab = find_sidecar(folder, "whisper_vocabulary", "whisper-vocabulary")
    rules_paths = find_replacement_sidecars(folder)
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
    rules = load_rules(rules_paths)
    print(replacement_files_line(rules_paths, rules, folder.path))
    supports_prompt = _supports_prompt(whisper)
    failures = 0
    wrote = False
    for rel, state in plan(folder, only=only, force=force):
        if state == "missing":
            print(f"miss  {rel}")
            failures += 1
            continue
        if state.startswith("have "):
            print(f"skip  {rel}  {state}")
            continue
        length = video_seconds(folder, rel)
        print(f"run   {rel}" + (f"  {title_clock(length)}" if length is not None else ""))
        try:
            whisper_s, ollama_s = _one(
                folder, rel, whisper, model, prompt if supports_prompt else "", rules
            )
        except SystemExit as exc:
            print(f"fail  {rel}  {exc}")
            failures += 1
            continue
        if note_caption(folder, rel, by="whisper"):
            wrote = True
        print("      time  " + caption_elapsed_line(whisper_s, ollama_s, length))
    return failures, wrote


def video_seconds(folder: Folder, rel: str) -> int | None:
    """Stored duration when media.yaml has it, otherwise ffprobe."""
    raw = folder.entries.get(rel) if isinstance(folder.entries, dict) else None
    if isinstance(raw, dict):
        stored = as_int(raw.get("duration"))
        if stored is not None:
            return stored
    return probe_duration(folder.path / rel)


def caption_end_seconds(path: Path) -> float | None:
    """End time of the last cue in an SRT or WebVTT file."""
    try:
        text = path.read_text(encoding="utf-8-sig")
        cues = parse_vtt(text) if path.suffix.lower() == ".vtt" else parse_srt(text)
    except (OSError, ValueError):
        return None
    if not cues:
        return None
    return _timing_end(cues[-1].timing)


def stored_caption_size(folder: Folder, rel: str) -> int | None:
    """Byte size of the media file when its caption was made, if we stored one."""
    raw = folder.entries.get(rel) if isinstance(folder.entries, dict) else None
    if not isinstance(raw, dict):
        return None
    return as_int(raw.get("caption_media_size"))


def note_caption(folder: Folder, rel: str, *, by: str) -> bool:
    """Record who captioned this video, when, and how big the media file was.

    Returns false when the video is not an entry in media.yaml. The caption
    files are still written; there is just nowhere to store the provenance.
    Adopt also stores ``caption_source_sha256`` for the source file that was
    published.
    """
    if rel not in folder.entries:
        return False
    entry = entry_map(folder.entries[rel], rel)
    source = folder.path / rel
    entry["caption_media_size"] = source.stat().st_size
    entry["caption_at"] = date.today().isoformat()
    entry["caption_by"] = by
    folder.entries[rel] = entry
    size = entry["caption_media_size"]
    print(f"      caption_by {by}  caption_at {entry['caption_at']}  caption_media_size {size}")
    return True


def load_vocab_terms(paths: list[Path]) -> list[str]:
    terms: list[str] = []
    for path in paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                terms.append(stripped)
    return terms


def fit_prompt(hint: str, terms: list[str]) -> tuple[str, int, int]:
    if not terms:
        return hint, 0, 0
    if _units(_prompt(hint, terms)) <= PROMPT_LIMIT:
        return _prompt(hint, terms), len(terms), 0
    kept: list[str] = []
    for term in terms:
        candidate = kept + [term]
        if _units(_prompt(hint, candidate)) > PROMPT_LIMIT:
            break
        kept = candidate
    return _prompt(hint, kept), len(kept), len(terms) - len(kept)


def build_prompt(folder: Folder) -> tuple[str, int, int]:
    hint = text_of(folder.doc.get("course_hint"))
    terms = load_vocab_terms(find_sidecar(folder, "whisper_vocabulary", "whisper-vocabulary"))
    return fit_prompt(hint, terms)


def find_replacement_sidecars(folder: Folder) -> list[Path]:
    """Caption replacement files, preferring the captions-replacements name."""
    for yaml_key, needle in (
        ("captions_replacements", "captions-replacements"),
        ("whisper_replacements", "whisper-replacements"),
    ):
        found = find_sidecar(folder, yaml_key, needle)
        if found:
            return found
    return []


def find_sidecar(folder: Folder, yaml_key: str, needle: str) -> list[Path]:
    named = text_of(folder.doc.get(yaml_key))
    search = [folder.path / "whisper", folder.path]
    if named:
        for directory in search:
            candidate = directory / named
            if candidate.is_file():
                return [candidate]
    for directory in search:
        if not directory.is_dir():
            continue
        matches = sorted(
            path for path in directory.iterdir() if path.is_file() and needle in path.name
        )
        if matches:
            return matches
    return []


def load_rules(paths: list[Path]) -> list[tuple[str, str]]:
    rules: list[tuple[str, str, int]] = []
    order = 0
    for path in paths:
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if "\t" in line:
                raise SystemExit(f"{path}:{lineno}: tabs are not allowed; use incorrect => correct")
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if "=>" not in stripped:
                raise SystemExit(f"{path}:{lineno}: expected 'incorrect => correct'")
            left, right = stripped.split("=>", 1)
            left, right = left.strip(), right.strip()
            if left == "":
                raise SystemExit(f"{path}:{lineno}: empty left-hand side")
            if left == right:
                continue
            order += 1
            rules.append((left, right, order))
    rules.sort(key=lambda item: (-len(item[0]), item[2]))
    return [(left, right) for left, right, _order in rules]


def replacement_files_line(
    paths: list[Path],
    rules: list[tuple[str, str]],
    root: Path | None = None,
) -> str:
    """Startup line naming the replacement files and how many rules loaded."""
    if not paths:
        return "replacements: not found"
    names: list[str] = []
    for path in paths:
        if root is not None:
            try:
                names.append(str(path.relative_to(root)))
                continue
            except ValueError:
                pass
        names.append(str(path))
    noun = "rule" if len(rules) == 1 else "rules"
    return f"replacements: {', '.join(names)} ({len(rules)} {noun})"


def apply_rules(text: str, rules: list[tuple[str, str]], suffix: str) -> str:
    if not rules or suffix not in {".vtt", ".srt", ".txt"}:
        return text
    if suffix == ".txt":
        return _apply_line_rules(text, rules, suffix)
    try:
        return _apply_cue_rules(text, rules, suffix)
    except ValueError:
        return _apply_line_rules(text, rules, suffix)


def _apply_line_rules(text: str, rules: list[tuple[str, str]], suffix: str) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    ends = text.endswith(newline)
    lines = text.split(newline)
    if ends:
        lines = lines[:-1]
    cleaned: list[str] = []
    for line in lines:
        if suffix in {".vtt", ".srt"} and _caption_meta(line):
            cleaned.append(line)
            continue
        cleaned.append(_replace_once(line, rules))
    body = newline.join(cleaned)
    if ends or cleaned:
        body += newline
    return body


def _apply_cue_rules(text: str, rules: list[tuple[str, str]], suffix: str) -> str:
    """Replace phrases inside a cue, including across its line breaks, then across cues."""
    cues = parse_srt(text) if suffix == ".srt" else parse_vtt(text)
    items = [_cue_item(cue, rules) for cue in cues]
    items = _cross_cue_items(items, rules)
    if _cue_items_unchanged(cues, items):
        return text
    if suffix == ".srt":
        return _rebuild_replaced_srt(text, items)
    return _rebuild_replaced_vtt(text, items)


def _cue_item(cue: Cue, rules: list[tuple[str, str]]) -> dict[str, str]:
    spoken = _replace_once(cue.flat, rules)
    return {
        "ident": cue.ident,
        "timing": cue.timing,
        "text": spoken,
        "raw": cue.raw,
        "orig_ident": cue.ident,
        "orig_timing": cue.timing,
        "orig_flat": cue.flat,
    }


def _cue_items_unchanged(cues: list[Cue], items: list[dict[str, str]]) -> bool:
    if len(cues) != len(items):
        return False
    return all(
        cue.flat == item["text"] and cue.timing == item["timing"]
        for cue, item in zip(cues, items)
    )


def srt_cues_changed(before: str, after: str) -> int:
    """Count SRT cues whose spoken text changed. One cue counts once."""
    if before == after:
        return 0
    try:
        old = [cue.flat for cue in parse_srt(before)] if before.strip() else []
        new = [cue.flat for cue in parse_srt(after)] if after.strip() else []
    except ValueError:
        return 0
    changed = 0
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for tag, i1, i2, _j1, _j2 in matcher.get_opcodes():
        if tag != "equal":
            changed += i2 - i1
    return changed


def print_replacement_count(count: int, when: str | None = None) -> None:
    noun = "line" if count == 1 else "lines"
    suffix = f" ({when})" if when else ""
    print(f"replacements: {count} caption {noun} patched{suffix}")


def caption_elapsed_line(
    whisper_s: float,
    ollama_s: float,
    video_s: int | None = None,
    *,
    include_ollama: bool = True,
) -> str:
    """Video length, Whisper time, plus Ollama and file times when cleanup is configured."""
    parts: list[str] = []
    if video_s is not None:
        parts.append(f"video {title_clock(video_s)}")
    parts.append(f"whisper {format_elapsed(whisper_s)}")
    if include_ollama and ollama_settings() is not None:
        parts.append(f"ollama {format_elapsed(ollama_s)}")
        parts.append(f"file {format_elapsed(whisper_s + ollama_s)}")
    return "  ".join(parts)


def replace_written(dest_stem: Path, rules: list[tuple[str, str]]) -> int:
    """Apply replacement rules to caption files already on disk.

    Returns the number of SRT cues whose text changed.
    """
    srt_path = dest_stem.with_suffix(".srt")
    before = srt_path.read_text(encoding="utf-8") if srt_path.is_file() else ""
    if rules:
        for suffix in (".vtt", ".srt", ".txt"):
            path = dest_stem.with_suffix(suffix)
            if not path.is_file():
                continue
            original = path.read_text(encoding="utf-8")
            updated = apply_rules(original, rules, suffix)
            if updated != original:
                path.write_text(updated, encoding="utf-8")
    sync_txt_from_srt(dest_stem)
    after = srt_path.read_text(encoding="utf-8") if srt_path.is_file() else ""
    return srt_cues_changed(before, after)


def reapply_replacements(folder: Folder, *, apply: bool, only: list[str] | None = None) -> int:
    """Re-run the collection replacement rules on captions already in captions/.

    Dry run by default. Does not transcribe, clean with Ollama, or change
    caption_by. After a write, captions are segmented again.
    """
    rules_paths = find_replacement_sidecars(folder)
    rules = load_rules(rules_paths)
    print(folder.path)
    print(replacement_files_line(rules_paths, rules, folder.path))
    if not rules_paths:
        return 0
    if not rules:
        print("No replacement rules.")
        return 0

    wanted = set(only or [])
    on_disk = set(videos_in(folder.path))
    if wanted:
        missing = sorted(wanted - on_disk)
        if missing:
            raise ValueError(f"{missing[0]} is not a video in this collection")

    patched = 0
    unchanged = 0
    missing_captions = 0
    for rel in videos_in(folder.path):
        if wanted and rel not in wanted:
            continue
        dest_stem = _caption_stem(folder, rel)
        if not _has_caption_files(dest_stem):
            print(f"miss     {rel}  no captions")
            missing_captions += 1
            continue
        count = _replacement_preview(dest_stem, rules)
        if count == 0:
            print(f"keep     {rel}")
            unchanged += 1
            continue
        noun = "line" if count == 1 else "lines"
        print(f"{'replace' if apply else 'would replace'}  {rel}  {count} caption {noun}")
        if apply:
            replace_written(dest_stem, rules)
            segment_written(dest_stem)
        patched += 1

    print(
        f"{patched} patched, {unchanged} unchanged, {missing_captions} missing captions"
    )
    if not apply:
        print("Dry run. Pass --apply to rewrite captions/.")
    return 0


def _caption_stem(folder: Folder, rel: str) -> Path:
    stem = re.sub(r"\.[^/]+$", "", rel)
    return folder.path / "captions" / stem


def _has_caption_files(dest_stem: Path) -> bool:
    return any(dest_stem.with_suffix(suffix).is_file() for suffix in (".srt", ".vtt", ".txt"))


def _replacement_preview(dest_stem: Path, rules: list[tuple[str, str]]) -> int:
    srt_path = dest_stem.with_suffix(".srt")
    if srt_path.is_file():
        before = srt_path.read_text(encoding="utf-8")
        return srt_cues_changed(before, apply_rules(before, rules, ".srt"))
    vtt_path = dest_stem.with_suffix(".vtt")
    if vtt_path.is_file():
        before = vtt_path.read_text(encoding="utf-8")
        after = apply_rules(before, rules, ".vtt")
        return 0 if before == after else 1
    txt_path = dest_stem.with_suffix(".txt")
    before = txt_path.read_text(encoding="utf-8")
    after = apply_rules(before, rules, ".txt")
    return 0 if before == after else 1


def transcribe_to(
    source: Path,
    dest_stem: Path,
    whisper: str,
    model: Path,
    prompt: str,
    rules: list[tuple[str, str]],
    *,
    live: bool = False,
    replace: bool = True,
    run_cleanup: bool = True,
) -> tuple[float, float]:
    """Extract audio, run Whisper, and write dest_stem.vtt/.srt/.txt.

    When live is true, whisper-cli prints each segment as it is decoded.
    ``replace`` applies the shared replacement rules. ``run_cleanup`` runs
    optional Ollama cleanup and the post-cleanup replacement pass.
    Collection Whisper writes leave both off and segment the raw source.
    Returns ``(whisper_seconds, ollama_seconds)``.
    """
    dest_vtt = dest_stem.with_suffix(".vtt")
    dest_vtt.parent.mkdir(parents=True, exist_ok=True)
    whisper_started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="tv-whisper-") as tmp:
        temp = Path(tmp)
        wav = temp / "audio.wav"
        base = temp / "out"
        extract = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(source), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav)],
            capture_output=True,
        )
        if extract.returncode != 0 or not wav.is_file():
            err = extract.stderr.decode("utf-8", "replace").strip()
            raise SystemExit(err or "ffmpeg failed")
        cmd = whisper_cmd(whisper, model, wav, base, prompt)
        if live:
            result = subprocess.run(cmd, stdin=subprocess.DEVNULL)
            if result.returncode != 0:
                raise SystemExit("whisper-cli failed")
        else:
            result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True)
            if result.returncode != 0:
                err = result.stderr.decode("utf-8", "replace").strip().splitlines()
                tail = "\n".join(err[-8:])
                raise SystemExit(tail or "whisper-cli failed")
        produced = base.with_suffix(".vtt")
        if not produced.is_file():
            raise SystemExit("whisper-cli wrote no WebVTT")
        original_srt = ""
        for suffix in (".vtt", ".srt", ".txt"):
            src = base.with_suffix(suffix)
            if not src.is_file():
                continue
            text = src.read_text(encoding="utf-8")
            if suffix == ".srt":
                original_srt = text
            written = apply_rules(text, rules, suffix) if replace else text
            dest_stem.with_suffix(suffix).write_text(written, encoding="utf-8")
        if replace:
            sync_txt_from_srt(dest_stem)
        if not dest_vtt.is_file() or dest_vtt.stat().st_size == 0:
            raise SystemExit("caption file is empty")
        if replace:
            replaced_srt = dest_stem.with_suffix(".srt")
            after_srt = replaced_srt.read_text(encoding="utf-8") if replaced_srt.is_file() else ""
            cleanup = run_cleanup and ollama_settings() is not None
            print_replacement_count(
                srt_cues_changed(original_srt, after_srt),
                "before cleanup" if cleanup else None,
            )
    whisper_s = time.monotonic() - whisper_started
    if run_cleanup:
        ollama_s = finish_written(dest_stem, rules)
    else:
        segment_written(dest_stem)
        ollama_s = 0.0
    return whisper_s, ollama_s


def finish_written(dest_stem: Path, rules: list[tuple[str, str]]) -> float:
    """Optional Ollama cleanup, then caption segmentation.

    When cleanup is configured, replacement rules run again afterward so a
    known mistake Ollama put back is still corrected. Returns cleanup seconds.
    """
    ollama_s = 0.0
    if ollama_settings() is not None:
        ollama_s, _reason = cleanup_written(dest_stem)
        print_replacement_count(replace_written(dest_stem, rules), "after cleanup")
    segment_written(dest_stem)
    return ollama_s


def _one(
    folder: Folder,
    rel: str,
    whisper: str,
    model: Path,
    prompt: str,
    rules: list[tuple[str, str]],
) -> tuple[float, float]:
    source = folder.path / rel
    stem = re.sub(r"\.[^/]+$", "", rel)
    times = transcribe_to(source, folder.path / "captions" / stem, whisper, model, prompt, rules)
    print(f"      {caption_rel(rel)}")
    return times


def _prompt(hint: str, terms: list[str]) -> str:
    if not terms:
        return hint
    if hint:
        return f"{hint}{VOCAB_PREFIX}{', '.join(terms)}"
    return ", ".join(terms)


def _units(text: str) -> int:
    return (len(text.encode("utf-8")) + 1) // 2


def supports_prompt(whisper: str) -> bool:
    return _supports_prompt(whisper)


def _supports_prompt(whisper: str) -> bool:
    result = subprocess.run([whisper, "--help"], stdin=subprocess.DEVNULL, capture_output=True, text=True)
    return "--prompt" in (result.stdout + result.stderr)


def _replace_once(line: str, rules: list[tuple[str, str]]) -> str:
    """Replace whole-word matches once, longest rule first.

    A short rule such as sugi => Tsugi must not rewrite Tsugi into TTsugi.
    """
    mapping, pattern = _rule_pattern(rules)
    if pattern is None:
        return line
    return pattern.sub(lambda match: mapping[match.group(0)], line)


def _rule_pattern(rules: list[tuple[str, str]]) -> tuple[dict[str, str], re.Pattern[str] | None]:
    mapping: dict[str, str] = {}
    for src, dst in rules:
        if src and src not in mapping:
            mapping[src] = dst
    if not mapping:
        return mapping, None
    pattern = re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(src) for src in mapping) + r")(?!\w)"
    )
    return mapping, pattern


def _cross_cue_items(items: list[dict[str, str]], rules: list[tuple[str, str]]) -> list[dict[str, str]]:
    """Replace a phrase that starts in one cue and finishes in the next."""
    mapping, pattern = _rule_pattern(rules)
    if pattern is None:
        return items
    updated = [dict(item) for item in items]
    index = 0
    while index < len(updated) - 1:
        left = updated[index]
        right = updated[index + 1]
        if not left["text"] or not right["text"]:
            index += 1
            continue
        if _cue_gap(left["timing"], right["timing"]) > CROSS_CUE_GAP:
            index += 1
            continue
        combined = left["text"] + " " + right["text"]
        match = _spanning_match(pattern, combined, len(left["text"]))
        if match is None:
            index += 1
            continue
        consumed = match.end() - (len(left["text"]) + 1)
        remainder = right["text"][consumed:].lstrip()
        prefix = left["text"][: match.start()]
        left["text"] = prefix + mapping[match.group(0)]
        if remainder:
            right["text"] = remainder
            index += 1
            continue
        left["timing"] = _with_end_time(left["timing"], right["timing"])
        del updated[index + 1]
        index += 1
    return updated


def _with_end_time(timing: str, other_timing: str) -> str:
    """Keep this cue's start and take the other cue's end."""
    left, sep, _right = timing.partition("-->")
    _other_left, other_sep, other_right = other_timing.partition("-->")
    if not sep or not other_sep:
        return timing
    return f"{left}{sep}{other_right}"


def _spanning_match(pattern: re.Pattern[str], combined: str, left_len: int) -> re.Match[str] | None:
    for match in pattern.finditer(combined):
        if match.start() < left_len < match.end():
            return match
    return None


def _cue_gap(left_timing: str, right_timing: str) -> float:
    left_end = _timing_end(left_timing)
    right_start = _timing_start(right_timing)
    if left_end is None or right_start is None:
        return 0.0
    return right_start - left_end


def _timing_start(timing: str) -> float | None:
    left, _sep, _right = timing.partition("-->")
    return _parse_cue_time(left)


def _timing_end(timing: str) -> float | None:
    _left, _sep, right = timing.partition("-->")
    return _parse_cue_time(right)


def _parse_cue_time(text: str) -> float | None:
    match = _CUE_TIME.search(text)
    if match is None:
        return None
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    millis = int(match.group(4))
    return hours * 3600 + minutes * 60 + seconds + millis / 1000


def _rebuild_replaced_srt(original: str, items: list[dict[str, str]]) -> str:
    newline = "\r\n" if "\r\n" in original else "\n"
    rebuilt: list[str] = []
    for index, item in enumerate(items, start=1):
        ident = str(index)
        if (
            item["text"] == item["orig_flat"]
            and item["timing"] == item["orig_timing"]
            and item["orig_ident"] == ident
        ):
            rebuilt.append(item["raw"])
            continue
        rebuilt.append(f"{ident}{newline}{item['timing']}{newline}{item['text']}")
    body = (newline + newline).join(rebuilt)
    if original.endswith(newline) or original.endswith("\n") or rebuilt:
        body += newline
    if original.startswith("\ufeff"):
        body = "\ufeff" + body
    return body


def _rebuild_replaced_vtt(original: str, items: list[dict[str, str]]) -> str:
    newline = "\r\n" if "\r\n" in original else "\n"
    body = original[1:] if original.startswith("\ufeff") else original
    lines = body.split(newline)
    header_end = 0
    for index, line in enumerate(lines):
        if "-->" in line:
            header_end = index
            break
        header_end = index + 1
    header = newline.join(lines[:header_end]).rstrip()
    blocks = [header] if header else ["WEBVTT"]
    for item in items:
        if item["text"] == item["orig_flat"] and item["timing"] == item["orig_timing"]:
            blocks.append(item["raw"])
            continue
        blocks.append(f"{item['timing']}{newline}{item['text']}")
    out = (newline + newline).join(blocks)
    if original.endswith(newline) or original.endswith("\n") or blocks:
        out += newline
    if original.startswith("\ufeff"):
        out = "\ufeff" + out
    return out


def sync_txt_from_srt(dest_stem: Path) -> None:
    """Keep the transcript aligned with the SRT after a cross-cue replacement."""
    srt_path = dest_stem.with_suffix(".srt")
    txt_path = dest_stem.with_suffix(".txt")
    if not srt_path.is_file() or not txt_path.is_file():
        return
    try:
        cues = parse_srt(srt_path.read_text(encoding="utf-8"))
    except ValueError:
        return
    txt_path.write_text("\n".join(cue.flat for cue in cues) + "\n", encoding="utf-8")


def caption_settings_line() -> str:
    """One log line for Whisper segmentation and caption wrapping."""
    max_len = whisper_max_len()
    width = caption_line_width()
    split = "on" if whisper_split_on_word() else "off"
    length = str(max_len) if max_len > 0 else "off"
    wrap = str(width) if width > 0 else "off"
    return f"captions: max-len {length}, split-on-word {split}, line width {wrap}"


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise SystemExit(f"{name} must be an integer") from exc


def _caption_meta(line: str) -> bool:
    stripped = line.strip()
    if stripped == "" or stripped == "WEBVTT":
        return True
    if re.match(r"(NOTE|STYLE|REGION)(\s|$)", stripped):
        return True
    if re.fullmatch(r"\d+", stripped):
        return True
    return "-->" in stripped

