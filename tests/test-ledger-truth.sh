#!/usr/bin/env bash
# tests/test-ledger-truth.sh — the dispatch ledger says what happened, and
# says unknown where nothing was measured.
#
# Covers bin/ledger-finalize.sh (the row is always written, the oracle runs in
# the dispatch workdir, cost is null when unknown, usage comes from
# session_v2, from session or from the run log), bin/lib-oracfit-session-facts.py,
# bin/usage-hub.py (both session tables), bin/ledger.sh and bin/dispatch-report.sh
# (the cost readers, which skip the ring events that share the ledger file).
#
# Hermetic: every dir and every sqlite store lives under $WORKDIR. The stores
# are built here with the sqlite3 CLI; the opencode.db of the user is never
# opened. No network, no model, no GPU.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
FINALIZE="$REPO_ROOT/bin/ledger-finalize.sh"
LEDGER_SH="$REPO_ROOT/bin/ledger.sh"
REPORT="$REPO_ROOT/bin/dispatch-report.sh"
HUB="$REPO_ROOT/bin/usage-hub.py"
STREAM_FIXTURE="$REPO_ROOT/tests/fixtures/cursor-stream-sample.jsonl"
# Session id and token counters of the `result` event in the fixture above.
STREAM_SID="5f4642a1-9996-4d2e-8e95-7d1663766240"
STREAM_IN=13279
STREAM_OUT=138
STREAM_READ=26048
STREAM_WRITE=0

WORKDIR="$(mktemp -d "${TMPDIR:-/tmp}/test-ledger-truth.XXXXXX")"
trap 'rm -rf "$WORKDIR"' EXIT
export TMPDIR="$WORKDIR/tmp"
mkdir -p "$TMPDIR"

# A parent dispatch may export these; this suite must not inherit them.
unset ORACFIT_EVENTS_FILE ORACFIT_RUN_ID ORACFIT_WORKDIR
unset DB_PATH LEDGER_FILE LEDGER_DIR ORACFIT_USAGE_DIR ORACFIT_USO_DIR DISPATCH_LOCK_FILE
export DISPATCH_USAGE_FEEDBACK=1

pass=0
fail=0
ok() { echo "  PASS: $1"; pass=$((pass + 1)); }
not() { echo "  FAIL: $1"; fail=$((fail + 1)); }

# english-ok-begin: oracle_status carries the Portuguese values bin/ledger-finalize.sh writes.
STATUS_PASS="passou"
STATUS_FAIL="falhou"
STATUS_NONE="sem-oraculo"
# english-ok-end

# new_run <name> — a dead run waiting for the finalizer: meta, exit 0 and an
# empty log. No pid file (the runner is already dead). Prints nothing;
# STARTED_AT is in <dir>/started. <dir>/work stands for the dispatch workdir
# and <dir>/caller for the directory the finalizer is launched from.
new_run() {
  local dest="$WORKDIR/$1"
  local started
  mkdir -p "$dest/logs" "$dest/pids" "$dest/ledger" "$dest/usage" "$dest/uso" \
    "$dest/work" "$dest/caller"
  started=$(date +%s)
  printf '%s\n' "$started" >"$dest/started"
  cat >"$dest/pids/dispatch-t.meta" <<EOF
TASK_NAME='t'
SPEC_FILE='$dest/spec.md'
MODEL='grok'
STARTED_AT='$started'
EOF
  printf '0\n' >"$dest/pids/dispatch-t.exit"
  : >"$dest/logs/dispatch-t.log"
}

# run_finalize <dir> [NAME=value ...] — DB_PATH is stripped first, then any
# extra assignments. The caller's cwd is <dir>/caller, never the workdir.
# Prints the exit code of the finalizer.
run_finalize() {
  local dest="$1"
  shift
  local rc=0
  ( cd "$dest/caller" && env -u DB_PATH \
    LOG_DIR="$dest/logs" \
    PID_DIR="$dest/pids" \
    LEDGER_DIR="$dest/ledger" \
    ORACFIT_USAGE_DIR="$dest/usage" \
    ORACFIT_USO_DIR="$dest/uso" \
    "$@" \
    bash "$FINALIZE" t >/dev/null 2>"$dest/finalize.err" ) || rc=$?
  echo "$rc"
}

# assert_row <ledger> <expected-json> — every field named in the object is in
# the last row with the same value and the same JSON type (null is not 0).
assert_row() {
  python3 - "$1" "$2" <<'PY'
import json, os, sys
path, want = sys.argv[1], json.loads(sys.argv[2])
assert os.path.exists(path), f"{path} was never written"
raw = open(path, encoding="utf-8").read().splitlines()
assert raw, "the ledger has no row"
row = json.loads(raw[-1])
for key, value in want.items():
    assert key in row, f"{key} missing from {row}"
    assert row[key] == value and type(row[key]) is type(value), \
        f"{key}: got {row[key]!r}, want {value!r}"
PY
}

# closes <label> <dir> <rc> <expected-json> — the finalizer exited 0, wrote
# the expected fields on the last row and removed the meta and exit files.
# Prints PASS or FAIL itself.
closes() {
  local label="$1" dest="$2" rc="$3" want="$4"
  if [ "$rc" -eq 0 ] && assert_row "$dest/ledger/ledger.jsonl" "$want" \
    && [ ! -e "$dest/pids/dispatch-t.meta" ] && [ ! -e "$dest/pids/dispatch-t.exit" ]
  then
    ok "$label"
  else
    not "$label (rc=$rc err=$(head -c 300 "$dest/finalize.err" 2>/dev/null) row=$(tail -c 500 "$dest/ledger/ledger.jsonl" 2>/dev/null))"
  fi
}

# assert_extra <dir> <python-expression over `extra`> — the `extra` object of
# the last usage row satisfies the expression.
assert_extra() {
  python3 - "$1/usage/usage.jsonl" "$2" <<'PY'
import json, sys
raw = open(sys.argv[1], encoding="utf-8").read().splitlines()
assert raw, "usage.jsonl is empty"
extra = json.loads(raw[-1]).get("extra")
assert isinstance(extra, dict), extra
assert eval(sys.argv[2], {"extra": extra}), extra
PY
}

# make_session_table <db> <table> — a session table with the columns of the
# opencode store that the readers use. opencode 2 calls it session_v2 (it
# renamed the old `session` table); the older stores call it session.
make_session_table() {
  sqlite3 "$1" "CREATE TABLE $2 (
    id TEXT PRIMARY KEY,
    parent_id TEXT,
    time_created INTEGER NOT NULL,
    tokens_input INTEGER DEFAULT 0 NOT NULL,
    tokens_output INTEGER DEFAULT 0 NOT NULL,
    tokens_reasoning INTEGER DEFAULT 0 NOT NULL,
    tokens_cache_read INTEGER DEFAULT 0 NOT NULL,
    tokens_cache_write INTEGER DEFAULT 0 NOT NULL,
    cost REAL DEFAULT 0 NOT NULL,
    model TEXT
  );"
}

# add_session <db> <table> <id> <created-ms> <in> <out> <reasoning>
#            <cache-read> <cache-write> <cost> <model-json> [parent-id]
# Braces are a must from the 10th argument on: bash reads $10 as $1 plus "0".
add_session() {
  sqlite3 "$1" "INSERT INTO $2 VALUES ('$3', '${12:-}', $4, $5, $6, $7, $8, $9, ${10}, '${11}');"
}

# write_dispatch_spec <file> <with | without> — the spec shape the preflight
# of bin/dispatch.sh accepts (the one of tests/test-dispatch-events.sh), with
# or without the expected exit line.
write_dispatch_spec() {
  cat >"$1" <<'EOF'
# Task: mark the target

Do not invent numbers, dates or sources beyond those listed.
Never use declare const as a workaround — import for real.

## Verified data
- alvo.txt exists in the workdir (verified)

## Verification
VERIFICATION: grep -q done alvo.txt

## Oracle
- command: grep -q done alvo.txt
EOF
  [ "$2" = "without" ] || printf '%s\n' "- expected exit: 0" >>"$1"
}

# dispatch_run <dir> <spec> [NAME=value ...] — bin/dispatch.sh from
# <dir>/caller with a fake runner that writes "done" into alvo.txt of the
# workdir it was given (ORACFIT_WORKDIR, else its own cwd). The caller's
# alvo.txt and the workdir's both start unfinished, so the oracle is red
# before the model and green after it wherever the runner worked. Waits for
# the finalizer to write its row and remove the meta file, up to 30s.
# Prints the exit code of bin/dispatch.sh.
dispatch_run() {
  local dest="$1" spec="$2"
  shift 2
  local rc=0 ledger deadline
  ledger="$dest/ledger/ledger.jsonl"
  mkdir -p "$dest/logs" "$dest/pids" "$dest/ledger" "$dest/usage" "$dest/uso" "$dest/caller"
  printf 'not yet\n' >"$dest/caller/alvo.txt"
  [ ! -d "$dest/work" ] || printf 'not yet\n' >"$dest/work/alvo.txt"
  cat >"$dest/runner" <<'EOF'
#!/bin/bash
printf '%s\n' "done" >"${ORACFIT_WORKDIR:-$PWD}/alvo.txt"
exit 0
EOF
  chmod +x "$dest/runner"
  ( cd "$dest/caller" && env -u DB_PATH -u CAPABILITIES_FILE -u DISPATCH_ARTEFATO \
    DISPATCH_RUNNER="$dest/runner" \
    LOG_DIR="$dest/logs" PID_DIR="$dest/pids" LEDGER_DIR="$dest/ledger" \
    ORACFIT_USAGE_DIR="$dest/usage" ORACFIT_USO_DIR="$dest/uso" \
    DISPATCH_USAGE_FEEDBACK=1 DISPATCH_TIMEOUT=60 DISPATCH_SILENT_LIMIT=45 \
    "$@" \
    bash "$REPO_ROOT/bin/dispatch.sh" grok "$spec" t >"$dest/dispatch.out" 2>"$dest/dispatch.err" ) || rc=$?
  deadline=$((SECONDS + 30))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if [ -s "$ledger" ] && [ ! -e "$dest/pids/dispatch-t.meta" ]; then
      break
    fi
    sleep 0.2
  done
  echo "$rc"
}

# hub_tokens <db> — the 5h/day/week token sum of provider `prov` in the usage
# hub, as "5h day week". Fails when the hub reports a warning.
hub_tokens() {
  ORACFIT_USAGE_DB="$1" ORACFIT_USAGE_LIMITS="$HUB_LIMITS" \
  ORACFIT_USAGE_OBS="$WORKDIR/no-observations.jsonl" \
    python3 "$HUB" status --json | python3 -c '
import json, sys
d = json.load(sys.stdin)
assert d["warn"] is None, d
t = {r["provider"]: r for r in d["providers"]}["prov"]["tokens"]
print(t["5h"], t["day"], t["week"])
'
}

echo "=== test-ledger-truth ==="

# ── 1. a spec without the expected exit line still gets its row ─────────────
# Before: `grep` exits 1 on the missing line and, under set -e with pipefail,
# the finalizer died there: no row, meta and lock left behind.
echo "== 1. a spec without the expected exit line still gets its row"
R="$WORKDIR/no-expect"; new_run no-expect
cat >"$R/spec.md" <<'EOF'
# fixture spec

## Oracle
- command: true
EOF
# The lock is released only by the run it names: a finished process.
true & GONE=$!; wait "$GONE"
printf '%s\n' "$GONE" | tee "$R/pids/dispatch-t.pid" >"$R/pids/dispatch-repo.lock"
RC=$(run_finalize "$R" DISPATCH_LOCK_FILE="$R/pids/dispatch-repo.lock")
closes "the row is written and the oracle runs" "$R" "$RC" \
  "{\"oracle_exit\":\"0\",\"oracle_expected\":\"0\",\"oracle_status\":\"$STATUS_PASS\"}"
if [ "$RC" -eq 0 ] && [ ! -e "$R/pids/dispatch-repo.lock" ]; then
  ok "the dispatch lock is released"
else
  not "the dispatch lock is released (rc=$RC lock=$(cat "$R/pids/dispatch-repo.lock" 2>/dev/null || echo absent))"
fi
# The same through bin/dispatch.sh: its preflight accepts a spec without the
# line, so the run starts and has to be closed like any other.
D="$WORKDIR/dispatch-no-expect"
mkdir -p "$D"
write_dispatch_spec "$D/spec.md" without
closes "end to end: the dispatch closes its ledger without the expected line" "$D" \
  "$(dispatch_run "$D" "$D/spec.md")" \
  "{\"runner_exit\":\"0\",\"oracle_exit\":\"0\",\"oracle_expected\":\"0\",\"oracle_status\":\"$STATUS_PASS\"}"

# ── 2. an oracle section without a command still gets its row ────────────────
echo "== 2. an oracle section without a command still gets its row"
R="$WORKDIR/no-command"; new_run no-command
cat >"$R/spec.md" <<'EOF'
# fixture spec

## Oracle
- expected exit: 0
EOF
closes "the row is written with no oracle" "$R" "$(run_finalize "$R")" \
  "{\"oracle_exit\":\"null\",\"oracle_status\":\"$STATUS_NONE\",\"oracle_cmd\":\"\"}"

# ── 3. an expected exit line without a number falls back to 0 ────────────────
echo "== 3. an expected exit line without a number falls back to 0"
R="$WORKDIR/no-digit"; new_run no-digit
cat >"$R/spec.md" <<'EOF'
# fixture spec

## Oracle
- command: true
- expected exit: zero
EOF
closes "the row is written and the oracle runs" "$R" "$(run_finalize "$R")" \
  "{\"oracle_exit\":\"0\",\"oracle_expected\":\"0\",\"oracle_status\":\"$STATUS_PASS\"}"

# ── 4. the English literals carry a non-zero expected exit ──────────────────
echo "== 4. the English literals carry a non-zero expected exit"
R="$WORKDIR/english"; new_run english
cat >"$R/spec.md" <<'EOF'
# fixture spec

## Oracle
- command: false
- expected exit: 1
EOF
closes "expected exit 1 is honored" "$R" "$(run_finalize "$R")" \
  "{\"oracle_exit\":\"1\",\"oracle_expected\":\"1\",\"oracle_status\":\"$STATUS_PASS\"}"

# ── 5. the oracle runs in the dispatch workdir, not in the caller's cwd ──────
echo "== 5. the oracle runs in the dispatch workdir, not in the caller's cwd"
write_proof_spec() {
  cat >"$1/spec.md" <<'EOF'
# fixture spec

## Oracle
- command: test -f proof.txt
- expected exit: 0
EOF
}
R="$WORKDIR/in-workdir"; new_run in-workdir
write_proof_spec "$R"
printf 'done\n' >"$R/work/proof.txt"
closes "the proof in the workdir passes although the caller's cwd has none" "$R" \
  "$(run_finalize "$R" ORACFIT_WORKDIR="$R/work")" \
  "{\"oracle_exit\":\"0\",\"oracle_status\":\"$STATUS_PASS\"}"

# Control: without ORACFIT_WORKDIR the workdir is the caller's cwd, and there
# the proof is missing. The same spec must fail here, or case 5 proves nothing.
R="$WORKDIR/in-caller"; new_run in-caller
write_proof_spec "$R"
printf 'done\n' >"$R/work/proof.txt"
closes "control: no ORACFIT_WORKDIR, the caller's cwd decides" "$R" \
  "$(run_finalize "$R")" \
  "{\"oracle_exit\":\"1\",\"oracle_status\":\"$STATUS_FAIL\"}"

# The same through bin/dispatch.sh: the finalizer is a sibling of the runner,
# and the workdir has to reach it there too.
D="$WORKDIR/dispatch-in-workdir"
mkdir -p "$D/work"
write_dispatch_spec "$D/work/spec.md" with
closes "end to end: the dispatch workdir reaches the finalizer" "$D" \
  "$(dispatch_run "$D" "$D/work/spec.md" ORACFIT_WORKDIR="$D/work")" \
  "{\"runner_exit\":\"0\",\"oracle_exit\":\"0\",\"oracle_status\":\"$STATUS_PASS\"}"

# ── 6. a workdir that is gone does not invent a verdict ──────────────────────
echo "== 6. a workdir that is gone does not invent a verdict"
R="$WORKDIR/gone-workdir"; new_run gone-workdir
write_proof_spec "$R"
closes "the row is written and the oracle is not a pass" "$R" \
  "$(run_finalize "$R" ORACFIT_WORKDIR="$R/gone")" \
  "{\"oracle_exit\":\"null\",\"oracle_status\":\"$STATUS_FAIL\"}"

# ── 7. nothing measured is null, never 0 ─────────────────────────────────────
echo "== 7. nothing measured is null, never 0"
R="$WORKDIR/no-source"; new_run no-source
printf '# fixture spec without an oracle section\n' >"$R/spec.md"
closes "cost and tokens are null" "$R" "$(run_finalize "$R")" \
  '{"cost_usd":null,"tokens_input":null,"tokens_output":null,"tokens_reasoning":null,"tokens_cache_read":null,"tokens_cache_write":null,"session_id":""}'
if assert_extra "$R" '"tokens_input" not in extra and "tokens_output" not in extra and "tokens_cache_read" not in extra and "tokens_cache_write" not in extra'; then
  ok "the usage row carries no token counter"
else
  not "the usage row carries no token counter (extra=$(python3 -c 'import json,sys; print(json.loads(open(sys.argv[1]).read().splitlines()[-1]).get("extra"))' "$R/usage/usage.jsonl" 2>/dev/null))"
fi

# ── 8. the opencode 2 store: the run lives in session_v2 ─────────────────────
echo "== 8. the opencode 2 store: the run lives in session_v2"
R="$WORKDIR/store-v2"; new_run store-v2
printf '# fixture spec without an oracle section\n' >"$R/spec.md"
MS=$(( $(cat "$R/started") * 1000 ))
make_session_table "$R/opencode.db" session_v2
# A session older than the run must not be picked.
add_session "$R/opencode.db" session_v2 ses_old $((MS - 1000)) 999 999 0 0 0 9 '{"id":"old","providerID":"old"}'
add_session "$R/opencode.db" session_v2 ses_v2 "$MS" 111 222 5 333 444 0.25 '{"id":"m-store","providerID":"prov-store"}'
add_session "$R/opencode.db" session_v2 ses_v2_child $((MS + 1000)) 1 1 0 0 0 0 '{"id":"m-store","providerID":"prov-store"}' ses_v2
closes "session, tokens, cache, cost and model come from session_v2" "$R" \
  "$(run_finalize "$R" DB_PATH="$R/opencode.db")" \
  '{"session_id":"ses_v2","tokens_input":111,"tokens_output":222,"tokens_reasoning":5,"tokens_cache_read":333,"tokens_cache_write":444,"cost_usd":0.25,"model":{"id":"m-store","providerID":"prov-store"},"session_ids_forks":["ses_v2_child"]}'
if assert_extra "$R" 'extra["tokens_input"] == 111 and extra["tokens_output"] == 222 and extra["tokens_cache_read"] == 333 and extra["tokens_cache_write"] == 444 and extra["session_id"] == "ses_v2"'; then
  ok "the usage row carries the tokens the store reported"
else
  not "the usage row carries the tokens the store reported (extra=$(python3 -c 'import json,sys; print(json.loads(open(sys.argv[1]).read().splitlines()[-1]).get("extra"))' "$R/usage/usage.jsonl" 2>/dev/null))"
fi

# ── 9. the older store: the run lives in session ─────────────────────────────
echo "== 9. the older store: the run lives in session"
R="$WORKDIR/store-v1"; new_run store-v1
printf '# fixture spec without an oracle section\n' >"$R/spec.md"
MS=$(( $(cat "$R/started") * 1000 ))
make_session_table "$R/opencode.db" session
add_session "$R/opencode.db" session ses_v1 "$MS" 11 22 3 33 44 0.5 '{"id":"m-old-store","providerID":"prov-old"}'
closes "session, tokens, cache, cost and model come from session" "$R" \
  "$(run_finalize "$R" DB_PATH="$R/opencode.db")" \
  '{"session_id":"ses_v1","tokens_input":11,"tokens_output":22,"tokens_reasoning":3,"tokens_cache_read":33,"tokens_cache_write":44,"cost_usd":0.5,"model":{"id":"m-old-store","providerID":"prov-old"},"session_ids_forks":[]}'

# ── 10. a store with both tables is read as one row set ──────────────────────
# The first session of the run sits in session_v2, and its fork sits in
# `session`. Reading only one table picks the wrong session or loses the fork.
echo "== 10. a store with both tables is read as one row set"
R="$WORKDIR/store-both"; new_run store-both
printf '# fixture spec without an oracle section\n' >"$R/spec.md"
MS=$(( $(cat "$R/started") * 1000 ))
make_session_table "$R/opencode.db" session_v2
make_session_table "$R/opencode.db" session
add_session "$R/opencode.db" session_v2 ses_v2_first "$MS" 55 66 0 0 0 0.75 '{"id":"first","providerID":"first"}'
add_session "$R/opencode.db" session fork_in_session $((MS + 1000)) 1 1 0 0 0 0 '{"id":"first","providerID":"first"}' ses_v2_first
add_session "$R/opencode.db" session ses_v1_later $((MS + 2000)) 777 777 0 0 0 0 '{"id":"later","providerID":"later"}'
closes "the session comes from session_v2 and its fork from session" "$R" \
  "$(run_finalize "$R" DB_PATH="$R/opencode.db")" \
  '{"session_id":"ses_v2_first","tokens_input":55,"tokens_output":66,"cost_usd":0.75,"model":{"id":"first","providerID":"first"},"session_ids_forks":["fork_in_session"]}'

# ── 11. a zero in the store is not a price ───────────────────────────────────
# opencode writes cost 0 both for a free model and for a model it has no price
# for, so the zero proves nothing. The tokens are still the store's.
echo "== 11. a zero in the store is not a price"
R="$WORKDIR/store-zero"; new_run store-zero
printf '# fixture spec without an oracle section\n' >"$R/spec.md"
MS=$(( $(cat "$R/started") * 1000 ))
make_session_table "$R/opencode.db" session_v2
add_session "$R/opencode.db" session_v2 ses_free "$MS" 10 20 0 30 40 0 '{"id":"m-free","providerID":"prov-free"}'
closes "tokens are kept and cost is null" "$R" \
  "$(run_finalize "$R" DB_PATH="$R/opencode.db")" \
  '{"session_id":"ses_free","tokens_input":10,"tokens_output":20,"tokens_cache_read":30,"tokens_cache_write":40,"cost_usd":null}'

# ── 12. a store without a session table falls back to the run log ────────────
echo "== 12. a store without a session table falls back to the run log"
R="$WORKDIR/store-other"; new_run store-other
printf '# fixture spec without an oracle section\n' >"$R/spec.md"
sqlite3 "$R/other.db" 'CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT);'
cp "$STREAM_FIXTURE" "$R/logs/dispatch-t.log"
closes "the stream result fills the session and the tokens; cost stays null" "$R" \
  "$(run_finalize "$R" DB_PATH="$R/other.db")" \
  "{\"session_id\":\"$STREAM_SID\",\"tokens_input\":$STREAM_IN,\"tokens_output\":$STREAM_OUT,\"tokens_cache_read\":$STREAM_READ,\"tokens_cache_write\":$STREAM_WRITE,\"tokens_reasoning\":null,\"cost_usd\":null}"

# ── 13. the claude-code result in the run log is a source too ────────────────
# `claude -p --output-format json` closes with one `result` line that carries
# the usage in snake_case and the price in total_cost_usd (the keys
# adapters/claude-code/result_summary.py already reads).
echo "== 13. the claude-code result in the run log is a source too"
R="$WORKDIR/claude-log"; new_run claude-log
printf '# fixture spec without an oracle section\n' >"$R/spec.md"
cat >"$R/logs/dispatch-t.log" <<'EOF'
some warning on stderr
{"type":"result","subtype":"success","is_error":false,"result":"done","session_id":"claude-session-1","total_cost_usd":0.41,"usage":{"input_tokens":120,"cache_read_input_tokens":8000,"cache_creation_input_tokens":900,"output_tokens":310},"permission_denials":[]}
EOF
closes "tokens in, out and both caches plus the cost come from the log" "$R" "$(run_finalize "$R")" \
  '{"session_id":"claude-session-1","tokens_input":120,"tokens_output":310,"tokens_cache_read":8000,"tokens_cache_write":900,"tokens_reasoning":null,"cost_usd":0.41}'
if assert_extra "$R" 'extra["tokens_input"] == 120 and extra["tokens_output"] == 310 and extra["tokens_cache_read"] == 8000 and extra["tokens_cache_write"] == 900'; then
  ok "the usage row carries the tokens the log reported"
else
  not "the usage row carries the tokens the log reported (extra=$(python3 -c 'import json,sys; print(json.loads(open(sys.argv[1]).read().splitlines()[-1]).get("extra"))' "$R/usage/usage.jsonl" 2>/dev/null))"
fi

# A claude result with total_cost_usd 0 is the same "no price" as anywhere else.
R="$WORKDIR/claude-zero"; new_run claude-zero
printf '# fixture spec without an oracle section\n' >"$R/spec.md"
cat >"$R/logs/dispatch-t.log" <<'EOF'
{"type":"result","subtype":"success","is_error":false,"result":"done","session_id":"claude-session-2","total_cost_usd":0,"usage":{"input_tokens":7,"cache_read_input_tokens":0,"cache_creation_input_tokens":0,"output_tokens":9},"permission_denials":[]}
EOF
closes "a zero total_cost_usd is null, the tokens stay" "$R" "$(run_finalize "$R")" \
  '{"session_id":"claude-session-2","tokens_input":7,"tokens_output":9,"cost_usd":null}'

# ── 14. a stream result reports no price ─────────────────────────────────────
echo "== 14. a stream result reports no price"
R="$WORKDIR/stream-log"; new_run stream-log
printf '# fixture spec without an oracle section\n' >"$R/spec.md"
cp "$STREAM_FIXTURE" "$R/logs/dispatch-t.log"
closes "tokens from the stream, reasoning and cost null" "$R" "$(run_finalize "$R")" \
  "{\"session_id\":\"$STREAM_SID\",\"tokens_input\":$STREAM_IN,\"tokens_reasoning\":null,\"cost_usd\":null}"

# ── 15. the usage hub reads session_v2 ───────────────────────────────────────
echo "== 15. the usage hub reads session_v2"
HUB_LIMITS="$WORKDIR/hub-limits.json"
printf '{"providers": {}, "wait_pct": 85}\n' >"$HUB_LIMITS"
NOW_MS=$(( $(date +%s) * 1000 - 60000 ))
DB="$WORKDIR/hub-v2.db"
sqlite3 "$DB" <<EOF
CREATE TABLE session_v2 (
  id TEXT PRIMARY KEY, model TEXT,
  tokens_input INTEGER DEFAULT 0 NOT NULL, tokens_output INTEGER DEFAULT 0 NOT NULL,
  time_created INTEGER NOT NULL
);
INSERT INTO session_v2 VALUES
 ('s1','{"id":"a","providerID":"prov"}',60,40,$NOW_MS),
 ('s2','{"id":"b","providerID":"prov"}',7,3,$NOW_MS),
 ('s3','{"id":"c","providerID":"prov"}',5,5,$((NOW_MS - 6 * 3600 * 1000)));
EOF
# s3 is six hours old: out of the 5h window, inside day and week.
out=$(hub_tokens "$DB" 2>&1) && [ "$out" = "110 120 120" ] \
  && ok "5h, day and week sum the session_v2 rows inside each window" \
  || not "session_v2 only (got: $out)"

# ── 16. the usage hub reads both tables as one row set ───────────────────────
echo "== 16. the usage hub reads both tables as one row set"
DB="$WORKDIR/hub-both.db"
sqlite3 "$DB" <<EOF
CREATE TABLE session_v2 (
  id TEXT PRIMARY KEY, model TEXT,
  tokens_input INTEGER DEFAULT 0 NOT NULL, tokens_output INTEGER DEFAULT 0 NOT NULL,
  time_created INTEGER NOT NULL
);
CREATE TABLE session (
  id TEXT PRIMARY KEY, model TEXT,
  tokens_input INTEGER DEFAULT 0 NOT NULL, tokens_output INTEGER DEFAULT 0 NOT NULL,
  time_created INTEGER NOT NULL
);
INSERT INTO session_v2 VALUES ('s1','{"id":"a","providerID":"prov"}',60,40,$NOW_MS);
INSERT INTO session VALUES ('s2','{"id":"b","providerID":"prov"}',7,3,$NOW_MS);
EOF
out=$(hub_tokens "$DB" 2>&1) && [ "$out" = "110 110 110" ] \
  && ok "the tokens of session add to the tokens of session_v2" \
  || not "both tables (got: $out)"

# ── 17. bin/ledger.sh prints unknown instead of a price of zero ──────────────
echo "== 17. bin/ledger.sh prints unknown instead of a price of zero"
READ="$WORKDIR/reader"
mkdir -p "$READ"
cat >"$READ/dispatch.jsonl" <<'EOF'
{"task_name":"priced-run","model":{"id":"m"},"duration_seconds":1,"tokens_input":10,"tokens_output":5,"cost_usd":0.41,"session_id":"ses_1"}
{"task_name":"unknown-run","model":{"id":"m"},"duration_seconds":1,"tokens_input":null,"tokens_output":null,"cost_usd":null,"session_id":""}
{"task_name":"legacy-zero-run","model":{"id":"m"},"duration_seconds":1,"tokens_input":0,"tokens_output":0,"cost_usd":0.0,"session_id":"ses_3"}
EOF
LEDGER_FILE="$READ/dispatch.jsonl" bash "$LEDGER_SH" >"$READ/table.txt" 2>"$READ/table.err"
python3 - "$READ/table.txt" <<'PY' && ok "priced, unknown and legacy-zero rows" || not "table cells"
import re, sys
rows = {}
for line in open(sys.argv[1], encoding="utf-8"):
    cells = re.split(r"\s{2,}", line.rstrip())
    if cells[0] in ("priced-run", "unknown-run", "legacy-zero-run"):
        rows[cells[0]] = cells[1:]
assert len(rows) == 3, rows
assert rows["priced-run"] == ["m", "1s", "10", "5", "$0.4100", "ses_1"], rows
assert rows["unknown-run"] == ["m", "1s", "-", "-", "unknown", "-"], rows
assert rows["legacy-zero-run"] == ["m", "1s", "0", "0", "unknown", "ses_3"], rows
PY
LEDGER_FILE="$READ/dispatch.jsonl" bash "$LEDGER_SH" unknown-run 2>/dev/null | grep -q '"cost_usd": null' \
  && ok "the full record keeps the null" || not "the full record keeps the null"

# ── 18. bin/dispatch-report.sh sums only the runs that reported a price ──────
echo "== 18. bin/dispatch-report.sh sums only the runs that reported a price"
REP="$WORKDIR/report"
mkdir -p "$REP/wd/.dispatch/ledger" "$REP/logs"
# english-ok-begin: oracle_status carries the Portuguese values bin/ledger-finalize.sh writes.
cat >"$REP/dispatch.jsonl" <<'EOF'
{"task_name":"priced","model":{"id":"m"},"started_at":"2026-12-01T10:00:00Z","duration_seconds":10,"cost_usd":0.41,"runner_exit":"0","oracle_status":"passou"}
{"task_name":"unknown-cost","model":{"id":"m"},"started_at":"2026-12-01T11:00:00Z","duration_seconds":20,"cost_usd":null,"runner_exit":"0","oracle_status":"passou"}
{"task_name":"legacy-zero","model":{"id":"m"},"started_at":"2026-12-01T12:00:00Z","duration_seconds":30,"cost_usd":0.0,"runner_exit":"1","oracle_status":"falhou"}
{"task_name":"no-oracle","model":{"id":"m"},"started_at":"2026-12-01T13:00:00Z","duration_seconds":40,"cost_usd":null,"runner_exit":"0","oracle_status":"sem-oraculo"}
EOF
# english-ok-end
# The mode ledger keeps its own rule, the one of `oracfit roi`: a row has a
# price when it carries executor_out_tok greater than 0.
cat >"$REP/wd/.dispatch/ledger/mode.jsonl" <<'EOF'
{"ts":"2026-12-01T10:00:00Z","model_id":"paid","task":"a","status":"pass","attempt":"1","estimated_cost":"0.5","flash_work_s":"10","executor_out_tok":"100"}
{"ts":"2026-12-01T11:00:00Z","model_id":"paid","task":"b","status":"pass","attempt":"1","estimated_cost":"0","flash_work_s":"10"}
{"ts":"2026-12-01T12:00:00Z","model_id":"cheap","task":"c","status":"pass","attempt":"1","estimated_cost":"0.2","flash_work_s":"10","executor_out_tok":"80"}
EOF
LEDGER_FILE="$REP/dispatch.jsonl" ORACFIT_WORKDIR="$REP/wd" LOG_DIR="$REP/logs" \
  bash "$REPORT" --workdir "$REP/wd" >"$REP/out.txt" 2>&1
python3 - "$REP/out.txt" <<'PY' && ok "dispatch and mode ledgers" || not "report cells"
import re, sys
lines = [ln.rstrip("\n") for ln in open(sys.argv[1], encoding="utf-8")]
cells = {ln.split()[0]: re.split(r"\s+", ln.strip()) for ln in lines if ln.strip()}
# dispatch ledger: 3 runs with an oracle, one of them priced, two unknown
assert cells["m"] == ["m", "2", "1", "0", "0.4100", "60"], cells.get("m")
# mode ledger: `paid` has one priced run and one unpriced, `cheap` is priced
assert cells["paid"] == ["paid", "2", "0", "0.5000", "20.0"], cells.get("paid")
assert cells["cheap"] == ["cheap", "1", "0", "0.2000", "10.0"], cells.get("cheap")
notes = [ln for ln in lines if "unknown for" in ln]
assert len(notes) == 2, notes
assert any("unknown for 2 of 3 run(s)" in ln for ln in notes), notes
assert any("unknown for 1 of 3 run(s)" in ln for ln in notes), notes
PY

# ── 19. ring events in the central ledger are not dispatches ─────────────────
# The rings append their `ring-v1` events to the same ledger.jsonl. A reader
# that takes them for dispatch rows crashes (bin/ledger.sh did, with
# KeyError) or counts them as dispatches without an oracle
# (bin/dispatch-report.sh did).
echo "== 19. ring events in the central ledger are not dispatches"
# english-ok-begin: oracle_status carries the Portuguese value bin/ledger-finalize.sh writes.
cat >"$READ/mixed.jsonl" <<'EOF'
{"schema":"ring-v1","event":"open","ring":"R-1","run":"run-1","ts":"2026-12-01T09:00:00Z"}
{"task_name":"dispatch-a","model":{"id":"m"},"started_at":"2026-12-01T10:00:00Z","duration_seconds":1,"tokens_input":10,"tokens_output":5,"cost_usd":0.41,"session_id":"ses_1","runner_exit":"0","oracle_status":"passou","oracle_exit":"0"}
{"schema":"ring-v1","event":"close","ring":"R-1","run":"run-1","ts":"2026-12-01T11:00:00Z","oracle":{"runs":1}}
EOF
# english-ok-end
LEDGER_FILE="$READ/mixed.jsonl" bash "$LEDGER_SH" >"$READ/mixed.txt" 2>&1
if grep -q '^dispatch-a ' "$READ/mixed.txt" && [ "$(grep -c '\$0.4100' "$READ/mixed.txt")" -eq 1 ] \
  && ! grep -q 'Traceback\|KeyError' "$READ/mixed.txt"
then
  ok "bin/ledger.sh lists the dispatch row and survives the ring events"
else
  not "bin/ledger.sh lists the dispatch row and survives the ring events ($(head -c 300 "$READ/mixed.txt" | tr '\n' ' '))"
fi
LEDGER_FILE="$READ/mixed.jsonl" ORACFIT_WORKDIR="$REP/wd" LOG_DIR="$REP/logs" \
  bash "$REPORT" --workdir "$REP/wd" >"$REP/mixed.txt" 2>&1
if grep -q 'Ledger: 1 dispatch' "$REP/mixed.txt" && grep -qE '\(cego\): +0' "$REP/mixed.txt" \
  && grep -qE 'declarado: +1' "$REP/mixed.txt"
then
  ok "bin/dispatch-report.sh counts one dispatch, with its oracle, and no blind one"
else
  not "bin/dispatch-report.sh counts one dispatch, with its oracle, and no blind one ($(grep -E 'Ledger:|\(cego\)|declarado' "$REP/mixed.txt" | tr '\n' ' '))"
fi

echo
echo "test-ledger-truth: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
