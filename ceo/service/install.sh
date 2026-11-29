#!/usr/bin/env bash
# Put the CEO under a real supervisor, on whichever machine you are on.
#
#   ./ceo/service/install.sh              # install and start
#   ./ceo/service/install.sh --dry-run    # show what would change
#   ./ceo/service/install.sh --uninstall
#
# Linux:  systemd user unit + a 10-minute catch-up timer
# macOS:  launchd agent with KeepAlive
# Windows: run install-windows.ps1 from PowerShell (this script says how)
set -eu

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DRY=""
UNINSTALL=""
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --uninstall) UNINSTALL=1 ;;
    *) echo "unknown option: $arg"; exit 2 ;;
  esac
done

run() {
  if [ -n "$DRY" ]; then echo "  would run: $*"; else "$@"; fi
}

echo "repo: $ROOT"
python3 -c "import sys; assert sys.version_info >= (3,8)" || {
  echo "python 3.8+ is required"; exit 1; }

case "$(uname -s)" in
  Linux)
    UNIT_DIR="$HOME/.config/systemd/user"
    echo "systemd user units -> $UNIT_DIR"
    if [ -n "$UNINSTALL" ]; then
      run systemctl --user disable --now neon-ceo.service neon-ceo-tick.timer || true
      run rm -f "$UNIT_DIR/neon-ceo.service" "$UNIT_DIR/neon-ceo-tick.service" \
                "$UNIT_DIR/neon-ceo-tick.timer"
      echo "removed"; exit 0
    fi
    run mkdir -p "$UNIT_DIR"
    for unit in neon-ceo.service neon-ceo-tick.service neon-ceo-tick.timer; do
      if [ -n "$DRY" ]; then
        echo "  would install: $UNIT_DIR/$unit"
      else
        sed "s|%h/neon-legacies|$ROOT|g" "$ROOT/ceo/service/$unit" > "$UNIT_DIR/$unit"
      fi
    done
    run systemctl --user daemon-reload
    run systemctl --user enable --now neon-ceo.service
    run systemctl --user enable --now neon-ceo-tick.timer
    echo
    echo "check:      python3 -m ceo.cli status"
    echo "logs:       journalctl --user -u neon-ceo -f"
    echo "survive logout (recommended): sudo loginctl enable-linger ${USER:-$(id -un)}"
    ;;
  Darwin)
    PLIST="$HOME/Library/LaunchAgents/com.neonlegacies.ceo.plist"
    if [ -n "$UNINSTALL" ]; then
      run launchctl unload "$PLIST" || true
      run rm -f "$PLIST"
      echo "removed"; exit 0
    fi
    run mkdir -p "$HOME/Library/LaunchAgents" "$ROOT/ceo/var"
    if [ -z "$DRY" ]; then
      sed "s|REPO_PATH|$ROOT|g" "$ROOT/ceo/service/com.neonlegacies.ceo.plist" > "$PLIST"
    fi
    run launchctl load "$PLIST"
    echo
    echo "check:      python3 -m ceo.cli status"
    echo "logs:       tail -f ceo/var/ceo.log"
    echo "note: macOS sleeps; the tick timer does not exist here, so the daemon"
    echo "      catches up on wake via the ledger's coalescing rule."
    ;;
  *)
    echo "Windows detected. From PowerShell run:"
    echo "  powershell -ExecutionPolicy Bypass -File ceo\\service\\install-windows.ps1"
    ;;
esac
