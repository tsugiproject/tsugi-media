#!/usr/bin/env bash
# Idempotent macOS setup for tv. Re-run it. Anything already usable is left
# alone: Homebrew formulas, the Whisper and Qwen models in ~/models, and the
# ~/bin/tv and ~/bin/whisper-one links. Python 3.9+ has to already be on PATH.
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "bin/install-macos.sh is for macOS. This machine is $(uname -s)." >&2
    exit 1
fi

problems=0

check() {
    printf '%s - check\n' "$1"
}

fixed() {
    printf '%s - %s\n' "$1" "$2"
}

problem() {
    printf '%s - %s\n' "$1" "$2" >&2
    problems=$((problems + 1))
}

if [[ -x /opt/homebrew/bin/brew ]]; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
elif [[ -x /usr/local/bin/brew ]]; then
    eval "$(/usr/local/bin/brew shellenv)"
fi

if ! command -v brew >/dev/null 2>&1; then
    problem "homebrew" "install it from https://brew.sh and re-run"
    echo "install-macos - ${problems} still need attention" >&2
    exit 1
fi
check "homebrew"

# Install a missing formula only. brew install otherwise updates Homebrew
# and upgrades an outdated formula.
export HOMEBREW_NO_AUTO_UPDATE=1
export HOMEBREW_NO_ENV_HINTS=1
export HOMEBREW_NO_INSTALL_UPGRADE=1
export HOMEBREW_NO_INSTALL_CLEANUP=1
export HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK=1
export HOMEBREW_NO_AUTOREMOVE=1

if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)'; then
    problem "python3" "need Python 3.9 or newer on PATH"
else
    check "python3"
fi

# A formula can provide more than one command. Install it once.
ensure_formula() {
    local formula="$1"
    shift
    local missing=0 cmd
    for cmd in "$@"; do
        if ! command -v "$cmd" >/dev/null 2>&1; then
            missing=1
        fi
    done
    if [[ "$missing" -eq 0 ]]; then
        for cmd in "$@"; do
            check "$cmd"
        done
        return
    fi
    brew install "$formula"
    hash -r
    for cmd in "$@"; do
        if command -v "$cmd" >/dev/null 2>&1; then
            fixed "$cmd" installed
        else
            problem "$cmd" "brew install ${formula} did not put ${cmd} on PATH"
        fi
    done
}

ensure_formula ffmpeg ffmpeg ffprobe
ensure_formula whisper-cpp whisper-cli
ensure_formula llama.cpp llama-cli

# A finished model is at least this large. A shorter file is a partial download.
MIN_MODEL_BYTES=1000000000

# stat follows a symlink only with -L. The Qwen file is often a link into
# the Hugging Face cache, and the link text itself is about 100 bytes.
file_size() {
    stat -L -f%z "$1"
}

download_model() {
    local name="$1" url="$2" dest="$3" size
    mkdir -p "$(dirname "$dest")"
    if [[ -L "$dest" && ! -e "$dest" ]]; then
        problem "$name" "broken symlink ${dest}"
        return
    fi
    if [[ -e "$dest" ]]; then
        size="$(file_size "$dest")"
        if [[ "$size" -ge "$MIN_MODEL_BYTES" ]]; then
            check "$name"
            return
        fi
        if [[ -L "$dest" ]]; then
            problem "$name" "${dest} points at a ${size} byte file"
            return
        fi
    fi
    echo "${name} - downloading"
    if [[ -f "$dest" ]]; then
        curl -fL --retry 3 --retry-delay 2 -C - -o "$dest" "$url"
    else
        curl -fL --retry 3 --retry-delay 2 -o "$dest" "$url"
    fi
    size="$(file_size "$dest")"
    if [[ "$size" -lt "$MIN_MODEL_BYTES" ]]; then
        problem "$name" "download is only ${size} bytes"
        return
    fi
    fixed "$name" downloaded
}

download_model \
    "ggml-medium.bin" \
    "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-medium.bin" \
    "${HOME}/models/ggml-medium.bin"

download_model \
    "Qwen3-4B-Q4_K_M.gguf" \
    "https://huggingface.co/ggml-org/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf" \
    "${HOME}/models/Qwen3-4B-Q4_K_M.gguf"

link_one() {
    local name="$1"
    local dest="${HOME}/bin/${name}" src="${repo}/bin/${name}" current
    mkdir -p "${HOME}/bin"
    if [[ -L "$dest" ]]; then
        current="$(readlink "$dest")"
        if [[ "$current" == "$src" ]]; then
            check "$name"
            return
        fi
    fi
    if [[ -e "$dest" && ! -L "$dest" ]]; then
        problem "$name" "${dest} exists and is not a symlink"
        return
    fi
    ln -sfn "$src" "$dest"
    fixed "$name" "linked ${dest}"
}

link_one tv
link_one whisper-one

if [[ ":${PATH}:" != *":${HOME}/bin:"* ]]; then
    echo "note: ${HOME}/bin is not on PATH. Source a collection media.env, or add it to PATH."
fi

if [[ "$problems" -eq 0 ]]; then
    echo "install-macos - ready"
    exit 0
fi
echo "install-macos - ${problems} still need attention" >&2
exit 1
