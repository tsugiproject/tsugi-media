"""Draft a title, description, and tags from a caption transcript.

Reads captions/<same-path>.txt, which `tv captions` writes next to the WebVTT.
llama.cpp (`llama-cli --single-turn`) writes the words from a local GGUF file.
A blank title and description are filled in. If either is already set, those
stay put and the draft is stored as `title_ai` and `description_ai`.
A blank tags field is filled. Tags that are already set stay put, and the
draft is stored as `tags_ai`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from tvutil.catalog import Folder, as_int, caption_rel, entry_map, text_of, title_clock, videos_in

DEFAULT_PREDICT = os.environ.get("LLAMA_PREDICT", "512")
DEFAULT_CTX = os.environ.get("LLAMA_CTX", "8192")

_CLOCK = re.compile(r"\s*\((?:\d+:)+\d+\)\s*$")
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_BRACKETS = re.compile(r"<[^>\n]*>")


def transcript_rel(video_rel: str) -> str:
    return str(Path(caption_rel(video_rel)).with_suffix(".txt"))


def plan(folder: Folder, *, only: list[str], force: bool) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    wanted = set(only)
    names = list(folder.entries) if folder.entries else videos_in(folder.path)
    for rel in names:
        if wanted and rel not in wanted:
            continue
        if _unsafe_entry(folder, rel):
            rows.append((rel, "skip  not an entry"))
            continue
        transcript = folder.path / transcript_rel(rel)
        if not transcript.is_file():
            rows.append((rel, f"missing {transcript_rel(rel)}"))
            continue
        entry = entry_map(folder.entries[rel], rel)
        if drafts_complete(entry) and not force:
            rows.append((rel, "have drafts"))
            continue
        rows.append((rel, f"draft from {transcript_rel(rel)}"))
    return rows


def describe(
    folder: Folder,
    *,
    only: list[str],
    force: bool,
    model: str | None,
    timeout: int,
) -> tuple[int, int]:
    """Run llama-cli and store the draft on each selected entry.

    Returns ``(failures, written)``.
    """
    binary = find_llama()
    chosen = resolve_model(model)
    print(f"llama: {binary}")
    print(f"model: {chosen}")
    hint = text_of(folder.doc.get("course_hint"))
    failures = 0
    wrote = 0
    for rel, state in plan(folder, only=only, force=force):
        if not state.startswith("draft "):
            print(f"skip  {rel}  {state}")
            if state.startswith("missing"):
                failures += 1
            continue
        transcript = (folder.path / transcript_rel(rel)).read_text(encoding="utf-8").strip()
        if not transcript:
            print(f"skip  {rel}  empty transcript")
            failures += 1
            continue
        print(f"run   {rel}")
        try:
            raw = llama_complete(binary, chosen, prompt_for(hint, transcript), timeout)
            title, description, tags = parse_draft(raw)
        except SystemExit as exc:
            print(f"fail  {rel}  {exc}")
            failures += 1
            continue
        entry = entry_map(folder.entries[rel], rel)
        placed = assign_draft(entry, title, description)
        tag_field = assign_tags(entry, tags, text_of(folder.doc.get("extra_tags")))
        folder.entries[rel] = entry
        wrote += 1
        print(f"      {placed}  {entry[placed]}")
        if tag_field:
            print(f"      {tag_field}  {entry[tag_field]}")
    if wrote == 0 and failures == 0:
        print("Nothing to draft.")
    return failures, wrote


def catalog_blank(entry: dict) -> bool:
    return text_of(entry.get("title")) == "" and text_of(entry.get("description")) == ""


def drafts_complete(entry: dict) -> bool:
    """True when another run would not fill a blank title, description, or tags."""
    if catalog_blank(entry):
        return False
    if not text_of(entry.get("title_ai")) or not text_of(entry.get("description_ai")):
        return False
    return text_of(entry.get("tags")) != "" or text_of(entry.get("tags_ai")) != ""


def assign_draft(entry: dict, title: str, description: str) -> str:
    """Store the draft. Returns ``title`` or ``title_ai``, the field that received it."""
    clocked = with_clock(bare_title(title), entry)
    body = description.strip() + "\n"
    if catalog_blank(entry):
        entry["title"] = clocked
        entry["description"] = body
        return "title"
    entry["title_ai"] = clocked
    entry["description_ai"] = body
    return "title_ai"


def assign_tags(entry: dict, tags: str, extra: str = "") -> str | None:
    """Fill a blank tags field, or store a draft in tags_ai.

    Returns the field that was written, or None when the model gave no usable tags.
    Tags already on the entry are left as they are.
    """
    cleaned = merge_tags(clean_tags(tags), extra)
    if not cleaned:
        return None
    if text_of(entry.get("tags")) == "":
        entry["tags"] = cleaned
        return "tags"
    entry["tags_ai"] = cleaned
    return "tags_ai"


def clean_tags(raw: str) -> str:
    """Comma-separated tags. Drops anything shorter than 3 characters."""
    parts: list[str] = []
    seen: set[str] = set()
    for piece in raw.replace("\n", ",").split(","):
        tag = piece.replace("<", "").replace(">", "").replace("`", "")
        tag = re.sub(r"\s+", " ", tag).strip(" ,")
        if len(tag) < 3:
            continue
        key = tag.casefold()
        if key in seen:
            continue
        seen.add(key)
        parts.append(tag)
    return ", ".join(parts)


def merge_tags(tags: str, extra: str) -> str:
    """Append course extra_tags, skipping duplicates."""
    return clean_tags(", ".join(part for part in (tags, extra) if part))


def with_clock(title: str, entry: dict) -> str:
    seconds = as_int(entry.get("duration"))
    if seconds is None:
        return title
    clock = title_clock(seconds)
    if title.endswith(f"({clock})"):
        return title
    return f"{title} ({clock})"


def bare_title(title: str) -> str:
    return _CLOCK.sub("", title).strip()


def prompt_for(hint: str, transcript: str) -> str:
    context = f"\nCourse context: {hint}\n" if hint else "\n"
    return f"""Generate a short title, a one-paragraph description, and tags for this educational video.
Return JSON only, with keys "title", "description", and "tags".
"tags" is a comma-separated list of technical keywords from the transcript.
Each tag is at least 3 characters. Do not use single-letter tags or HTML.
Use only what the transcript supports. Do not invent names, dates, or topics.
{context}
Transcript:
{transcript}
"""


def parse_draft(raw: str) -> tuple[str, str, str]:
    text = strip_fences(raw)
    text = _THINK.sub("", text)
    text = re.sub(r"\[Start thinking\].*?\[End thinking\]", "", text, flags=re.DOTALL).strip()
    parsed = parse_json_draft(text)
    if parsed is not None:
        return parsed
    match = re.search(
        r"TITLE\s*\n(?P<title>.+?)\n+"
        r"(?:TAGS\s*\n(?P<tags>.+?)\n+)?"
        r"DESCRIPTION\s*\n(?P<description>.+)\Z",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if match:
        title = match.group("title").strip()
        description = match.group("description").strip()
        tags = (match.group("tags") or "").strip()
    else:
        parts = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
        if len(parts) < 2:
            raise SystemExit("could not parse a title and description")
        title, description = parts[0], "\n\n".join(parts[1:])
        tags = ""
    title = re.sub(r"^(TITLE|Title)\s*[:\-]\s*", "", title).strip()
    tags = re.sub(r"^(TAGS|Tags)\s*[:\-]\s*", "", tags).strip()
    description = re.sub(r"^(DESCRIPTION|Description)\s*[:\-]\s*", "", description, count=1).strip()
    title = one_line(clean_text(title))
    description = clean_text(description).strip()
    if not title or not description:
        raise SystemExit("the draft title or description was empty")
    return title, description, clean_tags(tags)


def parse_json_draft(text: str) -> tuple[str, str, str] | None:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    title = data.get("title")
    description = data.get("description")
    if not isinstance(title, str) or not isinstance(description, str):
        return None
    title = one_line(clean_text(title))
    description = clean_text(description).strip()
    if not title or not description:
        return None
    return title, description, clean_tags(tags_text(data.get("tags")))


def tags_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return ""


def find_llama() -> str:
    name = os.environ.get("LLAMA") or "llama-cli"
    if Path(name).is_file():
        return str(Path(name))
    found = shutil.which(name)
    if found is None:
        raise SystemExit("llama-cli is not on PATH. brew install llama.cpp")
    return found


def resolve_model(given: str | None) -> Path:
    raw = (given or os.environ.get("LLAMA_MODEL") or "").strip()
    if raw:
        path = Path(raw).expanduser()
        if not path.is_file():
            raise SystemExit(f"Llama model not found: {path}")
        return path
    folder = Path.home() / "models"
    found = sorted(folder.glob("*.gguf")) if folder.is_dir() else []
    if len(found) == 1:
        return found[0]
    if not found:
        raise SystemExit("No GGUF model. Put one in ~/models or set LLAMA_MODEL.")
    names = ", ".join(path.name for path in found)
    raise SystemExit(f"Several GGUF models in ~/models ({names}). Set LLAMA_MODEL.")


def llama_argv(binary: str, model: Path, prompt_file: Path) -> list[str]:
    # -f is the same prompt as -p, without putting the transcript on the command line.
    # --no-display-prompt keeps the prompt out of the text we parse.
    return [
        binary,
        "-m",
        str(model),
        "--single-turn",
        "--simple-io",
        "--reasoning",
        "off",
        "--no-display-prompt",
        "-c",
        DEFAULT_CTX,
        "-n",
        DEFAULT_PREDICT,
        "-f",
        str(prompt_file),
    ]


def llama_complete(binary: str, model: Path, prompt: str, timeout: int) -> str:
    with tempfile.TemporaryDirectory(prefix="tv-llama-") as tmp:
        prompt_file = Path(tmp) / "prompt.txt"
        prompt_file.write_text(prompt, encoding="utf-8")
        command = llama_argv(binary, model, prompt_file)
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise SystemExit(f"llama-cli timed out after {timeout}s") from exc
    if result.returncode != 0:
        tail = "\n".join((result.stderr or "").strip().splitlines()[-12:])
        raise SystemExit(tail or f"llama-cli exited {result.returncode}")
    text = (result.stdout or "").strip()
    if not text:
        err = (result.stderr or "").strip()
        tail = "\n".join(err.splitlines()[-8:])
        raise SystemExit(tail or "llama-cli returned no text")
    return text


def strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text)
    return text.strip()


def clean_text(text: str) -> str:
    text = _BRACKETS.sub("", text)
    text = text.replace("<", "").replace(">", "")
    return text


def one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _unsafe_entry(folder: Folder, rel: str) -> bool:
    raw = folder.entries.get(rel)
    return not isinstance(raw, dict)
