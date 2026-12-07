"""Transcribe a folder into captions/ paths Tsugi Video already understands.

lesson/clip.m4v is written to captions/lesson/clip.vtt. A video that already
has that file is left alone. Process media.yaml then publishes the file and
does not run Whisper again.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from tvutil.catalog import Folder, caption_rel, text_of, videos_in

PROMPT_LIMIT = 224
VOCAB_PREFIX = ". Technical vocabulary: "


def plan(folder: Folder, *, only: list[str], force: bool) -> list[tuple[str, str]]:
    """Return (relative video, caption state) for each selected video."""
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
        caption = folder.path / caption_rel(rel)
        if caption.is_file() and not force:
            rows.append((rel, "have " + caption_rel(rel)))
            continue
        rows.append((rel, "transcribe -> " + caption_rel(rel)))
    return rows


def transcribe(folder: Folder, *, only: list[str], force: bool) -> int:
    whisper = shutil.which(os.environ.get("WHISPER") or "whisper-cli")
    if whisper is None:
        raise SystemExit("whisper-cli is not on PATH. Install whisper-cpp, or set WHISPER.")
    if shutil.which("ffmpeg") is None:
        raise SystemExit("ffmpeg is not on PATH.")
    model = Path(
        os.environ.get("WHISPER_MODEL")
        or os.environ.get("MODEL")
        or (Path.home() / "models" / "ggml-medium.bin")
    ).expanduser()
    if not model.is_file():
        raise SystemExit(f"Whisper model not found: {model}")

    prompt, kept, skipped = build_prompt(folder)
    vocab = find_sidecar(folder, "whisper_vocabulary", "whisper-vocabulary")
    rules_paths = find_sidecar(folder, "whisper_replacements", "whisper-replacements")
    print(f"whisper: {whisper}")
    print(f"model:   {model}")
    if prompt:
        print(f"prompt:  {kept} vocabulary terms" + (f", {skipped} skipped for length" if skipped else ""))
    else:
        print("prompt:  (none)")
    if vocab:
        print("vocabulary: " + ", ".join(str(path.relative_to(folder.path)) for path in vocab))
    else:
        print("vocabulary: not found")
    if rules_paths:
        print("replacements: " + ", ".join(str(path.relative_to(folder.path)) for path in rules_paths))
    else:
        print("replacements: not found")

    rules = load_rules(rules_paths)
    supports_prompt = _supports_prompt(whisper)
    failures = 0
    for rel, state in plan(folder, only=only, force=force):
        if state == "missing":
            print(f"miss  {rel}")
            failures += 1
            continue
        if state.startswith("have "):
            print(f"skip  {rel}  {state}")
            continue
        print(f"run   {rel}")
        try:
            _one(folder, rel, whisper, model, prompt if supports_prompt else "", rules)
        except SystemExit as exc:
            print(f"fail  {rel}  {exc}")
            failures += 1
    return failures


def build_prompt(folder: Folder) -> tuple[str, int, int]:
    hint = text_of(folder.doc.get("course_hint"))
    terms: list[str] = []
    for path in find_sidecar(folder, "whisper_vocabulary", "whisper-vocabulary"):
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                terms.append(stripped)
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


def apply_rules(text: str, rules: list[tuple[str, str]], suffix: str) -> str:
    if not rules or suffix not in {".vtt", ".srt", ".txt"}:
        return text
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
        for src, dst in rules:
            if src in line:
                line = line.replace(src, dst)
        cleaned.append(line)
    body = newline.join(cleaned)
    if ends or cleaned:
        body += newline
    return body


def _one(
    folder: Folder,
    rel: str,
    whisper: str,
    model: Path,
    prompt: str,
    rules: list[tuple[str, str]],
) -> None:
    source = folder.path / rel
    stem = re.sub(r"\.[^/]+$", "", rel)
    dest_vtt = folder.path / "captions" / f"{stem}.vtt"
    dest_vtt.parent.mkdir(parents=True, exist_ok=True)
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
        cmd = [whisper, "-m", str(model), "-f", str(wav), "-of", str(base), "-otxt", "-ovtt", "-osrt"]
        if prompt:
            cmd.extend(["--prompt", prompt])
        result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True)
        if result.returncode != 0:
            err = result.stderr.decode("utf-8", "replace").strip().splitlines()
            tail = "\n".join(err[-8:])
            raise SystemExit(tail or "whisper-cli failed")
        produced = base.with_suffix(".vtt")
        if not produced.is_file():
            raise SystemExit("whisper-cli wrote no WebVTT")
        for suffix in (".vtt", ".srt", ".txt"):
            src = base.with_suffix(suffix)
            if not src.is_file():
                continue
            text = src.read_text(encoding="utf-8")
            target = folder.path / "captions" / f"{stem}{suffix}"
            target.write_text(apply_rules(text, rules, suffix), encoding="utf-8")
        if not dest_vtt.is_file() or dest_vtt.stat().st_size == 0:
            raise SystemExit("caption file is empty")
    print(f"      {caption_rel(rel)}")


def _prompt(hint: str, terms: list[str]) -> str:
    if not terms:
        return hint
    if hint:
        return f"{hint}{VOCAB_PREFIX}{', '.join(terms)}"
    return ", ".join(terms)


def _units(text: str) -> int:
    return (len(text.encode("utf-8")) + 1) // 2


def _supports_prompt(whisper: str) -> bool:
    result = subprocess.run([whisper, "--help"], stdin=subprocess.DEVNULL, capture_output=True, text=True)
    return "--prompt" in (result.stdout + result.stderr)


def _caption_meta(line: str) -> bool:
    stripped = line.strip()
    if stripped == "" or stripped == "WEBVTT":
        return True
    if re.match(r"(NOTE|STYLE|REGION)(\s|$)", stripped):
        return True
    if re.fullmatch(r"\d+", stripped):
        return True
    return "-->" in stripped

