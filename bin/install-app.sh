#!/usr/bin/env bash
# Create .venv in this repo and install PySide6 for the desktop app.
# Re-run it. An existing environment is reused.
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"
venv="${repo}/.venv"

if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)'; then
    echo "python3 - need Python 3.9 or newer on PATH" >&2
    exit 1
fi

if [[ ! -x "${venv}/bin/python" ]]; then
    python3 -m venv "${venv}"
    echo "venv - created ${venv}"
else
    echo "venv - check"
fi

"${venv}/bin/python" -m pip install --disable-pip-version-check -q -r "${repo}/requirements-app.txt"
"${venv}/bin/python" -c 'import PySide6; print("PySide6", PySide6.__version__)'
echo "install-app - ready"
echo "Launch with: ${repo}/bin/tv-media"
echo "         or: ${venv}/bin/python -m tvapp"
