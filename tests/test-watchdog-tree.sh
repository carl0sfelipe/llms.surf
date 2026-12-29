#!/bin/bash
# tests/test-watchdog-tree.sh — when the watchdog stops a run, the model process stops too.
# The runner starts the model in its own process group, so killing the wrapper's group left the
# model alive, still spending quota and still writing to the tree (seen on 2026-12-23 with GLM 5.4).
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d /tmp/llms-surf-watchdog.XXXXXX)"
cleanup() { [ -s "$TMP/model.pid" ] && kill -9 "$(cat "$TMP/model.pid")" 2>/dev/null; rm -rf "$TMP"; }
trap cleanup EXIT
mkdir -p "$TMP/bin" "$TMP/work"
git -C "$TMP/work" init -q
printf '#!/bin/bash\necho $$ > "%s/model.pid"\nexec sleep 120\n' "$TMP" > "$TMP/bin/opencode"
chmod +x "$TMP/bin/opencode"
printf '# Task\n' > "$TMP/spec.md"
printf '{"models":[{"id":"fake/model","provider":"fake","cli_hints":{"opencode":"fake/model"},"fallback":[]}]}\n' > "$TMP/registry.json"
( cd "$TMP/work" && env PATH="$TMP/bin:$PATH" OPENCODE_BIN="$TMP/bin/opencode" DISPATCH_RESUME=1 \
    DISPATCH_RUNNER="$ROOT/adapters/opencode/runner.sh" CAPABILITIES_FILE="$ROOT/adapters/opencode/capabilities.env" \
    LOG_DIR="$TMP/logs" PID_DIR="$TMP/pids" LEDGER_DIR="$TMP/ledger" MODEL_REGISTRY="$TMP/registry.json" ORACFIT_WORKDIR="$TMP/work" \
    DISPATCH_SILENT_LIMIT=10 bash "$ROOT/bin/dispatch.sh" fake/model "$TMP/spec.md" tree ) > "$TMP/out" 2>&1
for _ in $(seq 20); do [ -s "$TMP/model.pid" ] && break; sleep 0.5; done
[ -s "$TMP/model.pid" ] || { echo "FAIL: the fake model never started"; cat "$TMP/out" "$TMP"/logs/* 2>/dev/null; exit 1; }
for _ in $(seq 40); do grep -q WATCHDOG "$TMP"/logs/*.log && break; sleep 1; done
grep -q WATCHDOG "$TMP"/logs/*.log || { echo "FAIL: the watchdog did not act"; exit 1; }
sleep 2
if kill -0 "$(cat "$TMP/model.pid")" 2>/dev/null; then echo "FAIL: the model is still running after the watchdog"; exit 1; fi
echo "PASS: the watchdog stops the model, not only its wrapper"
