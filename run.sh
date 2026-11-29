#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$ROOT/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
  echo "run: missing local environment; run $ROOT/setup.sh first" >&2
  exit 2
fi
exec "$PYTHON" -m sist2_script_presidio.cli "$@"
