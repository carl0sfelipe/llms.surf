#!/bin/bash
# test-auto-mode.sh — the auto mode runs the model and effort the classify phase picked, climbs to a
# stronger arm after a red oracle, moves sideways on an empty quota, and records every judged attempt.
# No network and no model: a fake runner logs what it was asked to run.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
export ORACFIT_QUOTA_CMD=true  # no reading: this machine's own plans must not decide a test
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
FAILURES=0

check() {  # check <label> <expected> <actual>
  if [ "$2" = "$3" ]; then echo "  ok   $1"; else
    echo "  FAIL $1: expected '$2', got '$3'"; FAILURES=$((FAILURES + 1)); fi
}

cat >"$TMP/registry.json" <<'JSON'
{"models": [
  {"id": "claude-haiku-5-5", "tier": "paid", "provider": "anthropic", "cli_hints": {"claude": "h"}},
  {"id": "claude-sonnet-5-6", "tier": "paid", "provider": "anthropic", "cli_hints": {"claude": "s"}},
  {"id": "claude-opus-5-6", "tier": "paid", "provider": "anthropic", "cli_hints": {"claude": "o"}}
]}
JSON

# Fake runner: logs model:effort, exits with the code planned for this call, passes on call $PASS_ON.
cat >"$TMP/runner.sh" <<'SH'
#!/bin/bash
echo "$1:${ORACFIT_EFFORT:-none}" >>"$CALLS"
n="$(wc -l <"$CALLS" | tr -d ' ')"
rc="$(printf '%s' "${PLAN:-}" | cut -d, -f"$n")"
[ "$n" = "${PASS_ON:-0}" ] && mkdir -p "$ORACFIT_WORKDIR/.dispatch" && echo stub_ok >"$ORACFIT_WORKDIR/.dispatch/stub-proof"
exit "${rc:-0}"
SH
chmod +x "$TMP/runner.sh"

spec() {  # spec <title>: the smoke fixture (it passes preflight) under another title
  { printf '# %s\n' "$1"; tail -n +2 "$ROOT/tests/fixtures/oracfit-smoke-normal.md"; } >"$WORK/spec.md"
}

run_auto() {  # run_auto <name> [mode args...]; runs in a fresh workdir with env from the caller
  WORK="$TMP/$1"; shift
  mkdir -p "$WORK"
  export CALLS="$WORK/calls.txt"; : >"$CALLS"
  spec "$TITLE"
  ( cd "$WORK" && ORACFIT_ROOT="$ROOT" DISPATCH_RUNNER="$TMP/runner.sh" MODEL_REGISTRY="$TMP/registry.json" \
      ORACFIT_WORKDIR="$WORK" ORACFIT_QUOTA_GATE=0 DISPATCH_USAGE_FEEDBACK=0 \
      bash "$ROOT/bin/dispatch-mode.sh" "$@" auto "$WORK/spec.md" t ) >"$WORK/log.txt" 2>&1
  RC=$?
  RAN="$(paste -sd' ' "$CALLS")"
}

echo "== the pick depends on the task"
export PASS_ON=1 PLAN=""
TITLE="Rename oldName to newName"; run_auto rename
check "a rename goes to the cheapest arm" "claude-haiku-5-5:low" "$RAN"
check "and passes" 0 "$RC"
TITLE="Add a CSV export"; run_auto code
check "ordinary code goes to Sonnet, low effort" "claude-sonnet-5-6:low" "$RAN"
TITLE="Fix the crash on empty input"; run_auto bugfix
check "a bug fix goes to Sonnet, medium effort" "claude-sonnet-5-6:medium" "$RAN"
TITLE="Rename oldName to newName"; run_auto override --class CODE
check "a class given by the caller wins" "claude-sonnet-5-6:low" "$RAN"

echo "== a red oracle climbs"
export PASS_ON=3
TITLE="Rename oldName to newName"; run_auto climb
check "stronger arm on each attempt" "claude-haiku-5-5:low claude-haiku-5-5:high claude-sonnet-5-6:low" "$RAN"
check "the ledger names the arm that passed" "claude-sonnet-5-6 low pass" \
  "$(python3 -c 'import json,sys; d=json.loads(open(sys.argv[1]).readlines()[-1]); print(d["model_id"], d["effort"], d["status"])' "$WORK/.dispatch/ledger/mode.jsonl")"
check "every judged attempt is recorded" "claude-haiku-5-5|low|False claude-haiku-5-5|high|False claude-sonnet-5-6|low|True" \
  "$(python3 -c 'import json,sys; print(" ".join("%s|%s|%s" % (r["model"], r["effort"], r["oracle_pass"]) for r in map(json.loads, open(sys.argv[1]))))' "$WORK/.dispatch/telemetry/runs.jsonl")"

echo "== an empty quota moves sideways"
export PASS_ON=2 PLAN="4,0"
TITLE="Add a CSV export"; run_auto quota
check "next spare model, not the next rung (Opus)" "claude-sonnet-5-6:low claude-haiku-5-5:max" "$RAN"
check "a quota failure is not the model's loss" "1" "$(wc -l <"$WORK/.dispatch/telemetry/runs.jsonl" | tr -d ' ')"
export PLAN=""

echo "== no silent default"
export PASS_ON=1
printf '{"models": []}' >"$TMP/empty.json"
cp "$TMP/registry.json" "$TMP/keep.json"; cp "$TMP/empty.json" "$TMP/registry.json"
TITLE="Add a CSV export"; run_auto none
cp "$TMP/keep.json" "$TMP/registry.json"
check "no eligible model stops the run" "3" "$RC"
check "and nothing was called" "" "$RAN"

echo "== runners hand the effort to their CLI"
printf '#!/bin/bash\nprintf "%%s\\n" "$@" "advisor-off=${CLAUDE_CODE_DISABLE_ADVISOR_TOOL:-}" >"%s/args.txt"\n' "$TMP" >"$TMP/fake-cli"; chmod +x "$TMP/fake-cli"
echo hi >"$TMP/s.md"
( cd "$TMP" && ORACFIT_WORKDIR="$TMP" ORACFIT_EFFORT=low CLAUDE_BIN="$TMP/fake-cli" \
    bash "$ROOT/adapters/claude-code/runner.sh" claude-sonnet-5-6 "$TMP/s.md" ) >/dev/null 2>&1
check "claude-code: --effort low" "low" "$(grep -A1 -x -- '--effort' "$TMP/args.txt" | tail -1)"
check "claude-code: no second model joins the run" "advisor-off=1" "$(tail -1 "$TMP/args.txt")"
( cd "$TMP" && ORACFIT_EFFORT=huge CLAUDE_BIN="$TMP/fake-cli" \
    bash "$ROOT/adapters/claude-code/runner.sh" claude-sonnet-5-6 "$TMP/s.md" ) >/dev/null 2>&1
check "claude-code: unknown effort is a usage error" 3 "$?"
( cd "$TMP" && ORACFIT_WORKDIR="$TMP" ORACFIT_EFFORT=max OPENCODE_BIN="$TMP/fake-cli" \
    bash "$ROOT/adapters/opencode/runner.sh" deepseek-v4.1-flash "$TMP/s.md" ) >/dev/null 2>&1
check "opencode: --variant max" "max" "$(grep -A1 -x -- '--variant' "$TMP/args.txt" | tail -1)"

echo "== auto needs a single stage"
cat >"$TMP/two.yaml" <<'YAML'
id: two
version: "1"
stages:
  - role: run
    model_ref: auto
    oracle: true
  - role: run
    model_ref: auto
    oracle: true
YAML
python3 "$ROOT/bin/lib-oracfit-mode-loader.py" validate "$TMP/two.yaml" >/dev/null 2>&1
check "a multi-stage auto mode is refused" 2 "$?"

[ "$FAILURES" -eq 0 ] && { echo "test-auto-mode: ok"; exit 0; }
echo "test-auto-mode: $FAILURES failure(s)"; exit 1
