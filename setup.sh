#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if command -v uv >/dev/null 2>&1; then
  uv sync --locked
else
  PYTHON="${PYTHON:-python3}"
  if ! "$PYTHON" -m pip --version >/dev/null 2>&1; then
    echo "setup: Python with pip is required to bootstrap pinned uv 0.11.26" >&2
    exit 2
  fi
  TOOL_DIR="$ROOT/.tools"
  mkdir -p "$TOOL_DIR"
  if ! PYTHONPATH="$TOOL_DIR" "$PYTHON" -m uv --version 2>/dev/null \
    | grep -q '^uv 0\.11\.26 '; then
    "$PYTHON" -m pip install --disable-pip-version-check --upgrade \
      --target "$TOOL_DIR" "uv==0.11.26"
  fi
  PYTHONPATH="$TOOL_DIR${PYTHONPATH:+:$PYTHONPATH}" \
    "$PYTHON" -m uv sync --locked --python "$PYTHON"
fi
echo "sist2-script-presidio setup complete"
