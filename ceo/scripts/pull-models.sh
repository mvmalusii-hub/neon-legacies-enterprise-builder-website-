#!/usr/bin/env bash
# Pull the free models this machine can actually run.
#
#   ./ceo/scripts/pull-models.sh            # auto-detect from RAM
#   ./ceo/scripts/pull-models.sh low        # force a tier
#   ./ceo/scripts/pull-models.sh mid --dry-run
#
# Nothing here needs an account. If a tag has been retired upstream, `ollama pull`
# says so and this script keeps going - one missing model is never fatal, because
# the router falls back to the smaller local model and then to the offline stub.
set -u

TIER="${1:-auto}"
DRY_RUN=""
for arg in "$@"; do
  [ "$arg" = "--dry-run" ] && DRY_RUN="yes"
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

if ! command -v ollama >/dev/null 2>&1; then
  echo "ollama is not installed yet."
  echo "  Linux/macOS:  curl -fsSL https://ollama.com/install.sh | sh"
  echo "  Windows:      winget install Ollama.Ollama"
  exit 1
fi

if ! curl -fsS --max-time 5 "http://127.0.0.1:11434/api/tags" >/dev/null 2>&1; then
  echo "ollama is installed but not answering on 127.0.0.1:11434."
  echo "  start it:  ollama serve   (or open the Ollama app)"
  exit 1
fi

if [ "$TIER" = "auto" ]; then
  RAM_GB="$(python3 - "$ROOT" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from ceo.router import detect_ram_gb, tier_for
print(tier_for(detect_ram_gb()))
PY
)"
  TIER="$RAM_GB"
  echo "detected tier: $TIER"
fi

MODELS="$(python3 - "$ROOT" "$TIER" <<'PY'
import json, sys
root, tier = sys.argv[1], sys.argv[2]
config = json.load(open(f"{root}/ceo/config.json", encoding="utf-8"))
seen = []
for model in config["models"][tier].values():
    if model not in seen:
        seen.append(model)
print(" ".join(seen))
PY
)"

if [ -z "$MODELS" ]; then
  echo "unknown tier '$TIER' - use low, mid or high"
  exit 1
fi

echo "pulling: $MODELS"
for model in $MODELS; do
  if [ -n "$DRY_RUN" ]; then
    echo "  would run: ollama pull $model"
    continue
  fi
  echo "--- $model"
  if ! ollama pull "$model"; then
    echo "    failed: $model (continuing - the router will fall back)"
  fi
done

echo
echo "verify with:  python3 -m ceo.cli doctor"
