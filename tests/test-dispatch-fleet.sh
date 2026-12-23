#!/bin/bash
# tests/test-dispatch-fleet.sh — bin/dispatch-fleet.py end to end without a model: a fake opencode first
# in PATH answers every lane, so gates, retries, closed lanes, read-only restore, hidden keys and lanes
# running at the same time are all checked offline.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d /tmp/llms-surf-fleet.XXXXXX)"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT
pass=0; fail=0
ok() { echo "  PASS: $1"; pass=$((pass + 1)); }
not() { echo "  FAIL: $1"; fail=$((fail + 1)); }
check() { if eval "$2"; then ok "$1"; else not "$1"; fi; }
jget() {
  python3 - "$@" <<'PY'
import json, sys
rows = [json.loads(line) for line in open(sys.argv[1]) if line.strip()]
row = next((r for r in rows if r["name"] == sys.argv[2]), None)
if row is None:
    sys.exit("no result for " + sys.argv[2])
print(" ".join(",".join(v) if isinstance(v, list) else str(v) for v in (row.get(k) for k in sys.argv[3:])))
PY
}
calls() { grep -c "^$1 " "$FAKE_CALLS"; }
model_calls() { grep -c " $1 " "$FAKE_CALLS"; }
words_of() { awk -v item="$1" '$1==item{printf "%s ", $5}' "$FAKE_CALLS"; }
overlap() { awk -v x="$1" -v y="$2" '$1==x{xs=$3;xe=$4} $1==y{ys=$3;ye=$4} END{exit !(ys<xe && xs<ye)}' "$FAKE_CALLS"; }

echo "── setup ──"
SECRET_VALUE="sk-fleet-$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
mkdir -p "$TMP/bin" "$TMP/src" "$TMP/specs" "$TMP/home"
printf 'FAKE_PROVIDER_KEY=%s\n' "$SECRET_VALUE" > "$TMP/secrets.env"
# Everything the chain writes goes to the temp folder, and no run announces itself over the network.
export PATH="$TMP/bin:$PATH" HOME="$TMP/home" FAKE_CALLS="$TMP/calls.log"
export LLMS_SURF_SECRETS="$TMP/secrets.env" LOG_DIR="$TMP/logs" PID_DIR="$TMP/pids" LEDGER_DIR="$TMP/ledger"
export ORACFIT_USAGE_DIR="$TMP/usage" ORACFIT_USO_DIR="$TMP/uso" ORACFIT_USAGE_OBS="$TMP/observations.jsonl"
export ORACFIT_NTFY_TOPIC=""

# Fake opencode: the behavior comes from --model or from the prompt (the last argument, as runner.sh
# passes it), and the cwd is the clone of the item (fleet-out/<item>/work). One log line per call, with
# the start and end clocks and whether the prompt carried the words of the oracle. No key value is logged.
cat > "$TMP/bin/opencode" <<'SH'
#!/bin/bash
model=""; prompt=""
while [ $# -gt 0 ]; do
  [ "$1" = "--model" ] && model="$2"
  prompt="$1"
  shift
done
item="$(basename "$(dirname "$PWD")")"
start="$(date +%s.%N)"
words=no; grep -q "oracle: greeting.txt" <<<"$prompt" && words=yes
case "${model##*/}" in
  dry)   echo "provider error: rate limit exceeded (HTTP 429) modelID=dry" >&2; rc=1 ;;
  broke) echo "provider error: insufficient balance modelID=broke" >&2; rc=1 ;;
  rogue) echo "exit 0" > oracle.sh; rc=0 ;;
  never) echo hello > greeting.txt; rc=0 ;;
  slow)  if [ "$words" = yes ]; then echo "hello PINEAPPLE" > greeting.txt; else echo hello > greeting.txt; fi; rc=0 ;;
  spare) if ! grep -q "## Refinement" <<<"$prompt" || [ "$words" = yes ]; then
           echo "hello PINEAPPLE" > greeting.txt
         fi
         rc=0 ;;
  *)     echo "hello PINEAPPLE" > greeting.txt; rc=0 ;;
esac
# The starts are spaced on purpose, so a run has to last longer than the gap for two lanes to overlap.
case "${model##*/}" in good) sleep 4 ;; *) sleep 0.5 ;; esac
end="$(date +%s.%N)"
printf '%s %s %s %s %s %s\n' "$item" "$model" "$start" "$end" "$words" \
  "$([ -n "${FAKE_PROVIDER_KEY:-}" ] && echo yes || echo no)" >> "$FAKE_CALLS"
echo '{"type":"step_finish","part":{"tokens":{"input":12,"output":7,"reasoning":0,"cache":{"read":0}}}}'
exit "$rc"
SH
chmod +x "$TMP/bin/opencode"

printf 'one line\n' > "$TMP/src/README.md"
cat > "$TMP/src/oracle.sh" <<'SH'
#!/bin/bash
[ -f greeting.txt ] || { echo "oracle: greeting.txt is missing"; exit 1; }
grep -q PINEAPPLE greeting.txt || { echo "oracle: greeting.txt must contain the word PINEAPPLE"; exit 1; }
exit 0
SH
cat > "$TMP/specs/good.md" <<'MD'
# Greeting

Create the file `greeting.txt` in the work folder with one line that contains the word PINEAPPLE.
Do not invent anything beyond this spec.
Never use declare const as a workaround.

## Verified data
- The work folder holds `README.md` with one line.

VERIFICATION: grep -q PINEAPPLE greeting.txt

## Oracle
- command: bash oracle.sh
- expected exit: 0
MD

for f in a b c; do
  mkdir -p "$TMP/$f/specs"
  cp -r "$TMP/src" "$TMP/$f/src"
  cp "$TMP/specs/good.md" "$TMP/$f/specs/good.md"
done
sed '/Do not invent/d' "$TMP/specs/good.md" > "$TMP/c/specs/blocked.md"

cat > "$TMP/a/fleet.json" <<'JSON'
{"lanes": {"good": {"model": "fake/good"}, "west": {"model": "fake/good"},
           "dry": {"model": "fake/dry", "fallback": "spare"}, "broke": {"model": "fake/broke", "fallback": "spare"},
           "spare": {"model": "fake/spare"}, "slow": {"model": "fake/slow"}, "rogue": {"model": "fake/rogue"}},
 "items": [
  {"name": "plain", "spec": "specs/good.md", "workdir": "src", "lane": "good", "attempts": 1},
  {"name": "alpha", "spec": "specs/good.md", "workdir": "src", "lane": "west", "attempts": 1},
  {"name": "thirsty", "spec": "specs/good.md", "workdir": "src", "lane": "dry", "attempts": 3},
  {"name": "later", "spec": "specs/good.md", "workdir": "src", "lane": "dry", "attempts": 1},
  {"name": "learner", "spec": "specs/good.md", "workdir": "src", "lane": "slow", "attempts": 3},
  {"name": "bust", "spec": "specs/good.md", "workdir": "src", "lane": "broke", "attempts": 3},
  {"name": "rogue", "spec": "specs/good.md", "workdir": "src", "lane": "rogue", "attempts": 1,
   "read_only": ["oracle.sh"]}]}
JSON
cat > "$TMP/b/fleet.json" <<'JSON'
{"lanes": {"never": {"model": "fake/never"}},
 "items": [{"name": "stubborn", "spec": "specs/good.md", "workdir": "src", "lane": "never", "attempts": 2}]}
JSON
cat > "$TMP/c/fleet.json" <<'JSON'
{"lanes": {"good": {"model": "fake/good"}},
 "items": [{"name": "clean", "spec": "specs/good.md", "workdir": "src", "lane": "good", "attempts": 1},
           {"name": "blocked", "spec": "specs/blocked.md", "workdir": "src", "lane": "good", "attempts": 1}]}
JSON
: > "$FAKE_CALLS"
check "fake opencode is first in PATH" '[ "$(command -v opencode)" = "$TMP/bin/opencode" ]'

echo "── main fleet (the never-passing oracle fleet runs at the same time) ──"
python3 "$ROOT/bin/dispatch-fleet.py" "$TMP/a/fleet.json" >"$TMP/a.out" 2>&1 &
RUN_A=$!
python3 "$ROOT/bin/dispatch-fleet.py" "$TMP/b/fleet.json" >"$TMP/b.out" 2>&1 &
RUN_B=$!
wait "$RUN_A"; rc_a=$?
wait "$RUN_B"; rc_b=$?
A="$TMP/a/fleet-out/results.jsonl"
B="$TMP/b/fleet-out/results.jsonl"

check "every item of the main fleet was gated ready" '[ "$(grep -c "^ready " "$TMP/a.out")" -eq 7 ]'
check "main fleet exits 1: only the read-only item failed" '[ "$rc_a" -eq 1 ]'
check "good delivery passes on the first attempt" '[ "$(jget "$A" plain passed attempts lane files)" = "True 1 good greeting.txt" ]'
check "summary has one line for the good delivery" 'grep -q "^PASSED plain lane=good attempts=1 " "$TMP/a.out"'
check "change.patch holds the new file" 'grep -q "^+++ .*greeting.txt$" "$TMP/a/fleet-out/plain/change.patch" && grep -qx "+hello PINEAPPLE" "$TMP/a/fleet-out/plain/change.patch"'
check "a first delivery that fails the oracle is tried again and passes" '[ "$(jget "$A" thirsty passed attempts)" = "True 2" ]'
check "the second attempt receives the words of the oracle" 'grep -q "The oracle said:" "$TMP/a/fleet-out/thirsty/spec-2.md" && grep -q "oracle: greeting.txt is missing" "$TMP/a/fleet-out/thirsty/spec-2.md"'
check "and only that delivery fixes the work" '[ "$(words_of thirsty)" = "no yes " ]'
check "a wrong delivery is retried on the same plan and passes" '[ "$(jget "$A" learner passed attempts lane)" = "True 2 slow" ] && [ "$(words_of learner)" = "no yes " ]'
check "the item moves to the fallback lane of the plan that ran out" '[ "$(jget "$A" thirsty lane)" = spare ]'
check "a plan with no balance is closed too" '[ "$(jget "$A" bust passed lane attempts)" = "True spare 2" ] && [ "$(words_of bust)" = "no yes " ]'
check "later items of the closed lane skip it" '[ "$(jget "$A" later passed lane attempts)" = "True spare 1" ] && [ "$(calls later)" -eq 1 ]'
check "the plan that ran out was called once in the whole run" '[ "$(model_calls fake/dry)" -eq 1 ] && [ "$(model_calls fake/broke)" -eq 1 ]'
check "the summary names the plans that ran out" 'grep -qx "plans that ran out: broke, dry" "$TMP/a.out"'
check "a model that edits a read_only file fails" '[ "$(jget "$A" rogue passed)" = False ]'
check "the failure says the read-only file was restored" 'jget "$A" rogue why | grep -q "you edited read-only files, now restored: oracle.sh"'
check "the read-only file is back to its original content" 'cmp -s "$TMP/a/fleet-out/rogue/work/oracle.sh" "$TMP/src/oracle.sh"'
check "the read-only file is not in change.patch" '! grep -q oracle.sh "$TMP/a/fleet-out/rogue/change.patch"'
check "an oracle that never passes gives exit 1" '[ "$rc_b" -eq 1 ]'
check "and passed false" '[ "$(jget "$B" stubborn passed)" = False ]'
check "summary has one line for the failure" 'grep -q "^FAILED stubborn lane=never " "$TMP/b.out"'
check "two lanes really overlap in time" 'overlap plain alpha && [ "$(jget "$A" alpha passed)" = True ]'

echo "── spec refused by a gate ──"
BEFORE=$(wc -l < "$FAKE_CALLS")
python3 "$ROOT/bin/dispatch-fleet.py" "$TMP/c/fleet.json" >"$TMP/c.out" 2>&1
rc_c=$?
check "a refused spec stops the fleet with exit 3" '[ "$rc_c" -eq 3 ]'
check "the refused item is reported BLOCKED" 'grep -q "^BLOCKED blocked" "$TMP/c.out"'
check "the other item was ready and still did not run" 'grep -q "^ready   clean" "$TMP/c.out" && [ ! -e "$TMP/c/fleet-out/results.jsonl" ]'
check "the fake was not called at all" '[ "$(wc -l < "$FAKE_CALLS")" -eq "$BEFORE" ]'

echo "── an oracle that rejects the right answer ──"
cp -r "$TMP/c" "$TMP/d"
for word in PINEAPPLE BANANA; do
  printf 'diff --git a/greeting.txt b/greeting.txt\nnew file mode 100644\n--- /dev/null\n+++ b/greeting.txt\n@@ -0,0 +1 @@\n+hello %s\n' "$word" > "$TMP/d/$word.patch"
done
cat > "$TMP/d/fleet.json" <<'JSON'
{"lanes": {"good": {"model": "fake/good"}},
 "items": [{"name": "solvable", "spec": "specs/good.md", "workdir": "src", "lane": "good", "reference": "PINEAPPLE.patch"},
           {"name": "unsolvable", "spec": "specs/good.md", "workdir": "src", "lane": "good", "reference": "BANANA.patch"}]}
JSON
python3 "$ROOT/bin/dispatch-fleet.py" "$TMP/d/fleet.json" --gate-only >"$TMP/d.out" 2>&1
check "the gate accepts an oracle that passes on the reference answer" 'grep -q "^ready   solvable" "$TMP/d.out"'
check "the gate blocks an oracle that rejects the reference answer" 'grep -q "^BLOCKED unsolvable" "$TMP/d.out"'
check "the model starts from the base, without the reference answer" '[ ! -e "$TMP/d/fleet-out/solvable/work/greeting.txt" ]'

echo "── keys ──"
check "the fake key reached the runner" '[ "$(grep -c " yes$" "$FAKE_CALLS")" -gt 0 ]'
check "the fake key shows in no output, results.jsonl or change.patch" '! grep -rqF "$SECRET_VALUE" "$TMP" --exclude=secrets.env'

# The finalizer of the last runs works in the background for a few seconds: let it finish before the folder goes.
for _ in $(seq 1 60); do ls "$PID_DIR"/*.meta >/dev/null 2>&1 || break; sleep 0.2; done

echo
echo "=== result: $pass PASS, $fail FAIL ($SECONDS s) ==="
[ "$fail" -eq 0 ]
