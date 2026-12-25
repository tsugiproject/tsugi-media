"""Deterministic caption line wrapping.

After Whisper, replacements, and optional LLM cleanup, SRT and VTT cues are
rewrapped for readability. Only whitespace changes. Words, punctuation,
timestamps, cue numbers, and cue boundaries stay as they are.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from tvutil.cleanup import parse_srt, parse_vtt

DEFAULT_LINE_WIDTH = 36
_PHRASE_END = ".,;:!?"
_TRAILING = "\"')]}»”’"


def caption_line_width() -> int:
    """Characters per caption line. CAPTION_LINE_WIDTH=0 turns wrapping off."""
    return _env_int("CAPTION_LINE_WIDTH", DEFAULT_LINE_WIDTH)


def wrap_written(dest_stem: Path) -> None:
    """Rewrap dest_stem.srt and dest_stem.vtt when CAPTION_LINE_WIDTH is set."""
    width = caption_line_width()
    if width <= 0:
        return
    for suffix, wrapper in ((".srt", wrap_srt), (".vtt", wrap_vtt)):
        path = dest_stem.with_suffix(suffix)
        if not path.is_file():
            continue
        original = _read(path)
        try:
            updated = wrapper(original, width)
        except ValueError:
            continue
        if updated != original:
            path.write_text(updated, encoding="utf-8")


def wrap_srt(text: str, width: int) -> str:
    """Return SRT with each cue wrapped. Cue numbers and timestamps stay."""
    if width <= 0:
        return text
    cues = parse_srt(text)
    newline = _newline(text)
    blocks: list[str] = []
    for cue in cues:
        lines = wrap_caption_text(cue.flat, width)
        body = newline.join(lines) if lines else ""
        block = f"{cue.ident}{newline}{cue.timing}"
        if body:
            block += newline + body
        blocks.append(block)
    out = (newline + newline).join(blocks)
    if text.endswith(newline) or text.endswith("\n") or blocks:
        out += newline
    if text.startswith("\ufeff"):
        out = "\ufeff" + out
    return out


def wrap_vtt(text: str, width: int) -> str:
    """Return WebVTT with each cue wrapped. Timestamps and the header stay."""
    if width <= 0:
        return text
    newline = _newline(text)
    header, chunks = _vtt_header_and_chunks(text, newline)
    cues = parse_vtt(text)
    if len(cues) != len(chunks):
        raise ValueError("malformed VTT cue")
    rebuilt: list[str] = []
    for cue in cues:
        lines = wrap_caption_text(cue.flat, width)
        block = cue.timing
        if lines:
            block += newline + newline.join(lines)
        rebuilt.append(block)
    body = (newline + newline).join(rebuilt)
    out = header + body
    if text.endswith(newline) or text.endswith("\n") or rebuilt:
        out += newline
    return out


def wrap_caption_text(text: str, width: int) -> list[str]:
    """Wrap one caption into lines. Never splits a word."""
    words = text.split()
    if not words:
        return []
    if width <= 0:
        return [" ".join(words)]
    flat = " ".join(words)
    if len(flat) <= width:
        return [flat]
    if len(flat) <= 2 * width:
        pair = _two_lines(words, width)
        if pair is not None:
            return pair
    return _greedy_wrap(words, width)


def _two_lines(words: list[str], width: int) -> list[str] | None:
    """Split into two lines, preferring a phrase boundary near the middle."""
    best: tuple[tuple[int, int, int, int], list[str]] | None = None
    floor = max(1, width // 3)
    for index in range(1, len(words)):
        left = " ".join(words[:index])
        right = " ".join(words[index:])
        overflow = max(0, len(left) - width) + max(0, len(right) - width)
        phrase = 0 if _ends_phrase(words[index - 1]) and min(len(left), len(right)) >= floor else 1
        balance = abs(len(left) - len(right))
        score = (overflow, phrase, balance, index)
        if best is None or score < best[0]:
            best = (score, [left, right])
    if best is None:
        return None
    return best[1]


def _greedy_wrap(words: list[str], width: int) -> list[str]:
    lines: list[str] = []
    current: list[str] = []
    floor = max(1, width // 3)
    pending = list(words)
    while pending:
        word = pending.pop(0)
        trial = current + [word]
        if current and len(" ".join(trial)) > width:
            break_at = _phrase_break(current, floor)
            if break_at is not None:
                lines.append(" ".join(current[:break_at]))
                pending = current[break_at:] + [word] + pending
            else:
                lines.append(" ".join(current))
                pending = [word] + pending
            current = []
            continue
        current = trial
    if current:
        lines.append(" ".join(current))
    return lines


def _phrase_break(words: list[str], floor: int) -> int | None:
    """Index after the last usable phrase end, or None."""
    for index in range(len(words) - 1, 0, -1):
        left = " ".join(words[:index])
        if len(left) >= floor and _ends_phrase(words[index - 1]):
            return index
    return None


def _ends_phrase(word: str) -> bool:
    stripped = word.rstrip(_TRAILING)
    return bool(stripped) and stripped[-1] in _PHRASE_END


def _vtt_header_and_chunks(text: str, newline: str) -> tuple[str, list[str]]:
    body = text[1:] if text.startswith("\ufeff") else text
    lines = body.split(newline)
    if lines and lines[-1] == "":
        lines = lines[:-1]
    if not lines or not lines[0].lstrip("\ufeff").startswith("WEBVTT"):
        raise ValueError("not WebVTT")
    index = 1
    while index < len(lines) and "-->" not in lines[index]:
        index += 1
    header = newline.join(lines[:index])
    if header:
        header += newline
    if not header.endswith(newline + newline):
        header += newline
    rest = newline.join(lines[index:])
    chunks = _split_cues(rest, newline) if rest.strip() else []
    return header, chunks


def _split_cues(text: str, newline: str) -> list[str]:
    stripped = text.strip("\r\n")
    if not stripped:
        return []
    parts = re.split(rf"{re.escape(newline)}{{2,}}", stripped)
    return [part for part in parts if part.strip()]


def _newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _read(path: Path) -> str:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return handle.read()


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise SystemExit(f"{name} must be an integer") from exc
