"""Draft a title, description, and tags from a caption transcript.

Reads captions/<same-path>.txt, whatever is currently published there.
`tv describe --apply` runs this draft. `tv all --apply` can run it after captions.
llama.cpp (`llama-cli --single-turn`) writes the words from a local GGUF file.
A blank title, description, and tags are filled in. The filename title
written when a video is first added counts as a blank title. That first
AI draft is copied into the empty catalog fields once. After those fields
have real words, later drafts leave them alone and the new draft is stored
as `title_ai`, `description_ai`, and `tags_ai`. After a successful draft,
`ai_caption_sha256` records the transcript that was used. A later run
drafts again when that hash no longer matches `captions/<same-path>.txt`.
A finished draft with no stored hash is adopted: the current hash is
written, and a blank title or description is filled from that draft.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from tvutil.catalog import (
    Folder,
    as_int,
    caption_rel,
    entry_map,
    file_sha256,
    save_progress,
    format_elapsed,
    text_of,
    title_clock,
    videos_in,
)

AI_CAPTION_SHA = "ai_caption_sha256"

DEFAULT_PREDICT = os.environ.get("LLAMA_PREDICT", "512")
# Qwen3-4B is trained to 40,960 tokens. 8,192 was cutting off long lectures.
DEFAULT_CTX = os.environ.get("LLAMA_CTX", "32768")
_OVERFLOW = re.compile(
    r"request \((\d+) tokens\) exceeds the available context size \((\d+) tokens\)"
)

_CLOCK = re.compile(r"\s*\((?:\d+:)+\d+\)\s*$")
_LEADING_DIGITS = re.compile(r"^(\d{2,3})(?:\D|$)")
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_BRACKETS = re.compile(r"<[^>\n]*>")


def transcript_rel(video_rel: str) -> str:
    return str(Path(caption_rel(video_rel)).with_suffix(".txt"))


def caption_hash_stale(folder: Folder, rel: str, entry: dict) -> bool:
    """True when a stored AI caption hash no longer matches the transcript."""
    transcript = folder.path / transcript_rel(rel)
    stored = text_of(entry.get(AI_CAPTION_SHA)).lower()
    if not transcript.is_file() or not stored:
        return False
    return stored != file_sha256(transcript)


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
        if force or not drafts_complete(entry):
            rows.append((rel, f"draft from {transcript_rel(rel)}"))
            continue
        stored = text_of(entry.get(AI_CAPTION_SHA)).lower()
        current = file_sha256(transcript)
        if not stored:
            rows.append((rel, "adopt hash"))
            continue
        if stored != current:
            rows.append((rel, f"draft from {transcript_rel(rel)}  caption hash changed"))
            continue
        adopted = adopt_catalog_state(rel, entry)
        if adopted:
            rows.append((rel, adopted))
            continue
        rows.append((rel, "have drafts"))
    return rows


def describe(
    folder: Folder,
    *,
    only: list[str],
    force: bool,
    model: str | None,
    timeout: int,
) -> tuple[int, int]:
    """Adopt a caption hash, or run llama-cli and store the draft.

    Returns ``(failures, written)``. A finished draft with no stored hash is
    adopted without llama-cli. A hash that no longer matches the transcript
    is drafted again.
    """
    rows = plan(folder, only=only, force=force)
    need_llama = any(state.startswith("draft ") for _rel, state in rows)
    binary = ""
    chosen = Path()
    if need_llama:
        binary = find_llama()
        chosen = resolve_model(model)
        print(f"llama: {binary}")
        print(f"model: {chosen}")
    hint = text_of(folder.doc.get("course_hint"))
    failures = 0
    wrote = 0
    for rel, state in rows:
        transcript_path = folder.path / transcript_rel(rel)
        if state == "adopt hash":
            entry = entry_map(folder.entries[rel], rel)
            entry[AI_CAPTION_SHA] = file_sha256(transcript_path)
            took = take_ai_catalog(rel, entry)
            folder.entries[rel] = entry
            wrote += 1
            save_progress(folder)
            print(f"adopt  {rel}  {AI_CAPTION_SHA}")
            print_taken_catalog(entry, took)
            continue
        if state.startswith("adopt ") and state != "adopt hash":
            entry = entry_map(folder.entries[rel], rel)
            took = take_ai_catalog(rel, entry)
            if took:
                folder.entries[rel] = entry
                wrote += 1
                save_progress(folder)
                print(f"adopt  {rel}  {state.removeprefix('adopt ')}")
                print_taken_catalog(entry, took)
            continue
        if not state.startswith("draft "):
            print(f"skip  {rel}  {state}")
            if state.startswith("missing"):
                failures += 1
            continue
        transcript = transcript_path.read_text(encoding="utf-8").strip()
        if not transcript:
            print(f"skip  {rel}  empty transcript")
            failures += 1
            continue
        print(f"run   {rel}")
        started = time.monotonic()
        try:
            raw = draft_from_transcript(binary, chosen, hint, transcript, timeout)
            title, description, tags = parse_draft(raw)
        except SystemExit as exc:
            print(f"fail  {rel}  {exc}")
            print(f"      time  llama.cpp {format_elapsed(time.monotonic() - started)}")
            failures += 1
            continue
        llama_s = time.monotonic() - started
        entry = entry_map(folder.entries[rel], rel)
        placed = assign_draft(
            entry, title, description, prefix=ai_title_prefix(folder, rel), rel=rel
        )
        tag_field = assign_tags(entry, tags, text_of(folder.doc.get("extra_tags")))
        entry[AI_CAPTION_SHA] = file_sha256(transcript_path)
        folder.entries[rel] = entry
        wrote += 1
        save_progress(folder)
        print(f"      {placed}  {entry[placed]}")
        if tag_field:
            print(f"      {tag_field}  {entry[tag_field]}")
        print(f"      time  llama.cpp {format_elapsed(llama_s)}")
    if wrote == 0 and failures == 0:
        print("Nothing to draft.")
    return failures, wrote


def catalog_blank(entry: dict) -> bool:
    return text_of(entry.get("title")) == "" and text_of(entry.get("description")) == ""


def title_unset(rel: str, entry: dict) -> bool:
    """True when title is blank or still the filename title from init."""
    current = text_of(entry.get("title"))
    if not current:
        return True
    if not rel:
        return False
    return bare_title(current) == Path(rel).stem


def description_unset(entry: dict) -> bool:
    """True when description is blank."""
    return text_of(entry.get("description")) == ""


def take_ai_title(rel: str, entry: dict) -> bool:
    """Copy title_ai into title when the catalog title is still unset.

    Returns True when title was written. A later draft leaves a real title
    alone.
    """
    if not title_unset(rel, entry):
        return False
    drafted = text_of(entry.get("title_ai"))
    if not drafted or draft_broken(drafted):
        return False
    entry["title"] = drafted
    return True


def take_ai_description(entry: dict) -> bool:
    """Copy description_ai into description when the catalog description is blank.

    Returns True when description was written. A later draft leaves a real
    description alone.
    """
    if not description_unset(entry):
        return False
    drafted = text_of(entry.get("description_ai"))
    if not drafted or draft_broken(drafted):
        return False
    entry["description"] = drafted + "\n"
    return True


def take_ai_catalog(rel: str, entry: dict) -> list[str]:
    """Fill blank catalog title and description from the stored AI draft."""
    taken: list[str] = []
    if take_ai_title(rel, entry):
        taken.append("title")
    if take_ai_description(entry):
        taken.append("description")
    return taken


def adopt_catalog_state(rel: str, entry: dict) -> str:
    """Plan line when a finished draft can fill a still-blank catalog field."""
    need_title = (
        title_unset(rel, entry)
        and text_of(entry.get("title_ai"))
        and not draft_broken(text_of(entry.get("title_ai")))
    )
    need_description = (
        description_unset(entry)
        and text_of(entry.get("description_ai"))
        and not draft_broken(text_of(entry.get("description_ai")))
    )
    if need_title and need_description:
        return "adopt title and description"
    if need_title:
        return "adopt title"
    if need_description:
        return "adopt description"
    return ""


def print_taken_catalog(entry: dict, taken: list[str]) -> None:
    for field in taken:
        print(f"      {field}  {text_of(entry.get(field))}")


def drafts_complete(entry: dict) -> bool:
    """True when another run would not fill a blank title, description, or tags."""
    if catalog_blank(entry):
        return False
    if drafts_broken(entry):
        return False
    if not text_of(entry.get("title_ai")) or not text_of(entry.get("description_ai")):
        return False
    return text_of(entry.get("tags")) != "" or text_of(entry.get("tags_ai")) != ""


def drafts_broken(entry: dict) -> bool:
    """True when a stored draft is llama-cli wreckage rather than a title or description."""
    return any(
        draft_broken(text_of(entry.get(field)))
        for field in ("title", "title_ai", "description", "description_ai", "tags_ai")
    )


def draft_broken(text: str) -> bool:
    """True when text is a failed llama-cli session, not a catalog draft."""
    if not text:
        return False
    lowered = text.casefold()
    markers = (
        "loading model",
        "available commands:",
        "/exit or ctrl+c",
        "exceeds the available context size",
        "[ prompt:",
        "modalities :",
        "▄▄ ▄▄",
    )
    return any(marker in lowered for marker in markers)


def ai_title_prefix(folder: Folder, rel: str) -> str:
    """Prefix for a drafted title, such as ``DJ 04 01`` or ``DJ 12``.

    The letters are the first two letters of the collection folder name,
    unless ``title_prefix`` is set. A folder or file whose name starts
    with two or three digits keeps those digits. A file that only repeats
    its folder's digits uses its 1-based place in the folder. Anything
    without that prefix uses its 1-based place. A collection with no
    subfolders uses one number: the file's two- or three-digit prefix, or
    its place in the collection.
    """
    code = collection_code(folder)
    numbers = title_numbers(folder, rel)
    return f"{code} {numbers}" if code else numbers


def collection_code(folder: Folder) -> str:
    stored = "".join(ch for ch in text_of(folder.doc.get("title_prefix")) if ch.isalpha())
    letters = stored or "".join(ch for ch in folder.path.name if ch.isalpha())
    return letters[:2].upper()


def title_numbers(folder: Folder, rel: str) -> str:
    rels = _catalog_rels(folder)
    if rel not in rels:
        rels.append(rel)
        rels.sort(key=str.casefold)
    parents = sorted({_entry_folder(item) for item in rels}, key=str.casefold)
    if parents == [""]:
        return _root_number(rels, rel)
    parent = _entry_folder(rel)
    return f"{_folder_number(parents, parent)} {_file_number(rels, rel)}"


def _catalog_rels(folder: Folder) -> list[str]:
    return sorted(
        (item for item in folder.entries if isinstance(folder.entries.get(item), dict)),
        key=str.casefold,
    )


def _folder_number(parents: list[str], parent: str) -> str:
    prefix = _leading_digits(Path(parent).name) if parent else None
    if prefix:
        return prefix
    return f"{1 + parents.index(parent):02d}"


def _file_number(rels: list[str], rel: str) -> str:
    folder_prefix = _leading_digits(Path(_entry_folder(rel)).name)
    prefix = _leading_digits(Path(rel).stem)
    if prefix and prefix != folder_prefix:
        return prefix
    parent = _entry_folder(rel)
    siblings = [item for item in rels if _entry_folder(item) == parent]
    return f"{1 + siblings.index(rel):02d}"


def _root_number(rels: list[str], rel: str) -> str:
    prefix = _leading_digits(Path(rel).stem)
    if prefix:
        return prefix
    return f"{1 + rels.index(rel):02d}"


def _leading_digits(name: str) -> str | None:
    match = _LEADING_DIGITS.match(name)
    if match is None:
        return None
    return match.group(1)


def _entry_folder(rel: str) -> str:
    parent = Path(rel).parent.as_posix()
    return "" if parent == "." else parent


def assign_draft(
    entry: dict, title: str, description: str, *, prefix: str = "", rel: str = ""
) -> str:
    """Store the draft. Returns ``title`` or ``title_ai``, the field that received it."""
    clocked = with_clock(with_prefix(bare_title(title), prefix), entry)
    body = description.strip() + "\n"
    if catalog_blank(entry):
        entry["title"] = clocked
        entry["description"] = body
        return "title"
    entry["title_ai"] = clocked
    entry["description_ai"] = body
    take_ai_description(entry)
    if take_ai_title(rel, entry):
        return "title"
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


def with_prefix(title: str, prefix: str) -> str:
    prefix = prefix.strip()
    if not prefix or title == prefix or title.startswith(prefix + " "):
        return title
    return f"{prefix} {title}"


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


def draft_from_transcript(
    binary: str,
    model: Path,
    hint: str,
    transcript: str,
    timeout: int,
) -> str:
    """Ask llama-cli for a draft. Shorten the transcript if it overflows context."""
    try:
        return llama_complete(binary, model, prompt_for(hint, transcript), timeout)
    except ContextOverflow as exc:
        fitted = fit_transcript(transcript, exc.requested, exc.available)
        if fitted == transcript:
            raise SystemExit(str(exc)) from exc
        print(
            f"      transcript shortened from {exc.requested} tokens "
            f"to fit {exc.available}"
        )
        return llama_complete(binary, model, prompt_for(hint, fitted), timeout)


def fit_transcript(transcript: str, requested: int, available: int) -> str:
    """Keep the start and end of a transcript that does not fit the context.

    ``requested`` is the token count llama-cli reported for the whole prompt.
    Leave room for the reply named by ``-n``.
    """
    predict = int(DEFAULT_PREDICT)
    budget = max(available - predict - 64, 256)
    if requested <= budget or not transcript:
        return transcript
    keep = max(int(len(transcript) * budget / requested), 200)
    if keep >= len(transcript):
        return transcript
    head = keep * 2 // 3
    tail = keep - head
    return transcript[:head].rstrip() + "\n...\n" + transcript[-tail:].lstrip()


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
    if draft_broken(title) or draft_broken(description):
        raise SystemExit("llama-cli returned a broken draft")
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
    if draft_broken(title) or draft_broken(description):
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
        raise SystemExit(f"{name} is not on PATH. Install llama.cpp, or set LLAMA in media.env.")
    return found


def resolve_model(given: str | None) -> Path:
    raw = (given or os.environ.get("LLAMA_CPP_MODEL") or "").strip()
    if raw:
        path = Path(raw).expanduser()
        if not path.is_file():
            raise SystemExit(f"Llama model not found: {path}. Set LLAMA_CPP_MODEL in media.env.")
        return path
    folder = Path.home() / "models"
    found = sorted(folder.glob("*.gguf")) if folder.is_dir() else []
    if len(found) == 1:
        return found[0]
    if not found:
        raise SystemExit("No GGUF model. Put one in ~/models or set LLAMA_CPP_MODEL in media.env.")
    names = ", ".join(path.name for path in found)
    raise SystemExit(f"Several GGUF models in ~/models ({names}). Set LLAMA_CPP_MODEL in media.env.")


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


class ContextOverflow(SystemExit):
    """llama-cli refused a prompt that does not fit ``-c``."""

    def __init__(self, requested: int, available: int) -> None:
        self.requested = requested
        self.available = available
        super().__init__(
            f"request ({requested} tokens) exceeds the available context size ({available} tokens)"
        )


def context_overflow(text: str) -> ContextOverflow | None:
    match = _OVERFLOW.search(text)
    if match is None:
        return None
    return ContextOverflow(int(match.group(1)), int(match.group(2)))


def llama_complete(binary: str, model: Path, prompt: str, timeout: int) -> str:
    with tempfile.TemporaryDirectory(prefix="tv-llama-") as tmp:
        prompt_file = Path(tmp) / "prompt.txt"
        prompt_file.write_text(prompt, encoding="utf-8")
        command = llama_argv(binary, model, prompt_file)
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise SystemExit(f"llama-cli timed out after {timeout}s") from exc
    combined = f"{result.stdout or ''}\n{result.stderr or ''}"
    overflow = context_overflow(combined)
    if overflow is not None:
        raise overflow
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
