"""media.yaml subset that Tsugi Video's scanner accepts.

Indent with spaces. A value is a scalar or a nested map. A multiline value uses
``|``. Tabs, lists, and folded scalars are rejected so a later write cannot
emit a file the PHP parser will refuse.
"""

from __future__ import annotations

import re
from typing import Any

# Leading comments are kept. Comments between entries are not.
Doc = dict[str, Any]

_KEY_LINE = re.compile(r"^( *)(.+?):(.*)$")


class YamlError(ValueError):
    pass


def load_file(path) -> tuple[list[str], Doc]:
    text = path.read_text(encoding="utf-8")
    return loads(text)


def loads(text: str) -> tuple[list[str], Doc]:
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.splitlines()
    preamble: list[str] = []
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped == "" or stripped in ("---", "..."):
            index += 1
            continue
        if stripped.startswith("#"):
            preamble.append(lines[index].rstrip())
            index += 1
            continue
        break
    doc, index = _parse_map(lines, index, 0)
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped == "" or stripped.startswith("#") or stripped in ("---", "..."):
            index += 1
            continue
        raise YamlError(f"line {index + 1}: unexpected content after the document")
    if not isinstance(doc, dict):
        raise YamlError("media.yaml must be a mapping")
    return preamble, doc


def dumps(preamble: list[str], doc: Doc) -> str:
    ordered = _order_document(doc)
    out: list[str] = []
    for line in preamble:
        if "\t" in line:
            raise YamlError("tabs are not allowed in comments")
        out.append(line.rstrip())
    if preamble and ordered:
        out.append("")
    _dump_map(ordered, 0, out)
    text = "\n".join(out)
    if text and not text.endswith("\n"):
        text += "\n"
    return text


def write_file(path, preamble: list[str], doc: Doc) -> None:
    text = dumps(preamble, doc)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _parse_map(lines: list[str], index: int, indent: int) -> tuple[dict[str, Any], int]:
    mapping: dict[str, Any] = {}
    while index < len(lines):
        line = lines[index]
        if line.strip() == "" or line.lstrip().startswith("#") or line.strip() in ("---", "..."):
            index += 1
            continue
        if "\t" in line[: len(line) - len(line.lstrip(" \t"))]:
            raise YamlError(f"line {index + 1}: tabs are not allowed in indentation")
        match = _KEY_LINE.match(line)
        if not match:
            raise YamlError(f"line {index + 1}: expected key: value")
        got = len(match.group(1))
        if got < indent:
            break
        if got > indent:
            raise YamlError(f"line {index + 1}: unexpected indent")
        key = match.group(2).rstrip()
        if key == "" or key.startswith(("'", '"')):
            raise YamlError(f"line {index + 1}: unsupported key {key!r}")
        rest = match.group(3).strip()
        if re.fullmatch(r"\|[-+]?[0-9]?", rest):
            value, index = _parse_block(lines, index + 1, got, rest)
            mapping[key] = value
            continue
        if rest == "":
            nxt = _next_content(lines, index + 1)
            if nxt is not None and nxt[0] > got:
                child, index = _parse_map(lines, index + 1, nxt[0])
                mapping[key] = child
                continue
            mapping[key] = None
            index += 1
            continue
        mapping[key] = _scalar(rest, index + 1)
        index += 1
    return mapping, index


def _parse_block(lines: list[str], index: int, parent_indent: int, marker: str) -> tuple[str, int]:
    chomp = ""
    body = marker[1:]
    if body.startswith(("+", "-")):
        chomp = body[0]
    block: list[str] = []
    block_indent: int | None = None
    while index < len(lines):
        line = lines[index]
        if line.strip() == "":
            block.append("")
            index += 1
            continue
        if line.startswith("\t") or "\t" in line[: len(line) - len(line.lstrip(" \t"))]:
            raise YamlError(f"line {index + 1}: tabs are not allowed in indentation")
        spaces = len(line) - len(line.lstrip(" "))
        if block_indent is None:
            if spaces <= parent_indent:
                break
            block_indent = spaces
        if spaces < block_indent:
            break
        block.append(line[block_indent:])
        index += 1
    value = "\n".join(block)
    if chomp == "+":
        if block:
            value += "\n"
    elif chomp == "-":
        value = value.rstrip("\n")
    else:
        value = value.rstrip("\n")
        if block:
            value += "\n"
    return value, index


def _next_content(lines: list[str], start: int) -> tuple[int, str] | None:
    for index in range(start, len(lines)):
        line = lines[index]
        if line.strip() == "" or line.lstrip().startswith("#"):
            continue
        spaces = len(line) - len(line.lstrip(" "))
        return spaces, line
    return None


def _scalar(value: str, line_no: int) -> Any:
    if re.fullmatch(r"null|Null|NULL|~", value):
        return None
    if re.fullmatch(r"true|True|TRUE", value):
        return True
    if re.fullmatch(r"false|False|FALSE", value):
        return False
    if len(value) >= 2 and value[0] == "'" and value.endswith("'"):
        return value[1:-1].replace("''", "'")
    if len(value) >= 2 and value[0] == '"' and value.endswith('"'):
        return _unescape(value[1:-1])
    if (value.startswith("'") and not value.endswith("'")) or (
        value.startswith('"') and not value.endswith('"')
    ):
        raise YamlError(f"line {line_no}: unterminated quoted value")
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    return value


def _unescape(value: str) -> str:
    def repl(match: re.Match[str]) -> str:
        char = match.group(1)
        return {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}.get(char, char)

    return re.sub(r"\\(.)", repl, value)


def _order_document(doc: Doc) -> Doc:
    ordered: Doc = {}
    for key in (
        "course_hint",
        "whisper_vocabulary",
        "whisper_replacements",
        "captions_replacements",
        "caption_cleanup",
    ):
        if key in doc:
            ordered[key] = doc[key]
    for key, value in doc.items():
        if key in ordered or key == "entries":
            continue
        ordered[key] = value
    if "entries" in doc:
        entries = doc["entries"]
        if entries is None:
            ordered["entries"] = {}
        elif not isinstance(entries, dict):
            raise YamlError("entries must be a mapping")
        else:
            ordered["entries"] = {
                path: _order_entry(entries[path]) for path in sorted_entry_paths(entries)
            }
    return ordered


_ENTRY_FIRST = (
    "logical_key",
    "youtube_id",
    "title",
    "title_ai",
    "tags",
    "tags_ai",
    "size",
    "sha256",
    "md5",
    "duration",
    "duration_text",
    "added_at",
    "container_creation",
    "caption_media_size",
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
    "kaltura_id",
    "kaltura_caption_sha256",
    "kaltura_caption_by",
)


def sorted_entry_paths(entries: dict[str, Any]) -> list[str]:
    """Folder/file order, matching the desktop tree."""
    return sorted(entries, key=lambda path: (str(path).casefold(), str(path)))


def entries_are_sorted(entries: dict[str, Any]) -> bool:
    return list(entries) == sorted_entry_paths(entries)


def _order_entry(entry: Any) -> Any:
    if not isinstance(entry, dict):
        raise YamlError("each media.yaml entry must be a mapping")
    ordered: dict[str, Any] = {}
    for key in _ENTRY_FIRST:
        if key in entry:
            ordered[key] = entry[key]
    for key, value in entry.items():
        if key in ordered or key in ("description_ai", "description"):
            continue
        ordered[key] = value
    for key in ("description_ai", "description"):
        if key in entry:
            ordered[key] = entry[key]
    return ordered


def _dump_map(mapping: dict[str, Any], indent: int, out: list[str]) -> None:
    pad = " " * indent
    for key, value in mapping.items():
        rendered = _format_key(str(key))
        if isinstance(value, dict):
            out.append(f"{pad}{rendered}:")
            _dump_map(value, indent + 2, out)
            continue
        if isinstance(value, str) and "\n" in value:
            out.append(f"{pad}{rendered}: |")
            body = value if value.endswith("\n") else value + "\n"
            for line in body.split("\n")[:-1]:
                if line == "":
                    out.append("")
                else:
                    if "\t" in line:
                        raise YamlError(f"{key} contains a tab; Tsugi Video rejects those")
                    out.append(" " * (indent + 2) + line)
            continue
        out.append(f"{pad}{rendered}: {_format_scalar(value)}")


def _format_key(key: str) -> str:
    if key == "" or _needs_quotes(key):
        return "'" + key.replace("'", "''") + "'"
    return key


def _format_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if not isinstance(value, str):
        raise YamlError(f"cannot write {type(value).__name__} into media.yaml")
    if _needs_quotes(value):
        return "'" + value.replace("'", "''") + "'"
    return value


def _needs_quotes(value: str) -> bool:
    if value == "" or value.strip() != value:
        return True
    if re.search(r"[:#\n\t]", value):
        return True
    if value.lower() in {"null", "~", "true", "false", "yes", "no"}:
        return True
    if re.fullmatch(r"-?\d+(\.\d+)?", value):
        return True
    if value[0] in "'\"|>*&!%@`":
        return True
    return False
