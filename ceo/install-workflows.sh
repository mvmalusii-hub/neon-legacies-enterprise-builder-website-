#!/usr/bin/env bash
# ============================================================
#  Install the CEO test workflow into .github/workflows/
#  ------------------------------------------------------------
#  GitHub only runs workflows from .github/workflows/, and the
#  automation token used while building this layer is not allowed
#  to write that path (the push is rejected with "refusing to allow
#  a GitHub App to create or update workflow ... without `workflows`
#  permission"). Same reason as neon_agents/install-workflows.sh.
#
#      ./ceo/install-workflows.sh            # copy, then show git steps
#      ./ceo/install-workflows.sh --commit   # copy and commit (no push)
#
#  Idempotent: a second run reports "already current".
#  No secrets are needed - the suite uses a stub router and a temporary
#  ledger, so it proves leases, handoffs and approval gates for R0.
# ============================================================
set -u

cd "$(dirname "$0")/.." || exit 1

SRC="ceo/workflows"
DST=".github/workflows"
COMMIT=0
[ "${1:-}" = "--commit" ] && COMMIT=1

[ -d "$SRC" ] || { echo "$SRC not found - run from the repository root" >&2; exit 2; }
mkdir -p "$DST"

changed=0
for file in "$SRC"/*.yml; do
  name=$(basename "$file")
  if [ -f "$DST/$name" ] && cmp -s "$file" "$DST/$name"; then
    echo "  ok      $DST/$name (already current)"
    continue
  fi
  cp "$file" "$DST/$name"
  echo "  copied  $file -> $DST/$name"
  changed=$((changed + 1))
done

echo
if [ "$changed" -eq 0 ]; then
  echo "Nothing to do: the CEO workflow is already installed."
  exit 0
fi

echo "Installed $changed workflow file(s)."
if [ "$COMMIT" -eq 1 ]; then
  git add "$DST"
  git -c user.name="$(git config user.name || echo neon-ceo)" \
      -c user.email="$(git config user.email || echo neon-ceo@localhost)" \
      commit -m "Add CEO tests workflow"
  echo "Committed. Push with: git push"
else
  echo "Next:"
  echo "  git add $DST && git commit -m 'Add CEO tests workflow' && git push"
fi
echo
echo "It needs no secrets. It runs: compile check, 91 unit tests,"
echo "an org-chart consistency check, a security scan and a tick with no model at all."
