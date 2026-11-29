#!/usr/bin/env bash
# Local quality gate for the project. Deterministic, local and token-cheap.
set -uo pipefail

ROOT=$(git rev-parse --show-toplevel 2>/dev/null) || {
  echo "quality: not inside a git repository" >&2
  exit 2
}
cd "$ROOT" || exit 2

MODE=fast
BASE=${BASE:-main}
REPORT_DIR="$ROOT/.quality/last"

usage() {
  cat <<'EOF'
Usage: scripts/quality.sh [--fast|--full] [--base REF]

  --fast   Ruff check, Ruff format, mypy and pytest (default).
  --full   Also run Repowise health, security and doc-drift gates
           against REF...HEAD, plus an informational change-risk score.

Environment:
  BASE     Base revision for --full (default: main).
EOF
}

while (($#)); do
  case $1 in
    --fast) MODE=fast ;;
    --full) MODE=full ;;
    --base)
      shift
      BASE=${1:?--base needs a revision}
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      echo "quality: unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

mkdir -p "$REPORT_DIR"

failures=0
checks=0
started=$(date +%s)

record_ok() {
  checks=$((checks + 1))
  printf 'ok   %-14s\n' "$1"
}

record_fail() {
  checks=$((checks + 1))
  failures=$((failures + 1))
  printf 'FAIL %-14s\n' "$1"
}

run_text() {
  local name=$1
  shift
  local log="$REPORT_DIR/$name.log"
  if "$@" >"$log" 2>&1; then
    record_ok "$name"
  else
    record_fail "$name"
    sed -n '1,6p' "$log" | sed 's/^/     /'
    printf '     full output: %s\n' "${log#"$ROOT"/}"
  fi
}

summarize_json() {
  python3 - "$1" "$2" <<'PY'
import json
import sys

name, path = sys.argv[1], sys.argv[2]
try:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
except (OSError, json.JSONDecodeError):
    print("     no JSON report")
    raise SystemExit(0)

if name == "health":
    gate = data.get("gate", {})
    print(
        "     failing={} warnings={}".format(
            gate.get("failing_count", 0), gate.get("warning_count", 0)
        )
    )
    rows = gate.get("failing", [])
elif name == "security":
    gate = data.get("gate", {})
    print(f"     failing={gate.get('failing_count', 0)}")
    rows = gate.get("failing", [])
elif name == "doc-drift":
    print(f"     findings={data.get('total', 0)}")
    rows = data.get("findings", [])
elif name == "risk":
    print(
        "     score={} percentile={} band={}".format(
            data.get("score", "?"),
            data.get("risk_percentile", "?"),
            data.get("fallback_band", "?"),
        )
    )
    rows = []
else:
    rows = []

for row in rows[:5]:
    file = row.get("file_path") or row.get("file") or row.get("path") or "?"
    line = row.get("line_number") or row.get("line")
    where = f"{file}:{line}" if line else file
    message = (
        row.get("message")
        or row.get("kind")
        or row.get("reason")
        or row.get("rule")
        or ""
    )
    print(f"     - {where} {message}".rstrip()[:180])
if len(rows) > 5:
    print(f"     - ... {len(rows) - 5} more")
PY
}

run_json() {
  local name=$1
  shift
  local json="$REPORT_DIR/$name.json"
  local log="$REPORT_DIR/$name.log"
  if "$@" >"$json" 2>"$log"; then
    record_ok "$name"
  else
    record_fail "$name"
    summarize_json "$name" "$json"
    printf '     full report: %s\n' "${json#"$ROOT"/}"
  fi
}

printf 'quality: mode=%s\n' "$MODE"

run_text ruff-check uv run ruff check .
run_text ruff-format uv run ruff format --check .
run_text mypy uv run mypy
run_text pytest uv run pytest

if [[ $MODE == full ]]; then
  if ! git rev-parse --verify --quiet "$BASE^{commit}" >/dev/null; then
    printf 'FAIL %-14s unknown base %s\n' "base" "$BASE"
    exit 2
  fi
  base_sha=$(git merge-base "$BASE" HEAD) || {
    printf 'FAIL %-14s no merge base with %s\n' "base" "$BASE"
    exit 2
  }
  if [[ -n $(git status --porcelain) ]]; then
    printf 'FAIL %-14s commit all changes before the full gate\n' "worktree"
    exit 2
  fi
  if [[ $base_sha == $(git rev-parse HEAD) ]]; then
    printf 'FAIL %-14s no commits ahead of %s; diff gates cannot run\n' "base" "$BASE"
    exit 2
  else
    run_json health repowise health check "$BASE...HEAD" --fail-on introduced --fail-at high --format json
    run_json security repowise security check "$BASE...HEAD" --fail-on high --format json
    risk_target=("$BASE...HEAD")
  fi
  run_json doc-drift repowise doc-drift --check --since "$BASE" --format json

  risk_json="$REPORT_DIR/risk.json"
  if repowise risk "${risk_target[@]}" --format json >"$risk_json" 2>"$REPORT_DIR/risk.log"; then
    printf 'info %-14s\n' "risk"
    summarize_json risk "$risk_json"
  else
    printf 'info %-14s unavailable\n' "risk"
  fi
fi

elapsed=$(($(date +%s) - started))
if ((failures == 0)); then
  printf 'quality: PASS (%d checks, %ds)\n' "$checks" "$elapsed"
  exit 0
fi

printf 'quality: FAIL (%d of %d checks, %ds)\n' "$failures" "$checks" "$elapsed"
exit 1
