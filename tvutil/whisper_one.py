"""Transcribe one media file and write captions next to it.

Unlike tv captions, this does not need a collection folder or media.yaml.
The .vtt, .srt, and .txt land beside the input file, in whatever directory
that file lives in.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from tvutil.captions import (
    caption_settings_line,
    find_replacement_sidecars,
    find_sidecar,
    fit_prompt,
    load_rules,
    load_vocab_terms,
    require_ffmpeg,
    supports_prompt,
    transcribe_to,
    whisper_bin,
    whisper_model,
)
from tvutil.catalog import format_elapsed
from tvutil.catalog import Folder, open_folder, text_of
from tvutil.yamlio import YamlError


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    prog = "whisper-one"
    if not argv or argv[0] in ("-h", "--help"):
        print(f"Usage: {prog} <media-file>")
        print("Writes .txt, .srt, and .vtt next to the input.")
        print("Prints the transcript as Whisper decodes it.")
        print("Uses *whisper-vocabulary* for the prompt and *captions-replacements* after.")
        return 0 if argv and argv[0] in ("-h", "--help") else 1
    if len(argv) != 1:
        print(f"Usage: {prog} <media-file>", file=sys.stderr)
        return 1

    source = Path(argv[0]).expanduser()
    if not source.is_file():
        print(f"Error: file not found: {source}", file=sys.stderr)
        return 1
    source = source.resolve()

    whisper = whisper_bin()
    require_ffmpeg()
    model = whisper_model()

    folder = collection_near(source)
    hint = course_hint(folder)
    vocab = sidecar_near(source, folder, "whisper_vocabulary", "whisper-vocabulary")
    rules_paths = replacement_sidecars_near(source, folder)
    prompt, kept, skipped = fit_prompt(hint, load_vocab_terms(vocab))
    rules = load_rules(rules_paths)
    use_prompt = supports_prompt(whisper)

    print(f"Processing: {source}")
    print(f"whisper:    {whisper}")
    print(f"model:      {model}")
    print(caption_settings_line())
    if hint:
        print(f"hint:       {hint}")
    else:
        print("hint:       (none)")
    if vocab:
        print("vocabulary: " + ", ".join(str(path) for path in vocab))
        print(
            f"prompt:     {kept} vocabulary terms"
            + (f", {skipped} skipped for length" if skipped else "")
        )
    else:
        print("vocabulary: not found")
        print("prompt:     " + (hint or "(none)"))
    if rules_paths:
        print("replacements: " + ", ".join(str(path) for path in rules_paths))
    else:
        print("replacements: not found")
    if vocab and not use_prompt:
        print("NOTE: whisper-cli does not support --prompt; vocabulary will not be used")

    dest_stem = source.parent / source.stem
    print()
    sys.stdout.flush()
    whisper_s, ollama_s = transcribe_to(
        source,
        dest_stem,
        whisper,
        model,
        prompt if use_prompt else "",
        rules,
        live=True,
    )
    print()
    print(
        "time  "
        f"whisper {format_elapsed(whisper_s)}  "
        f"ollama {format_elapsed(ollama_s)}  "
        f"file {format_elapsed(whisper_s + ollama_s)}"
    )
    print("Done:")
    for suffix in (".txt", ".srt", ".vtt"):
        print(f"  {dest_stem.with_suffix(suffix)}")
    return 0


def collection_near(source: Path) -> Folder | None:
    """The nearest folder with media.yaml, walking up from the media file."""
    current = source.parent
    while True:
        yaml_path = current / "media.yaml"
        if yaml_path.is_file():
            try:
                return open_folder(current)
            except (SystemExit, YamlError):
                return None
        if current.parent == current:
            return None
        current = current.parent


def course_hint(folder: Folder | None) -> str:
    env = (os.environ.get("COURSE_HINT") or "").strip()
    if env:
        return env
    if folder is not None:
        return text_of(folder.doc.get("course_hint"))
    return ""


def replacement_sidecars_near(source: Path, folder: Folder | None) -> list[Path]:
    """Caption replacements near a file, including the older whisper-replacements name."""
    if folder is not None:
        found = find_replacement_sidecars(folder)
        if found:
            return found
        named = text_of(folder.doc.get("captions_replacements")) or text_of(
            folder.doc.get("whisper_replacements")
        )
        if named:
            return []
    for needle in ("captions-replacements", "whisper-replacements"):
        found = find_named_upward(source.parent, needle)
        if found:
            return found
    return []


def sidecar_near(
    source: Path,
    folder: Folder | None,
    yaml_key: str,
    needle: str,
) -> list[Path]:
    """Vocabulary or replacements: collection files first, then a walk upward."""
    if folder is not None:
        found = find_sidecar(folder, yaml_key, needle)
        if found:
            return found
        named = text_of(folder.doc.get(yaml_key))
        if named:
            return []
    return find_named_upward(source.parent, needle)


def find_named_upward(start: Path, needle: str) -> list[Path]:
    """Files whose name contains needle, in the first directory that has any.

    Each directory is checked, then its whisper/ child, then the parent.
    MEDIA_ROOT and the current directory are tried after the walk from start.
    """
    starts = [start]
    media_root = (os.environ.get("MEDIA_ROOT") or "").strip()
    if media_root:
        starts.append(Path(media_root).expanduser())
    starts.append(Path.cwd())
    seen: set[Path] = set()
    for origin in starts:
        try:
            resolved = origin.resolve()
        except OSError:
            continue
        if resolved in seen or not resolved.is_dir():
            continue
        seen.add(resolved)
        found = _walk_named(resolved, needle)
        if found:
            return found
    home = Path.home()
    if home.is_dir():
        matches = sorted(
            path for path in home.iterdir() if path.is_file() and needle in path.name
        )
        if matches:
            return matches
    return []


def _walk_named(start: Path, needle: str) -> list[Path]:
    current = start
    while True:
        for directory in (current, current / "whisper"):
            if not directory.is_dir():
                continue
            matches = sorted(
                path for path in directory.iterdir() if path.is_file() and needle in path.name
            )
            if matches:
                return matches
        if current.parent == current:
            return []
        current = current.parent
