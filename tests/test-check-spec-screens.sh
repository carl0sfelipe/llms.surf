#!/usr/bin/env bash
# test-check-spec-screens.sh — a spec that touches a screen has to ask for light and dark.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT; P=0; F=0
ok() { if [ "$2" = "$3" ]; then P=$((P+1)); echo "  PASS: $1"; else F=$((F+1)); echo "  FAIL: $1 (got $2, want $3)"; fi; }
spec() { printf '## Goal\nChange `%s`. Never use declare const. Do not invent numbers.\n%s\n## Verified data\n- one button\n## Verification\ngrep -q button x\n## Oracle\n- command: true\n- expected exit: 0\n' "$1" "$2" > "$TMP/s.md"; bash "$ROOT/bin/check-spec.sh" "$TMP/s.md" > "$TMP/out" 2>&1; echo $?; }
ok "code without a screen passes"            "$(spec bin/a.py '')" 0
ok "a page without the check is refused"     "$(spec panel/a.html '')" 1
ok "and the reason is the dark check alone"  "$(grep -c '^   - ' "$TMP/out") $(grep -c 'modo escuro' "$TMP/out")" "1 1" # english-ok: the gate's own message
ok "a stylesheet too"                        "$(spec panel/a.css '')" 1
ok "a component too"                         "$(spec src/A.tsx '')" 1
ok "asking for light and dark is enough"     "$(spec panel/a.html 'Open it in light and dark at phone size, one picture of each.')" 0
ok "in Portuguese too"                       "$(spec panel/a.html 'Abrir no claro e no modo escuro.')" 0 # english-ok: accepted in both languages
ok "saying it does not apply is enough"      "$(spec panel/a.html 'Dark mode: does not apply, no screen changes.')" 0
ok "a .json file is not a screen"            "$(spec data/a.json '')" 0
echo "PASS=$P FAIL=$F"; [ "$F" = 0 ]
