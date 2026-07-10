#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ ! -x "$ROOT/venv/bin/python" ]]; then
  echo "venv not found at $ROOT/venv — run: python3 -m venv venv && ./venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi

exec "$ROOT/venv/bin/python" "$ROOT/app.py"
