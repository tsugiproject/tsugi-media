"""Optional Ollama cleanup of Whisper SRT captions.

The collection prompt, reconstruction, and validation live here so the
Whisper path can keep writing captions when Ollama is missing or the model
returns something we cannot trust.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from tvutil.yamlio import YamlError, load_file

DEFAULT_URL = "http://localhost:11434"
TEMPERATURE = 0.1
SEED = 42
NUM_CTX = 32768
NUM_PREDICT = 16384
MAX_CLEANUP_SECONDS = 25 * 60
CONNECT_TIMEOUT = 3
INFER_TIMEOUT = 600
CONTEXT_RESERVE = 256
DEFAULT_PROMPT_PATH = Path(__file__).with_name("caption_cleanup.txt")
VOCAB_INTRO = (
    "The following vocabulary contains preferred spellings\n"
    "of technical terms used in this course."
)
REPLACEMENT_INTRO = (
    "The replacement list contains known speech recognition\n"
    "errors and their intended corrections."
)
LIST_USE = (
    "Use these lists as references when correcting captions.\n"
    "Do not introduce terms or content that were not spoken."
)

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_NUMBERED = re.compile(r"^(\d+):\s*(.*)$")
_SRT_TIMING = re.compile(
    r"^\d{1,2}:\d{2}:\d{2},\d{3}\s+-->\s+\d{1,2}:\d{2}:\d{2},\d{3}"
)
_VTT_TIMING = re.compile(
    r"^(?:\d{1,2}:)?\d{2}:\d{2}\.\d{3}\s+-->\s+(?:\d{1,2}:)?\d{2}:\d{2}\.\d{3}"
)


@dataclass
class Cue:
    """One caption, with the original bytes kept for an unchanged rewrite."""

    ident: str
    timing: str
    text_lines: list[str]
    raw: str

    @property
    def flat(self) -> str:
        parts = [line.strip() for line in self.text_lines if line.strip()]
        return " ".join(parts)


def cleanup_written(dest_stem: Path) -> tuple[float, str]:
    """Post-process dest_stem.srt when Ollama can do it. Never raises.

    Returns ``(seconds, reason)``. An empty reason means cleanup succeeded,
    including a successful reply that changed no caption lines.
    """
    started = time.monotonic()
    srt_path = dest_stem.with_suffix(".srt")
    if not srt_path.is_file():
        return 0.0, "caption file is missing"
    try:
        reason = _cleanup_written(dest_stem, srt_path)
    except Exception as exc:
        print(f"cleanup: skipped ({exc})")
        reason = str(exc)
    return time.monotonic() - started, reason


def numbered_text(cues: list[Cue]) -> str:
    """One caption per line: ``6: spoken words``."""
    return "\n".join(f"{cue.ident}: {cue.flat}" for cue in cues)


def parse_srt(text: str) -> list[Cue]:
    """Parse SRT into cues. Raises ValueError when the file is not usable."""
    newline = _newline(text)
    body = text[1:] if text.startswith("\ufeff") else text
    chunks = _split_cues(body, newline)
    cues: list[Cue] = []
    for chunk in chunks:
        cue = _parse_srt_chunk(chunk, newline)
        if cue is None:
            raise ValueError("malformed SRT cue")
        cues.append(cue)
    if not cues:
        raise ValueError("no SRT cues")
    return cues


def reconstruct_srt(original: str, cues: list[Cue], texts: list[str]) -> str:
    """Rebuild SRT, keeping original cue bytes when the text did not change."""
    if len(cues) != len(texts):
        raise ValueError("caption count changed")
    newline = _newline(original)
    rebuilt: list[str] = []
    for cue, text in zip(cues, texts):
        if text == cue.flat:
            rebuilt.append(cue.raw)
            continue
        rebuilt.append(f"{cue.ident}{newline}{cue.timing}{newline}{text}")
    body = (newline + newline).join(rebuilt)
    if original.endswith(newline) or original.endswith("\n"):
        body += newline
    if original.startswith("\ufeff"):
        body = "\ufeff" + body
    return body


def parse_numbered(response: str, cues: list[Cue]) -> list[str]:
    """Return cleaned caption texts, or raise ValueError."""
    cleaned = _THINK.sub("", response).strip()
    if not cleaned:
        raise ValueError("empty model response")
    lines = cleaned.splitlines()
    if len(lines) != len(cues):
        raise ValueError("model returned the wrong number of captions")
    texts: list[str] = []
    for cue, line in zip(cues, lines):
        match = _NUMBERED.fullmatch(line.rstrip())
        if match is None:
            raise ValueError("malformed numbered caption")
        ident, text = match.group(1), match.group(2).strip()
        if ident != cue.ident:
            raise ValueError("caption IDs are missing, extra, or out of order")
        if text == "":
            raise ValueError("empty caption text")
        texts.append(text)
    return texts


def parse_cleaned_srt(response: str, cues: list[Cue]) -> list[str]:
    """Return cleaned caption texts from an SRT reply, or raise ValueError."""
    cleaned = _THINK.sub("", response).strip()
    if not cleaned:
        raise ValueError("empty model response")
    if cleaned.startswith("```"):
        raise ValueError("model returned Markdown instead of SRT")
    try:
        got = parse_srt(cleaned)
    except ValueError as exc:
        raise ValueError("model did not return valid SRT") from exc
    if len(got) != len(cues):
        raise ValueError("model returned the wrong number of captions")
    texts: list[str] = []
    for original, cue in zip(cues, got):
        if cue.ident != original.ident:
            raise ValueError("caption IDs are missing, extra, or out of order")
        if cue.flat == "":
            raise ValueError("empty caption text")
        texts.append(cue.flat)
    return texts


def timestamps_of(text: str) -> list[str]:
    return [cue.timing for cue in parse_srt(text)]


def lecture_seconds(cues: list[Cue]) -> float:
    """End time of the last caption, in seconds."""
    stamp = cues[-1].timing.split("-->")[-1].strip().replace(",", ".")
    hours, minutes, seconds = stamp.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def prompt_file(start: Path | None = None) -> Path | None:
    """Collection prompt from OLLAMA_PROMPT or media.yaml, or None for the default."""
    raw = os.environ.get("OLLAMA_PROMPT")
    if raw is not None and raw.strip() != "":
        path = Path(os.path.expandvars(raw.strip())).expanduser()
        if not path.is_absolute():
            media_root = (os.environ.get("MEDIA_ROOT") or "").strip()
            base = Path(media_root).expanduser() if media_root else Path.cwd()
            path = base / path
        return path
    if start is None:
        return None
    return yaml_prompt_file(start)


def yaml_prompt_file(start: Path) -> Path | None:
    """Prompt named by caption_cleanup in the nearest media.yaml."""
    root = collection_root(start)
    if root is None:
        return None
    try:
        _preamble, doc = load_file(root / "media.yaml")
    except (OSError, YamlError):
        return None
    named = doc.get("caption_cleanup")
    if named is None:
        return None
    text = str(named).strip()
    if text == "":
        return None
    path = Path(os.path.expandvars(text)).expanduser()
    if path.is_absolute():
        return path
    if "/" in text or "\\" in text:
        return root / path
    for directory in (root / "whisper", root):
        candidate = directory / path
        if candidate.is_file():
            return candidate
    return root / "whisper" / path


def cleanup_prompt(prompt_text: str, start: Path, srt: str) -> str:
    """Caption prompt plus Whisper vocabulary and replacements, then the SRT."""
    parts = [prompt_text.rstrip()]
    vocab = collection_vocabulary(start)
    rules = collection_replacements(start)
    if vocab:
        parts.append(VOCAB_INTRO)
        parts.append("\n".join(vocab))
    if rules:
        parts.append(REPLACEMENT_INTRO)
        parts.append("\n".join(f"{left} => {right}" for left, right in rules))
    if vocab or rules:
        parts.append(LIST_USE)
    parts.append(srt)
    return "\n\n".join(parts)


def collection_vocabulary(start: Path) -> list[str]:
    terms: list[str] = []
    for path in collection_sidecars(start, "whisper_vocabulary", "whisper-vocabulary"):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                terms.append(stripped)
    return terms


def collection_replacements(start: Path) -> list[tuple[str, str]]:
    rules: list[tuple[str, str]] = []
    for path in collection_replacement_sidecars(start):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            if "\t" in line:
                continue
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=>" not in stripped:
                continue
            left, right = stripped.split("=>", 1)
            left, right = left.strip(), right.strip()
            if left == "" or left == right:
                continue
            rules.append((left, right))
    return rules


def collection_replacement_sidecars(start: Path) -> list[Path]:
    """Caption replacement files, preferring the captions-replacements name."""
    for yaml_key, needle in (
        ("captions_replacements", "captions-replacements"),
        ("whisper_replacements", "whisper-replacements"),
    ):
        found = collection_sidecars(start, yaml_key, needle)
        if found:
            return found
    return []


def collection_sidecars(start: Path, yaml_key: str, needle: str) -> list[Path]:
    """Whisper vocabulary or replacements for the collection that owns start."""
    root = collection_root(start)
    if root is None:
        return []
    try:
        _preamble, doc = load_file(root / "media.yaml")
    except (OSError, YamlError):
        doc = {}
    named = doc.get(yaml_key)
    search = [root / "whisper", root]
    if named is not None and str(named).strip():
        filename = str(named).strip()
        for directory in search:
            candidate = directory / filename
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


def collection_root(start: Path) -> Path | None:
    current = start if start.is_dir() else start.parent
    while True:
        if (current / "media.yaml").is_file():
            return current
        if current.parent == current:
            return None
        current = current.parent


def resolve_prompt_path(start: Path | None = None) -> Path:
    path = prompt_file(start)
    if path is None:
        return DEFAULT_PROMPT_PATH
    return path


def prompt_label(path: Path, start: Path | None = None) -> str:
    """Short path for the cleanup log: collection-relative when possible."""
    resolved = path.expanduser()
    try:
        resolved = resolved.resolve()
    except OSError:
        pass
    if start is not None:
        root = collection_root(start)
        if root is not None:
            try:
                return resolved.relative_to(root.resolve()).as_posix()
            except ValueError:
                pass
    try:
        return resolved.relative_to(DEFAULT_PROMPT_PATH.parent.parent.resolve()).as_posix()
    except ValueError:
        return str(path)


def load_prompt(start: Path | None = None) -> str | None:
    path = resolve_prompt_path(start)
    if not path.is_file():
        print(f"cleanup: skipped (prompt not found: {path})")
        return None
    text = _read(path).strip()
    if text == "":
        print(f"cleanup: skipped (prompt is empty: {path})")
        return None
    return text


def estimate_tokens(text: str) -> int:
    """Conservative token guess: about three UTF-8 bytes per token."""
    return max(1, (len(text.encode("utf-8")) + 2) // 3)


def fits_context(prompt: str, numbered: str) -> bool:
    incoming = estimate_tokens(prompt)
    outgoing = estimate_tokens(numbered)
    if outgoing > NUM_PREDICT:
        return False
    return incoming + outgoing + CONTEXT_RESERVE <= NUM_CTX


def ollama_settings() -> tuple[str, str] | None:
    """Return (url, model), or None when cleanup is disabled.

    Cleanup runs only when OLLAMA_MODEL is set. An unset or empty model
    skips the Ollama pass. An unset URL uses localhost.
    """
    raw_model = os.environ.get("OLLAMA_MODEL")
    if raw_model is None or raw_model.strip() == "":
        return None
    model = raw_model.strip()
    raw_url = os.environ.get("OLLAMA_URL")
    if raw_url is not None and raw_url.strip() == "":
        return None
    url = DEFAULT_URL if raw_url is None else raw_url.strip().rstrip("/")
    return url, model


def ollama_ready(url: str, model: str) -> str | None:
    """None when the server is up and the model is installed. Otherwise why not."""
    try:
        payload = _get_json(url + "/api/tags", CONNECT_TIMEOUT)
    except Exception:
        return "Ollama is not running"
    names = _installed_models(payload)
    if model not in names:
        return f"model {model} is not installed"
    return None


def ollama_generate(url: str, model: str, prompt: str) -> str:
    """Stream a completion. Raises ValueError when generation did not finish."""
    body = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": True,
            "options": {
                "temperature": TEMPERATURE,
                "seed": SEED,
                "num_ctx": NUM_CTX,
                "num_predict": NUM_PREDICT,
            },
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        url + "/api/generate",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    pieces: list[str] = []
    done = False
    done_reason = ""
    with urllib.request.urlopen(request, timeout=INFER_TIMEOUT) as response:
        for raw in response:
            line = raw.decode("utf-8").strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError("Ollama returned malformed JSON") from exc
            if event.get("error"):
                raise ValueError(str(event["error"]))
            piece = event.get("response")
            if isinstance(piece, str):
                pieces.append(piece)
            if event.get("done"):
                done = True
                done_reason = str(event.get("done_reason") or "")
    if not done:
        raise ValueError("Ollama stream ended before completion")
    if done_reason == "length":
        raise ValueError("Ollama truncated the caption cleanup")
    return "".join(pieces)


def _cleanup_written(dest_stem: Path, srt_path: Path) -> str:
    """Clean dest_stem. Returns an empty string on success, or a failure reason."""
    settings = ollama_settings()
    if settings is None:
        return "OLLAMA_MODEL is unset"
    prompt_path = resolve_prompt_path(dest_stem)
    prompt_text = load_prompt(dest_stem)
    if prompt_text is None:
        if not prompt_path.is_file():
            return f"prompt not found: {prompt_path}"
        return f"prompt is empty: {prompt_path}"
    print(f"cleanup: prompt {prompt_label(prompt_path, dest_stem)}")
    url, model = settings
    original = _read(srt_path)
    try:
        cues = parse_srt(original)
    except ValueError as exc:
        print(f"cleanup: skipped ({exc})")
        return str(exc)
    if lecture_seconds(cues) >= MAX_CLEANUP_SECONDS:
        print("cleanup: skipped (lecture is 25 minutes or longer)")
        return "lecture is 25 minutes or longer"
    prompt = cleanup_prompt(prompt_text, dest_stem, original)
    if not fits_context(prompt, original):
        print("cleanup: skipped (captions do not fit the model context)")
        return "captions do not fit the model context"
    reason = ollama_ready(url, model)
    if reason:
        print(f"cleanup: skipped ({reason})")
        return reason
    print(f"cleanup: {model}")
    try:
        response = ollama_generate(url, model, prompt)
        texts = parse_cleaned_srt(response, cues)
        rebuilt = reconstruct_srt(original, cues, texts)
        if timestamps_of(rebuilt) != [cue.timing for cue in cues]:
            raise ValueError("reconstructed SRT changed a timestamp")
        parse_srt(rebuilt)
    except Exception as exc:
        print(f"cleanup: skipped ({exc})")
        return str(exc)
    changed = sum(1 for cue, text in zip(cues, texts) if text != cue.flat)
    if rebuilt == original:
        print("cleanup: 0 caption lines patched by ollama pass")
        return ""
    _replace_captions(dest_stem, rebuilt, cues, texts)
    noun = "line" if changed == 1 else "lines"
    print(f"cleanup: {changed} caption {noun} patched by ollama pass")
    return ""


def _replace_captions(
    dest_stem: Path, rebuilt: str, cues: list[Cue], texts: list[str]
) -> None:
    srt_path = dest_stem.with_suffix(".srt")
    vtt_path = dest_stem.with_suffix(".vtt")
    txt_path = dest_stem.with_suffix(".txt")
    writes: list[tuple[Path, str]] = [(srt_path, rebuilt)]
    if vtt_path.is_file():
        writes.append((vtt_path, _updated_vtt(_read(vtt_path), cues, texts)))
    if txt_path.is_file():
        writes.append((txt_path, _updated_txt(_read(txt_path), cues, texts)))
    staged: list[tuple[Path, Path]] = []
    try:
        for dest, content in writes:
            staged.append((_stage(dest, content), dest))
        for temp, dest in staged:
            os.replace(temp, dest)
    except Exception:
        for temp, _dest in staged:
            if temp.exists():
                temp.unlink()
        raise


def _updated_vtt(original: str, cues: list[Cue], texts: list[str]) -> str:
    try:
        vtt_cues = parse_vtt(original)
    except ValueError:
        return _vtt_from_srt(cues, texts, original)
    if len(vtt_cues) != len(cues):
        return _vtt_from_srt(cues, texts, original)
    newline = _newline(original)
    rebuilt: list[str] = []
    header, body_cues = _vtt_header_and_cues(original, newline)
    if len(body_cues) != len(cues):
        return _vtt_from_srt(cues, texts, original)
    for cue, text, raw in zip(cues, texts, body_cues):
        if text == cue.flat:
            rebuilt.append(raw)
            continue
        timing = raw.split(newline, 1)[0]
        rebuilt.append(f"{timing}{newline}{text}")
    body = (newline + newline).join(rebuilt)
    out = header + body
    if original.endswith(newline) or original.endswith("\n"):
        out += newline
    return out


def parse_vtt(text: str) -> list[Cue]:
    newline = _newline(text)
    _header, chunks = _vtt_header_and_cues(text, newline)
    cues: list[Cue] = []
    for index, chunk in enumerate(chunks, start=1):
        lines = chunk.split(newline)
        if not lines or not _VTT_TIMING.match(lines[0].strip()):
            raise ValueError("malformed VTT cue")
        cues.append(
            Cue(
                ident=str(index),
                timing=lines[0],
                text_lines=lines[1:],
                raw=chunk,
            )
        )
    if not cues:
        raise ValueError("no VTT cues")
    return cues


def _updated_txt(original: str, cues: list[Cue], texts: list[str]) -> str:
    newline = _newline(original)
    lines = [text for text in texts]
    body = newline.join(lines)
    if original.endswith(newline) or original.endswith("\n") or lines:
        body += newline
    return body


def _vtt_from_srt(cues: list[Cue], texts: list[str], original: str) -> str:
    newline = _newline(original) if original else "\n"
    blocks = ["WEBVTT"]
    for cue, text in zip(cues, texts):
        timing = cue.timing.replace(",", ".")
        blocks.append(f"{timing}{newline}{text}")
    return (newline + newline).join(blocks) + newline


def _vtt_header_and_cues(text: str, newline: str) -> tuple[str, list[str]]:
    body = text[1:] if text.startswith("\ufeff") else text
    lines = body.split(newline)
    if lines and lines[-1] == "":
        lines = lines[:-1]
    if not lines or not lines[0].lstrip("\ufeff").startswith("WEBVTT"):
        raise ValueError("not WebVTT")
    index = 1
    while index < len(lines) and not _VTT_TIMING.match(lines[index].strip()):
        index += 1
    header = newline.join(lines[:index])
    if header:
        header += newline
    if not header.endswith(newline + newline):
        header += newline
    rest = newline.join(lines[index:])
    chunks = _split_cues(rest, newline) if rest.strip() else []
    return header, chunks


def _parse_srt_chunk(chunk: str, newline: str) -> Cue | None:
    lines = chunk.split(newline)
    if len(lines) < 2:
        return None
    ident = lines[0].strip()
    timing = lines[1]
    if not ident.isdigit() or not _SRT_TIMING.match(timing.strip()):
        return None
    return Cue(ident=ident, timing=timing, text_lines=lines[2:], raw=chunk)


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


def _stage(dest: Path, content: str) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    path = Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as out:
            out.write(content)
    except Exception:
        try:
            os.close(handle)
        except OSError:
            pass
        path.unlink(missing_ok=True)
        raise
    return path


def _get_json(url: str, timeout: int) -> dict:
    request = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Ollama tags response was not an object")
    return payload


def _installed_models(payload: dict) -> set[str]:
    names: set[str] = set()
    models = payload.get("models")
    if not isinstance(models, list):
        return names
    for item in models:
        if not isinstance(item, dict):
            continue
        for key in ("name", "model"):
            value = item.get(key)
            if isinstance(value, str) and value:
                names.add(value)
    return names
