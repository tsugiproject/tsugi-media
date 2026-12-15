#!/usr/bin/env bash
# Idempotent setup for `tv qa`. Re-run it. Creates ~/.tsugi-media/qa-venv
# and installs the Python Playwright package from requirements-qa.txt.
# Does not download Playwright's browser engines. Playback uses the Google
# Chrome already installed on this machine.
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"

if [[ -z "${HOME:-}" ]]; then
    echo "home - HOME is not set" >&2
    exit 1
fi

venv="${HOME}/.tsugi-media/qa-venv"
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

if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)'; then
    problem "python3" "need Python 3.9 or newer on PATH"
    echo "install-qa - ${problems} still need attention" >&2
    exit 1
fi
check "python3"

if [[ ! -x "${venv}/bin/python" ]]; then
    mkdir -p "$(dirname "$venv")"
    python3 -m venv "${venv}"
    fixed "qa-venv" "created ${venv}"
else
    check "qa-venv"
fi

if ! "${venv}/bin/python" -m pip install --disable-pip-version-check -q -r "${repo}/requirements-qa.txt"; then
    problem "playwright" "pip install failed"
elif ! "${venv}/bin/python" -c 'import playwright'; then
    problem "playwright" "import failed in ${venv}"
else
    check "playwright"
fi

chrome=0
if [[ -d "/Applications/Google Chrome.app" ]]; then
    chrome=1
elif [[ -x "/usr/bin/google-chrome" || -x "/usr/bin/google-chrome-stable" ]]; then
    chrome=1
elif command -v google-chrome >/dev/null 2>&1 || command -v google-chrome-stable >/dev/null 2>&1; then
    chrome=1
fi

if [[ "$chrome" -eq 1 ]]; then
    check "chrome"
else
    problem "chrome" "install Google Chrome from https://www.google.com/chrome/ — tv qa does not download Playwright browsers"
fi

if [[ "$problems" -eq 0 ]]; then
    echo "install-qa - ready"
    exit 0
fi
echo "install-qa - ${problems} still need attention" >&2
exit 1
