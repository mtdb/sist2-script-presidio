#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if command -v uv >/dev/null 2>&1; then
  uv sync --locked
else
  UV_VERSION="0.11.26"
  PYTHON="${PYTHON:-python3}"
  TOOL_DIR="$ROOT/.tools"
  mkdir -p "$TOOL_DIR"
  chmod 700 "$TOOL_DIR"
  UV_BIN="$TOOL_DIR/uv"
  if ! "$UV_BIN" --version 2>/dev/null | grep -q "^uv $UV_VERSION "; then
    case "$(uname -m)" in
      x86_64)
        UV_ARCHIVE="uv-x86_64-unknown-linux-gnu.tar.gz"
        UV_SHA256="6426a73c3837e6e2483ee344cbc00f36394d179afcba6183cb77437e67db4af0"
        ;;
      aarch64 | arm64)
        UV_ARCHIVE="uv-aarch64-unknown-linux-gnu.tar.gz"
        UV_SHA256="befa1a59c91e96eb601b0fd9a97c03dd666f17baba644b2b4db9c59a767e387e"
        ;;
      *)
        echo "setup: pinned uv bootstrap supports x86_64 and aarch64 Linux" >&2
        exit 2
        ;;
    esac
    for tool in curl sha256sum tar; do
      if ! command -v "$tool" >/dev/null 2>&1; then
        echo "setup: $tool is required to bootstrap pinned uv $UV_VERSION" >&2
        exit 2
      fi
    done
    TEMP_DIR="$(mktemp -d "$TOOL_DIR/.uv-install.XXXXXX")"
    trap 'rm -rf "$TEMP_DIR"' EXIT
    curl --fail --location --silent --show-error \
      "https://releases.astral.sh/github/uv/releases/download/$UV_VERSION/$UV_ARCHIVE" \
      --output "$TEMP_DIR/$UV_ARCHIVE"
    printf '%s  %s\n' "$UV_SHA256" "$TEMP_DIR/$UV_ARCHIVE" \
      | sha256sum --check --status
    tar -xzf "$TEMP_DIR/$UV_ARCHIVE" -C "$TEMP_DIR"
    install -m 0755 "$TEMP_DIR/${UV_ARCHIVE%.tar.gz}/uv" "$UV_BIN"
    rm -rf "$TEMP_DIR"
    trap - EXIT
  fi
  "$UV_BIN" sync --locked --python "$PYTHON"
fi
echo "sist2-script-presidio setup complete"
