"""Local caption preview: inventory sources and build the player page.

The page follows the Tsugi Video watch layout: a ``video#video`` element,
WebVTT tracks, and the same player chrome. Local files are served as
progressive video instead of HLS.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from tvutil.captions import caption_end_seconds, video_seconds
from tvutil.catalog import Folder, text_of
from tvutil.cleanup import parse_srt, parse_vtt
from tvutil.collection import caption_duration_matches
from tvutil.sources import (
    SOURCE_NAMES,
    caption_file_ok,
    published_stem,
    source_stem,
    video_stem,
)

# Production captions first, then the source folders in a research-friendly order.
PREVIEW_SOURCES = ("production",) + SOURCE_NAMES
SOURCE_LABELS = {
    "production": "Captions",
    "whisper": "Raw Whisper",
    "ollama": "Ollama",
    "rev": "Rev",
    "kaltura": "Kaltura",
}
STALE_LABELS = {
    "production": "Captions out of date",
    "whisper": "Raw whisper out of date",
    "ollama": "Ollama out of date",
    "rev": "Rev out of date",
    "kaltura": "Kaltura out of date",
}
VIDEO_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".mpg": "video/mpeg",
    ".mpeg": "video/mpeg",
}


@dataclass(frozen=True)
class CaptionChoice:
    """One caption file that preview found for this video."""

    source: str
    label: str
    path: Path
    caption_seconds: float | None
    valid: bool
    stale_label: str


@dataclass(frozen=True)
class PreviewInventory:
    """What Preview can show for one video."""

    rel: str
    video: Path
    title: str
    description: str
    video_seconds: int | None
    choices: tuple[CaptionChoice, ...]

    @property
    def valid(self) -> tuple[CaptionChoice, ...]:
        return tuple(choice for choice in self.choices if choice.valid)

    @property
    def stale(self) -> tuple[CaptionChoice, ...]:
        return tuple(choice for choice in self.choices if not choice.valid)

    @property
    def default_source(self) -> str:
        if self.valid:
            return self.valid[0].source
        return ""


def preview_caption_file(stem: Path) -> Path | None:
    """Prefer WebVTT, then SRT, for browser playback."""
    invalid: Path | None = None
    for suffix in (".vtt", ".srt"):
        path = stem.with_suffix(suffix)
        if not path.is_file():
            continue
        if caption_file_ok(path):
            return path
        invalid = path
    return invalid


def caption_stem(root: Path, source: str, rel: str) -> Path:
    if source == "production":
        return published_stem(root, rel)
    return source_stem(root, source, rel)


def inventory_preview(folder: Folder, rel: str) -> PreviewInventory:
    """Find caption files and mark each one current or out of date."""
    video = folder.path / rel
    entry = folder.entries.get(rel) if isinstance(folder.entries, dict) else None
    title = rel
    description = ""
    if isinstance(entry, dict):
        stored_title = text_of(entry.get("title"))
        if stored_title:
            title = stored_title
        description = text_of(entry.get("description"))
    duration = video_seconds(folder, rel)
    choices: list[CaptionChoice] = []
    for source in PREVIEW_SOURCES:
        path = preview_caption_file(caption_stem(folder.path, source, rel))
        if path is None:
            continue
        caption_s = caption_end_seconds(path) if caption_file_ok(path) else None
        valid = caption_file_ok(path) and (
            duration is None or caption_duration_matches(duration, caption_s)
        )
        choices.append(
            CaptionChoice(
                source=source,
                label=SOURCE_LABELS[source],
                path=path,
                caption_seconds=caption_s,
                valid=valid,
                stale_label=STALE_LABELS[source],
            )
        )
    return PreviewInventory(
        rel=rel,
        video=video,
        title=title,
        description=description,
        video_seconds=duration,
        choices=tuple(choices),
    )


def caption_as_vtt(path: Path) -> str:
    """Return WebVTT text for a published or source caption file."""
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".vtt":
        if text.lstrip("\ufeff").startswith("WEBVTT"):
            return text if text.endswith("\n") else text + "\n"
        parse_vtt(text)
        return text
    cues = parse_srt(text)
    blocks = ["WEBVTT"]
    for cue in cues:
        timing = cue.timing.replace(",", ".")
        spoken = "\n".join(cue.text_lines).strip() or cue.flat
        blocks.append(f"{timing}\n{spoken}")
    return "\n\n".join(blocks) + "\n"


def video_type(path: Path) -> str:
    return VIDEO_TYPES.get(path.suffix.lower(), "video/mp4")


def media_url(rel: str) -> str:
    return "/media/" + quote(rel, safe="/")


def caption_url(source: str, rel: str) -> str:
    return "/captions/" + quote(source, safe="") + "/" + quote(video_stem(rel), safe="/") + ".vtt"


def preview_url(rel: str, source: str = "") -> str:
    path = "/preview/" + quote(rel, safe="/")
    if source:
        return path + "?source=" + quote(source, safe="")
    return path


def preview_html(inventory: PreviewInventory, *, source: str = "") -> str:
    """Watch-page HTML for one local video, with a caption-source chooser."""
    chosen = source if any(choice.source == source and choice.valid for choice in inventory.valid) else inventory.default_source
    chosen_choice = next((choice for choice in inventory.valid if choice.source == chosen), None)
    title = html.escape(inventory.title)
    description = html.escape(inventory.description)
    video_src = html.escape(media_url(inventory.rel), quote=True)
    video_mime = html.escape(video_type(inventory.video), quote=True)
    track = ""
    if chosen_choice is not None:
        track_src = html.escape(caption_url(chosen_choice.source, inventory.rel), quote=True)
        track_label = html.escape(chosen_choice.label, quote=True)
        track = (
            f'        <track kind="captions" src="{track_src}" srclang="en" '
            f'label="{track_label}" default>\n'
        )
    chooser = _chooser_html(inventory, chosen)
    info_captions = ""
    if chosen_choice is not None:
        links = []
        for choice in inventory.valid:
            href = html.escape(caption_url(choice.source, inventory.rel), quote=True)
            links.append(f'<a href="{href}">{html.escape(choice.label)}</a>')
        info_captions = '            <p class="player-captions">Captions: ' + " ".join(links) + "</p>\n"
    description_html = ""
    if inventory.description:
        description_html = f'            <p class="player-description">{description}</p>\n'
    return f"""<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{title}</title>
    <link rel="stylesheet" href="/assets/style.css">
</head>
<body class="player-page">
<div class="player-wrap">
{chooser}    <div class="video-stage">
    <video id="video" controls playsinline preload="metadata">
        <source src="{video_src}" type="{video_mime}">
{track}    </video>
    </div>
    <div class="player-info">
        <h1>{title}</h1>
{description_html}{info_captions}    </div>
    <div id="play-error" class="muted"></div>
</div>
<script src="/assets/preview.js"></script>
</body>
</html>
"""


def _chooser_html(inventory: PreviewInventory, chosen: str) -> str:
    stale = inventory.stale
    valid = inventory.valid
    if not stale and not valid:
        return ""
    parts = ['    <div class="preview-chooser">\n']
    if stale:
        notes = ", ".join(html.escape(choice.stale_label) for choice in stale)
        parts.append(f'        <p class="preview-stale">{notes}</p>\n')
    if valid:
        parts.append('        <fieldset class="preview-sources">\n')
        parts.append("            <legend>Preview captions</legend>\n")
        none_checked = " checked" if chosen == "" else ""
        parts.append(
            '            <label><input type="radio" name="caption-source" value=""'
            f"{none_checked}> None</label>\n"
        )
        for choice in valid:
            checked = " checked" if choice.source == chosen else ""
            value = html.escape(choice.source, quote=True)
            url = html.escape(caption_url(choice.source, inventory.rel), quote=True)
            label = html.escape(choice.label)
            parts.append(
                f'            <label><input type="radio" name="caption-source" value="{value}" '
                f'data-src="{url}"{checked}> {label}</label>\n'
            )
        parts.append("        </fieldset>\n")
    elif stale:
        parts.append('        <p class="muted">No current captions. Generate Captions writes raw Whisper.</p>\n')
    parts.append("    </div>\n")
    return "".join(parts)


def safe_collection_path(root: Path, rel: str) -> Path | None:
    """Resolve ``rel`` under ``root``. Reject empty, absolute, or escaped paths."""
    if not rel or rel.startswith("/") or "\\" in rel:
        return None
    parts = Path(rel).parts
    if any(part in ("", ".", "..") for part in parts):
        return None
    path = (root / rel).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError:
        return None
    return path
