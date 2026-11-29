#!/usr/bin/env bash
# Pull the free models this machine can actually run - resumably, and with the
# smallest useful download first.
#
#   ./ceo/scripts/pull-models.sh --minimal     # 1 model, ~1.4 GB: the CEO is alive today
#   ./ceo/scripts/pull-models.sh               # the whole tier for this RAM
#   ./ceo/scripts/pull-models.sh --only=reason,fast
#   ./ceo/scripts/pull-models.sh --status      # installed / partial / disk
#   ./ceo/scripts/pull-models.sh --speed-test  # is the line slow, or is it stuck?
#   ./ceo/scripts/pull-models.sh --tier=low --dry-run
#
# A stuck download is almost never Ollama: it is an 8.5 GB pull on a line that
# does 300 KB/s, or a partial blob nobody resumed. Ollama keeps partial blobs and
# resumes them, so re-running the same `ollama pull` continues instead of
# restarting. This script makes that visible and gives you a smaller first step.
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MODE="pull"
TIER="auto"
ONLY=""
DRY=""
RETRIES=3
SPEED=""
MODELS_DIR="${OLLAMA_MODELS:-$HOME/.ollama/models}"

size_of() {
  case "$1" in
    qwen3:0.6b) echo 0.52 ;; qwen3:1.7b) echo 1.36 ;; qwen3:4b) echo 2.50 ;;
    qwen3:8b) echo 5.23 ;; qwen3:14b) echo 9.28 ;;
    qwen2.5-coder:1.5b) echo 0.99 ;; qwen2.5-coder:7b) echo 4.68 ;;
    qwen2.5-coder:14b) echo 8.99 ;; gemma3:4b) echo 3.35 ;; gemma3:12b) echo 8.10 ;;
    nomic-embed-text|nomic-embed-text:latest) echo 0.27 ;; *) echo 3 ;;
  esac
}

for arg in "$@"; do
  case "$arg" in
    --minimal) MODE="minimal" ;;
    --status) MODE="status" ;;
    --speed-test) SPEED="yes" ;;
    --dry-run) DRY="yes" ;;
    --tier=*) TIER="${arg#--tier=}" ;;
    --only=*) ONLY="${arg#--only=}" ;;
    --retries=*) RETRIES="${arg#--retries=}" ;;
    low|mid|high) TIER="$arg" ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg (try --help)"; exit 2 ;;
  esac
done

speed_test() {
  local digest url bytes speed
  echo "measuring the line to registry.ollama.ai (4 MB range request)..."
  digest=$(curl -sS -m 15 "https://registry.ollama.ai/v2/library/qwen3/manifests/1.7b" 2>/dev/null \
    | python3 -c "import json,sys; print(sorted(json.load(sys.stdin)['layers'], key=lambda l: l['size'])[-1]['digest'])" 2>/dev/null)
  if [ -z "${digest:-}" ]; then
    echo "  could not read a manifest - DNS, proxy or firewall is blocking the registry"
    return 1
  fi
  url="https://registry.ollama.ai/v2/library/qwen3/blobs/$digest"
  read -r bytes speed < <(curl -sSL -m 30 -o /dev/null -r 0-4194304 -w '%{size_download} %{speed_download}' "$url" 2>/dev/null)
  if [ "${bytes:-0}" -lt 100000 ]; then
    echo "  STUCK: no meaningful bytes came back. Check proxy/VPN, then retry."
    return 1
  fi
  python3 - "$speed" <<'PY'
import sys
speed = float(sys.argv[1]) / 1e6
print(f"  ~{speed:.1f} MB/s")
for label, gb in (("qwen3:1.7b (minimal)", 1.36), ("low tier, all 5 models", 8.47),
                  ("mid tier, all 5 models", 14.9)):
    seconds = gb * 1000 / max(speed, 0.05)
    print(f"  {label:<26} {gb:>5.2f} GB -> "
          + (f"{seconds/60:.0f} min" if seconds > 90 else f"{seconds:.0f} s"))
PY
}

show_status() {
  echo "models dir   $MODELS_DIR"
  if [ -d "$MODELS_DIR/blobs" ]; then
    echo "on disk      $(du -sh "$MODELS_DIR" 2>/dev/null | cut -f1)"
    local partial
    partial=$(find "$MODELS_DIR/blobs" -name '*-partial*' -type f 2>/dev/null | wc -l)
    if [ "${partial:-0}" -gt 0 ]; then
      echo "partials     $partial unfinished blob(s),"
      echo "             $(find "$MODELS_DIR/blobs" -name '*-partial*' -type f -exec du -ch {} + 2>/dev/null | tail -1 | cut -f1) already downloaded"
      echo "             re-running the same pull RESUMES these - it does not restart"
    else
      echo "partials     none (no half-finished download)"
    fi
    if command -v ollama >/dev/null 2>&1; then
      echo "installed:"
      ollama list 2>/dev/null | sed 's/^/  /' || echo "  (ollama is not answering)"
    fi
  else
    echo "on disk      nothing yet - ollama has never pulled a model here"
  fi
  echo "disk free    $(df -h "$ROOT" 2>/dev/null | awk 'NR==2 {print $4}')"
}

if [ "$MODE" = "status" ]; then
  show_status
  [ -n "$SPEED" ] && speed_test
  exit 0
fi

# --------------------------------------------------------------- what to pull
if [ "$TIER" = "auto" ]; then
  TIER="$(python3 - "$ROOT" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from ceo.router import detect_ram_gb, tier_for
print(tier_for(detect_ram_gb()))
PY
)"
  echo "detected tier: $TIER"
fi

MODELS="$(python3 - "$ROOT" "$TIER" "$MODE" "$ONLY" <<'PY'
import json, sys
root, tier, mode, only = sys.argv[1:5]
config = json.load(open(f"{root}/ceo/config.json", encoding="utf-8"))
table = config["models"][tier]
if mode == "minimal":
    chosen = [table["fast"]]
elif only:
    wanted = {c.strip() for c in only.split(",") if c.strip()}
    unknown = wanted - set(table)
    if unknown:
        sys.exit(f"unknown class(es): {', '.join(sorted(unknown))}")
    chosen = [table[c] for c in table if c in wanted]
else:
    chosen = list(table.values())
print(" ".join(dict.fromkeys(chosen)))
PY
)" || exit 1

TOTAL_GB="0"
for m in $MODELS; do TOTAL_GB=$(python3 -c "print(round($TOTAL_GB + $(size_of "$m"), 2))"); done
FREE_GB=$(df -Pk "$ROOT" 2>/dev/null | awk 'NR==2 {printf "%.1f", $4/1048576}')
echo "pulling:  $MODELS"
echo "download: ~${TOTAL_GB} GB   free: ${FREE_GB:-?} GB"
if [ -n "${FREE_GB:-}" ] && ! python3 -c "import sys; sys.exit(0 if float('$FREE_GB') > float('$TOTAL_GB') + 2 else 1)"; then
  echo "WARNING: not enough free disk for this tier."
  echo "  use --minimal (~1.4 GB), or free space: a full disk looks exactly like a stuck pull."
fi

if [ -n "$DRY" ]; then
  for m in $MODELS; do echo "  would run: ollama pull $m"; done
  exit 0
fi

# ------------------------------------------------------------------- preflight
if ! command -v ollama >/dev/null 2>&1; then
  echo "ollama is not installed yet."
  echo "  Linux/macOS:  curl -fsSL https://ollama.com/install.sh | sh"
  echo "  Windows:      winget install Ollama.Ollama   (or the .exe from ollama.com)"
  exit 1
fi
if ! curl -fsS --max-time 6 "http://127.0.0.1:11434/api/tags" >/dev/null 2>&1; then
  echo "ollama is installed but not answering on 127.0.0.1:11434."
  echo "  start it:  ollama serve     (or open the Ollama app)"
  echo "  if it is running and still silent:"
  echo "    - something else may hold the port:  curl -v http://127.0.0.1:11434/api/tags"
  echo "    - never set OLLAMA_HOST=0.0.0.0 - that exposes an unauthenticated API to the LAN"
  exit 1
fi
if ! curl -fsS --max-time 10 -o /dev/null "https://registry.ollama.ai/v2/" 2>/dev/null; then
  echo "the registry is not reachable (HTTP check failed)."
  echo "  a pull cannot start, and a stopped pull will not resume."
  echo "  try:  curl -v https://registry.ollama.ai/v2/    then check proxy / VPN / DNS"
  exit 1
fi
[ -n "$SPEED" ] && speed_test

# ------------------------------------------------------------------- the pull
FAILED=0
for model in $MODELS; do
  attempt=1
  while [ "$attempt" -le "$RETRIES" ]; do
    echo "--- $model (attempt $attempt/$RETRIES, $(size_of "$model") GB)"
    start=$(date +%s)
    if ollama pull "$model"; then
      echo "    ok in $(( $(date +%s) - start ))s"
      break
    fi
    echo "    failed after $(( $(date +%s) - start ))s"
    if [ "$attempt" -eq "$RETRIES" ]; then
      echo "    giving up on $model - the CEO still runs, it just steps down to the"
      echo "    smaller model. Re-run later: the partial blob is kept and resumed."
      FAILED=$((FAILED + 1))
    else
      sleep $(( attempt * 5 ))
    fi
    attempt=$((attempt + 1))
  done
done

echo
command -v ollama >/dev/null 2>&1 && ollama list 2>/dev/null | sed 's/^/  /'
echo
echo "verify:  python3 -m ceo.cli doctor"
echo "smoke:   python3 -m ceo.cli ask chief_of_staff \"say what you would do today\""
[ "$FAILED" -gt 0 ] && exit 1
exit 0
