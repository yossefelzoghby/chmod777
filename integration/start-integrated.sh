#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
VENV="$HOME/.local/share/chmod777-live-vnc/venv"
if [ ! -x "$VENV/bin/python" ]; then
  python3 -m venv "$VENV"
fi
if ! "$VENV/bin/python" -c 'import aiohttp' 2>/dev/null; then
  "$VENV/bin/python" -m pip install 'aiohttp>=3.11,<4'
fi
exec "$VENV/bin/python" -u -m integration.local_cloud
