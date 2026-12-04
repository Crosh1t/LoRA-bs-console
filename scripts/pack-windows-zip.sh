#!/usr/bin/env bash
# Build lora-bs-console-windows.zip (excludes .venv). Default: repo media/.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:-$ROOT/media/lora-bs-console-windows.zip}"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

for f in Start.bat ЗАПУСК.txt README.md user-manual-bs-console.md sai-ps-kngm-overview.md; do
  cp "$ROOT/$f" "$STAGE/"
done
[[ -f "$ROOT/LOCAL-PC-INSTALL.md" ]] && cp "$ROOT/LOCAL-PC-INSTALL.md" "$STAGE/"

copy_tree() {
  local src="$1" dst="$2"
  mkdir -p "$dst"
  shopt -s nullglob dotglob
  for item in "$src"/*; do
    local name="${item##*/}"
    case "$name" in
      .venv|__pycache__|data) continue ;;
    esac
    if [[ -d "$item" ]]; then
      copy_tree "$item" "$dst/$name"
    else
      case "$name" in
        *.pyc) continue ;;
        console.json) [[ "$dst" == *configs ]] && continue ;;
      esac
      cp "$item" "$dst/$name"
    fi
  done
  shopt -u nullglob dotglob
}

copy_tree "$ROOT/bs-console" "$STAGE/bs-console"
[[ -d "$ROOT/lora-messenger" ]] && copy_tree "$ROOT/lora-messenger" "$STAGE/lora-messenger"

TMPZIP="$(mktemp).zip"
( cd "$STAGE" && zip -rq "$TMPZIP" . )
mkdir -p "$(dirname "$OUT")"
mv -f "$TMPZIP" "$OUT"
echo "Wrote $OUT"