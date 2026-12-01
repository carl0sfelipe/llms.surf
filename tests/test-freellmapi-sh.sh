#!/bin/bash
# test-freellmapi-sh.sh — the FreeLLMAPI sidecar script renders a hardened, pinned compose
# file and refuses bad usage. No Docker needed: only `render`, `--help` and usage paths run.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/bin/freellmapi.sh"
pass=0; fail=0
check() { if eval "$2"; then pass=$((pass + 1)); else fail=$((fail + 1)); echo "FAIL: $1"; fi; }

check "script parses" "bash -n '$SCRIPT'"
check "lock is valid JSON with a sha256 digest" \
  "python3 -c 'import json,re,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if re.fullmatch(r\"sha256:[0-9a-f]{64}\", d[\"digest\"]) else 1)' '$ROOT/core/freellmapi.lock'"

out="$("$SCRIPT" render)"
digest="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["digest"])' "$ROOT/core/freellmapi.lock")"
check "image pinned to the lock digest" "grep -q '@$digest' <<<\"\$out\""
check "no floating :latest tag" "! grep -q ':latest' <<<\"\$out\""
check "published on loopback only" "grep -q '\"127.0.0.1:3001:3001\"' <<<\"\$out\" && ! grep -q '0.0.0.0' <<<\"\$out\""
check "non-root user" "grep -q 'user: \"1000:1000\"' <<<\"\$out\""
check "all capabilities dropped" "grep -q 'cap_drop: \[ALL\]' <<<\"\$out\""
check "no privilege escalation" "grep -q 'no-new-privileges:true' <<<\"\$out\""
check "data volume is external (never silently recreated empty)" "grep -q 'external: true' <<<\"\$out\""
check "custom port honoured" "FREELLMAPI_PORT=3555 '$SCRIPT' render | grep -q '127.0.0.1:3555:3001'"
check "help exits 0" "'$SCRIPT' --help >/dev/null"
"$SCRIPT" bogus >/dev/null 2>&1; rc=$?
check "unknown command exits 2" "[ $rc -eq 2 ]"

echo "pass=$pass fail=$fail"
[ "$fail" -eq 0 ]
