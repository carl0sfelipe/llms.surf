#!/bin/bash
# check-pages-parity.sh — what a publish would put live: gh-pages (published) vs site/ of this branch.
# Read-only: it never pushes. Usage: bash bin/check-pages-parity.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

REMOTE_REF="origin/gh-pages"
git rev-parse --verify -q "$REMOTE_REF" >/dev/null || { echo "error: $REMOTE_REF is missing, run git fetch origin" >&2; exit 3; }

PUB_SHA=$(git rev-parse --short "$REMOTE_REF")
BR_SHA=$(git rev-parse --short HEAD)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
git archive "$REMOTE_REF" | tar -x -C "$TMP"

echo "== parity: gh-pages ($PUB_SHA, published) vs branch ($BR_SHA) =="
echo ""
NEW=$(comm -13 <(cd "$TMP" && find . -type f | sort) <(cd site && find . -type f | sort))
GONE=$(comm -23 <(cd "$TMP" && find . -type f | sort) <(cd site && find . -type f | sort))
CHANGED=0
while IFS= read -r f; do
  [ -f "$TMP/$f" ] && [ -f "site/$f" ] && ! cmp -s "$TMP/$f" "site/$f" && { CHANGED=$((CHANGED+1)); echo "  changed: $f"; }
done < <(cd "$TMP" && find . -type f | sort)

echo "new files on the branch (a publish would add them): $(echo "$NEW" | command grep -c . || true)"
echo "$NEW" | command grep . | sed 's/^/  new: /' | head -20 || true
echo "files gone from the branch (a publish would remove them): $(echo "$GONE" | command grep -c . || true)"
echo "$GONE" | command grep . | sed 's/^/  gone: /' | head -20 || true
echo "changed files: $CHANGED"
echo ""
echo "== counts from the tree =="
echo "published:  $(cd "$TMP" && find incidents -name '*.md' 2>/dev/null | wc -l) incident files on gh-pages"
command grep -o 'incidents-mechanisms-[0-9]*' "$TMP/index.html" 2>/dev/null | head -1 | sed 's/^/published:  badge /' || echo "published:  no badge in the index.html of gh-pages"
echo "branch:     $(find "$ROOT/incidents" -name '*.md' ! -name README.md ! -path '*/uso/*' | wc -l) incidents in the tree"
python3 - <<'PY'
import re
t = open('site/app.js').read()
m = re.search(r'stats:\s*\{(.*?)\n\s*\}', t, re.S)
if m:
    for k in ('incidents', 'models', 'suites', 'version'):
        km = re.search(rf"{k}:\s*(\d+|\"[^\"]+\")", m.group(1))
        if km: print(f"branch:     app.js {k} = {km.group(1)}")
PY
echo ""
if [ -f "site/CNAME" ]; then echo "CNAME: present in site/"; else echo "WARNING: site/ has no CNAME. Copying site/ alone takes llms.surf down: keep the CNAME of gh-pages."; fi
if [ "$(printf '%s' "$NEW" | command grep -c . || true)" = "0" ] && [ "$CHANGED" = "0" ] && [ "$(printf '%s' "$GONE" | command grep -c . || true)" = "0" ]; then
  echo "verdict: EQUAL (nothing to publish)"
else
  echo "verdict: DRIFT, a publish would change $CHANGED file(s) (new: $(printf '%s' "$NEW" | command grep -c . || true); gone: $(printf '%s' "$GONE" | command grep -c . || true))"
fi
