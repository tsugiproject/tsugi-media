"""Why a caption or describe pass cannot run.

A pass stops when a needed media.env value is missing or a needed command
is not installed. The returned text is the reason.
"""

from __future__ import annotations

import os
from pathlib import Path

from tvutil.captions import require_ffmpeg, whisper_bin, whisper_model
from tvutil.cleanup import ollama_ready, ollama_settings, resolve_prompt_path
from tvutil.describe import find_llama, resolve_model


def reason_text(exc: BaseException) -> str:
    text = str(exc).strip()
    return text or exc.__class__.__name__


def whisper_unavailable() -> str | None:
    """None when Whisper can run. Otherwise why this pass must stop."""
    try:
        whisper_bin()
        require_ffmpeg()
        whisper_model()
    except SystemExit as exc:
        return reason_text(exc)
    return None


def ollama_unconfigured() -> str | None:
    """None when OLLAMA_MODEL is set. Otherwise why the Ollama pass must stop."""
    raw_model = os.environ.get("OLLAMA_MODEL")
    if raw_model is None or raw_model.strip() == "":
        return "OLLAMA_MODEL is unset. Set it in media.env before tv captions ollama."
    raw_url = os.environ.get("OLLAMA_URL")
    if raw_url is not None and raw_url.strip() == "":
        return "OLLAMA_URL is empty. Unset it to use http://localhost:11434, or set a URL in media.env."
    return None


def ollama_unavailable(folder: Path | None = None) -> str | None:
    """None when Ollama cleanup can run. Otherwise why this pass must stop."""
    blocked = ollama_unconfigured()
    if blocked:
        return blocked
    settings = ollama_settings()
    if settings is None:
        return "OLLAMA_MODEL is unset. Set it in media.env before tv captions ollama."
    url, model = settings
    reason = ollama_ready(url, model)
    if reason == "Ollama is not running":
        return f"Ollama is not running at {url}."
    if reason:
        return f"{reason} at {url}."
    prompt = resolve_prompt_path(folder)
    if not prompt.is_file():
        return f"Ollama prompt not found: {prompt}"
    if prompt.read_text(encoding="utf-8").strip() == "":
        return f"Ollama prompt is empty: {prompt}"
    return None


def describe_unavailable(model: str | None = None) -> str | None:
    """None when llama.cpp can draft. Otherwise why this pass must stop."""
    try:
        find_llama()
        resolve_model(model)
    except SystemExit as exc:
        return reason_text(exc)
    return None
