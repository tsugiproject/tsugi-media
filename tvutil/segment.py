"""Deterministic caption segmentation after Whisper and optional cleanup.

Merges short and zero-duration cues, wraps lines, splits captions that need
more than two lines, then rewrites SRT, VTT, and TXT. No model is involved.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from tvutil.catalog import Folder, videos_in
from tvutil.cleanup import Cue, parse_srt, parse_vtt
from tvutil.wrap import caption_line_width, wrap_caption_text

MIN_CUE_MS = 1000
MAX_GAP_MS = 1000
DEFAULT_MAX_LEN = 72
_CUE_TIME = re.compile(r"(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})")


@dataclass
class Segment:
    """One caption with millisecond times and flat spoken text."""

    start_ms: int
    end_ms: int
    text: str

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


def caption_max_len() -> int:
    """Maximum caption length used when merging. WHISPER_MAX_LEN=0 turns the limit off."""
    return _env_int("WHISPER_MAX_LEN", DEFAULT_MAX_LEN)


def segment_cues(
    cues: list[Segment],
    *,
    max_len: int | None = None,
    line_width: int | None = None,
) -> list[Segment]:
    """Return repaired cues. Text and chronological order stay."""
    if max_len is None:
        max_len = caption_max_len()
    if line_width is None:
        line_width = caption_line_width()
    cleaned = [_normalized(cue) for cue in cues if cue.text.strip()]
    cleaned = _fix_non_positive(cleaned)
    cleaned = _merge_short(cleaned, max_len=max_len, line_width=line_width)
    cleaned = _split_long(cleaned, line_width=line_width)
    cleaned = _fix_non_positive(cleaned)
    return cleaned


def segment_srt(text: str, *, max_len: int | None = None, line_width: int | None = None) -> str:
    """Return segmented SRT."""
    return render_srt(segment_cues(_segments_from_srt(text), max_len=max_len, line_width=line_width), line_width)


def segment_vtt(text: str, *, max_len: int | None = None, line_width: int | None = None) -> str:
    """Return segmented WebVTT."""
    return render_vtt(segment_cues(_segments_from_vtt(text), max_len=max_len, line_width=line_width), line_width)


def render_srt(cues: list[Segment], line_width: int | None = None) -> str:
    if line_width is None:
        line_width = caption_line_width()
    blocks: list[str] = []
    for index, cue in enumerate(cues, start=1):
        body = _wrapped_body(cue.text, line_width)
        blocks.append(f"{index}\n{_srt_time(cue.start_ms)} --> {_srt_time(cue.end_ms)}\n{body}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def render_vtt(cues: list[Segment], line_width: int | None = None) -> str:
    if line_width is None:
        line_width = caption_line_width()
    blocks = ["WEBVTT"]
    for cue in cues:
        body = _wrapped_body(cue.text, line_width)
        blocks.append(f"{_vtt_time(cue.start_ms)} --> {_vtt_time(cue.end_ms)}\n{body}")
    return "\n\n".join(blocks) + "\n"


def render_txt(cues: list[Segment]) -> str:
    if not cues:
        return ""
    return "\n".join(cue.text for cue in cues) + "\n"


def segment_written(dest_stem: Path) -> bool:
    """Rewrite dest_stem.srt/.vtt/.txt from the current captions.

    Returns true when any file changed. SRT is the source when it exists.
    """
    loaded = _load_segments(dest_stem)
    if loaded is None:
        return False
    cues, line_width = loaded
    processed = segment_cues(cues, line_width=line_width)
    return _write_if_changed(dest_stem, processed, line_width)


def resegment_captions(folder: Folder, *, apply: bool, only: list[str] | None = None) -> int:
    """Repair captions already in captions/. Dry run by default.

    Does not transcribe, run Ollama, or change caption_by.
    """
    print(folder.path)
    print(
        "segmentation: "
        f"max-len {_limit_label(caption_max_len())}, "
        f"line width {_limit_label(caption_line_width())}"
    )
    wanted = set(only or [])
    on_disk = set(videos_in(folder.path))
    if wanted:
        missing = sorted(wanted - on_disk)
        if missing:
            raise ValueError(f"{missing[0]} is not a video in this collection")

    changed = 0
    unchanged = 0
    missing_captions = 0
    for rel in videos_in(folder.path):
        if wanted and rel not in wanted:
            continue
        dest_stem = _caption_stem(folder, rel)
        preview = _preview(dest_stem)
        if preview is None:
            print(f"miss     {rel}  no captions")
            missing_captions += 1
            continue
        if preview == "bad":
            print(f"skip     {rel}  unreadable captions")
            unchanged += 1
            continue
        if not preview:
            print(f"keep     {rel}")
            unchanged += 1
            continue
        print(f"{'segment' if apply else 'would segment'}  {rel}")
        if apply:
            segment_written(dest_stem)
        changed += 1

    noun = "caption" if changed == 1 else "captions"
    print(f"{changed} {noun} {'rewritten' if apply else 'would change'}, {unchanged} unchanged, {missing_captions} missing captions")
    if not apply:
        print("Dry run. Pass --apply to rewrite captions/.")
    return 0


def spoken_words(cues: list[Segment]) -> list[str]:
    words: list[str] = []
    for cue in cues:
        words.extend(cue.text.split())
    return words


def _normalized(cue: Segment) -> Segment:
    return Segment(cue.start_ms, cue.end_ms, " ".join(cue.text.split()))


def _fix_non_positive(cues: list[Segment]) -> list[Segment]:
    """Drop zero-duration cues by folding their text into a neighbor."""
    if not cues:
        return []
    fixed: list[Segment] = []
    pending = ""
    pending_start = 0
    for cue in cues:
        text = " ".join(part for part in (pending, cue.text) if part)
        start = pending_start if pending else cue.start_ms
        pending = ""
        if cue.end_ms <= start:
            if fixed:
                prev = fixed[-1]
                fixed[-1] = Segment(prev.start_ms, prev.end_ms, _join(prev.text, text))
                if prev.end_ms <= prev.start_ms:
                    fixed[-1] = Segment(prev.start_ms, prev.start_ms + 1, fixed[-1].text)
            else:
                pending = text
                pending_start = start
            continue
        if start < cue.start_ms and text != cue.text:
            start = min(start, cue.start_ms)
        if fixed and start < fixed[-1].end_ms:
            start = fixed[-1].end_ms
        if cue.end_ms <= start:
            if fixed:
                prev = fixed[-1]
                fixed[-1] = Segment(prev.start_ms, max(prev.end_ms, prev.start_ms + 1), _join(prev.text, text))
            else:
                pending = text
                pending_start = start
            continue
        fixed.append(Segment(start, cue.end_ms, text))
    if pending:
        if fixed:
            prev = fixed[-1]
            end = prev.end_ms if prev.end_ms > prev.start_ms else prev.start_ms + 1
            fixed[-1] = Segment(prev.start_ms, end, _join(prev.text, pending))
        else:
            end = pending_start + 1
            fixed.append(Segment(pending_start, end, pending))
    return [cue for cue in fixed if cue.text and cue.end_ms > cue.start_ms]


def _merge_short(cues: list[Segment], *, max_len: int, line_width: int) -> list[Segment]:
    merged = list(cues)
    changed = True
    while changed:
        changed = False
        index = 0
        next_pass: list[Segment] = []
        while index < len(merged):
            cue = merged[index]
            if cue.duration_ms >= MIN_CUE_MS:
                next_pass.append(cue)
                index += 1
                continue
            prev = next_pass[-1] if next_pass else None
            nxt = merged[index + 1] if index + 1 < len(merged) else None
            choice = _merge_choice(prev, cue, nxt, max_len=max_len, line_width=line_width)
            if choice == "prev" and prev is not None:
                next_pass[-1] = Segment(prev.start_ms, cue.end_ms, _join(prev.text, cue.text))
                changed = True
                index += 1
                continue
            if choice == "next" and nxt is not None:
                next_pass.append(Segment(cue.start_ms, nxt.end_ms, _join(cue.text, nxt.text)))
                changed = True
                index += 2
                continue
            next_pass.append(cue)
            index += 1
        merged = next_pass
    return merged


def _merge_choice(
    prev: Segment | None,
    cue: Segment,
    nxt: Segment | None,
    *,
    max_len: int,
    line_width: int,
) -> str | None:
    prev_ok = prev is not None and _can_merge(prev, cue, max_len=max_len, line_width=line_width)
    next_ok = nxt is not None and _can_merge(cue, nxt, max_len=max_len, line_width=line_width)
    if prev_ok and next_ok and prev is not None and nxt is not None:
        prev_gap = cue.start_ms - prev.end_ms
        next_gap = nxt.start_ms - cue.end_ms
        return "prev" if prev_gap <= next_gap else "next"
    if prev_ok:
        return "prev"
    if next_ok:
        return "next"
    return None


def _can_merge(left: Segment, right: Segment, *, max_len: int, line_width: int) -> bool:
    gap = right.start_ms - left.end_ms
    if gap > MAX_GAP_MS:
        return False
    combined = _join(left.text, right.text)
    limit = max_len if max_len > 0 else (2 * line_width if line_width > 0 else 0)
    if limit > 0 and len(combined) > limit:
        return False
    if line_width > 0 and len(wrap_caption_text(combined, line_width)) > 2:
        return False
    return True


def _split_long(cues: list[Segment], *, line_width: int) -> list[Segment]:
    if line_width <= 0:
        return cues
    split: list[Segment] = []
    for cue in cues:
        chunks = _two_line_chunks(cue.text, line_width)
        if len(chunks) <= 1 or cue.duration_ms < len(chunks):
            split.append(cue)
            continue
        split.extend(_allocate(cue, chunks))
    return split


def _two_line_chunks(text: str, width: int) -> list[str]:
    words = text.split()
    if not words:
        return []
    chunks: list[str] = []
    current: list[str] = []
    for word in words:
        trial = current + [word]
        if current and len(wrap_caption_text(" ".join(trial), width)) > 2:
            chunks.append(" ".join(current))
            current = [word]
        else:
            current = trial
    if current:
        chunks.append(" ".join(current))
    return chunks


def _allocate(cue: Segment, chunks: list[str]) -> list[Segment]:
    weights = [max(1, len(chunk)) for chunk in chunks]
    total = sum(weights)
    duration = cue.duration_ms
    pieces: list[Segment] = []
    cursor = cue.start_ms
    assigned = 0
    for index, chunk in enumerate(chunks):
        remaining = len(chunks) - index - 1
        if remaining == 0:
            end = cue.end_ms
        else:
            assigned += weights[index]
            end = cue.start_ms + duration * assigned // total
            min_end = cursor + 1
            max_end = cue.end_ms - remaining
            end = min(max(end, min_end), max_end)
        pieces.append(Segment(cursor, end, chunk))
        cursor = end
    return pieces


def _wrapped_body(text: str, line_width: int) -> str:
    if line_width <= 0:
        return text
    lines = wrap_caption_text(text, line_width)
    return "\n".join(lines) if lines else text


def _join(left: str, right: str) -> str:
    return " ".join(part for part in (left.strip(), right.strip()) if part)


def _load_segments(dest_stem: Path) -> tuple[list[Segment], int] | None:
    srt_path = dest_stem.with_suffix(".srt")
    vtt_path = dest_stem.with_suffix(".vtt")
    try:
        if srt_path.is_file():
            return _segments_from_srt(_read(srt_path)), caption_line_width()
        if vtt_path.is_file():
            return _segments_from_vtt(_read(vtt_path)), caption_line_width()
    except ValueError:
        return None
    return None


def _preview(dest_stem: Path) -> bool | str | None:
    has_files = any(dest_stem.with_suffix(suffix).is_file() for suffix in (".srt", ".vtt", ".txt"))
    loaded = _load_segments(dest_stem)
    if loaded is None:
        return "bad" if has_files else None
    cues, line_width = loaded
    processed = segment_cues(cues, line_width=line_width)
    return _would_change(dest_stem, processed, line_width)


def _would_change(dest_stem: Path, cues: list[Segment], line_width: int) -> bool:
    wanted = {
        ".srt": render_srt(cues, line_width),
        ".vtt": render_vtt(cues, line_width),
        ".txt": render_txt(cues),
    }
    for suffix, text in wanted.items():
        path = dest_stem.with_suffix(suffix)
        current = _read(path) if path.is_file() else ""
        if current != text:
            return True
    return False


def _write_if_changed(dest_stem: Path, cues: list[Segment], line_width: int) -> bool:
    wanted = {
        ".srt": render_srt(cues, line_width),
        ".vtt": render_vtt(cues, line_width),
        ".txt": render_txt(cues),
    }
    changed = False
    dest_stem.parent.mkdir(parents=True, exist_ok=True)
    for suffix, text in wanted.items():
        path = dest_stem.with_suffix(suffix)
        current = _read(path) if path.is_file() else None
        if current != text:
            path.write_text(text, encoding="utf-8")
            changed = True
    return changed


def _segments_from_srt(text: str) -> list[Segment]:
    return [_segment_from_cue(cue) for cue in parse_srt(text)]


def _segments_from_vtt(text: str) -> list[Segment]:
    return [_segment_from_cue(cue) for cue in parse_vtt(text)]


def _segment_from_cue(cue: Cue) -> Segment:
    start = _timing_ms(cue.timing, end=False)
    end = _timing_ms(cue.timing, end=True)
    if start is None or end is None:
        raise ValueError("malformed caption timing")
    return Segment(start, end, cue.flat)


def _timing_ms(timing: str, *, end: bool) -> int | None:
    left, _sep, right = timing.partition("-->")
    return _parse_ms(right if end else left)


def _parse_ms(text: str) -> int | None:
    match = _CUE_TIME.search(text)
    if match is None:
        return None
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    millis = int(match.group(4))
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def _srt_time(ms: int) -> str:
    hours, rem = divmod(max(0, ms), 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def _vtt_time(ms: int) -> str:
    return _srt_time(ms).replace(",", ".")


def _caption_stem(folder: Folder, rel: str) -> Path:
    stem = re.sub(r"\.[^/]+$", "", rel)
    return folder.path / "captions" / stem


def _limit_label(value: int) -> str:
    return str(value) if value > 0 else "off"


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
