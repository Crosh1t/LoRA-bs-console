#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONPATH="$PWD:$PWD/../lora-messenger${PYTHONPATH:+:$PYTHONPATH}"
if [[ ! -f configs/console.json ]]; then
  cp configs/console.example.json configs/console.json
fi
exec python3 -m bsconsole --config configs/console.json "$@"