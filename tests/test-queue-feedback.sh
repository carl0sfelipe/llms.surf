#!/bin/bash
# tests/test-queue-feedback.sh — the queue failure collector and the cockpit waste endpoint.
# A fake queue exercises the six causes, the seen-list idempotency, and the waste aggregation
# (including `repeat` after three same-cause failures). No model, no network.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d /tmp/llms-surf-queue-feedback.XXXXXX)"
PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
TOKEN="tok-$(python3 -c 'import secrets; print(secrets.token_hex(12))')"
SERVER_PID=""
cleanup() {
  [ -n "$SERVER_PID" ] && kill "$SERVER_PID" 2>/dev/null
  rm -rf "$TMP"
}
trap cleanup EXIT

pass=0
fail=0
ok() { echo "  PASS: $1"; pass=$((pass + 1)); }
not() { echo "  FAIL: $1"; fail=$((fail + 1)); }
check() { if eval "$2"; then ok "$1"; else not "$1"; fi; }

Q="$TMP/queue"
UD="$TMP/usage"
UO="$TMP/uso"
mkdir -p "$UD" "$UO"
# english-ok-begin: the queue's own directory/file names and its pt-BR error and final lines
mkdir -p "$Q/respostas-beelink"
printf 'executor=glm: o opencode recusou acesso fora da pasta da tarefa\n' > "$Q/respostas-beelink/001-perm.erro.txt"
printf 'executor=glm rc=124 (124 = timeout 30m)\n' > "$Q/respostas-beelink/002-timeout.erro.txt"
printf 'executor=glm: cota da Z.ai esgotada (429)\n' > "$Q/respostas-beelink/003-quota.erro.txt"
printf '{"status":"SUCCESS","response":"only read, never finished"}\n' > "$Q/respostas-beelink/004-silent.json"
: > "$Q/respostas-beelink/005-empty.erro.txt"
printf 'executor=glm rc=1 unknown failure\n' > "$Q/respostas-beelink/006-other.erro.txt"
printf 'executor=glm rc=124 (124 = timeout 30m)\n' > "$Q/respostas-beelink/007-timeout.erro.txt"
printf 'executor=glm rc=124 (124 = timeout 30m)\n' > "$Q/respostas-beelink/008-timeout.erro.txt"
printf '{"status":"SUCCESS","response":"done. TAREFA CONCLUÍDA"}\n' > "$Q/respostas-beelink/009-done.json"
cat > "$Q/respostas-beelink/_despachos.jsonl" <<'JSONL'
{"nome":"001-perm","executor":"glm","modelo":"padrão do atalho","inicio":"2026-12-21T21:00:00Z","fim":"2026-12-21T21:01:00Z","segundos":60,"resultado":"erro"}
{"nome":"002-timeout","executor":"glm","modelo":"padrão do atalho","inicio":"2026-12-21T21:02:00Z","fim":"2026-12-21T21:04:00Z","segundos":120,"resultado":"erro"}
{"nome":"003-quota","executor":"glm","modelo":"padrão do atalho","inicio":"2026-12-21T21:05:00Z","fim":"2026-12-21T21:06:30Z","segundos":90,"resultado":"erro"}
{"nome":"004-silent","executor":"deepseek","modelo":"padrão do atalho","inicio":"2026-12-21T21:07:00Z","fim":"2026-12-21T21:07:30Z","segundos":30,"resultado":"ok"}
{"nome":"005-empty","executor":"go","modelo":"padrão do atalho","inicio":"2026-12-21T21:08:00Z","fim":"2026-12-21T21:08:10Z","segundos":10,"resultado":"erro"}
{"nome":"006-other","executor":"glm","modelo":"padrão do atalho","inicio":"2026-12-21T21:09:00Z","fim":"2026-12-21T21:09:45Z","segundos":45,"resultado":"erro"}
{"nome":"007-timeout","executor":"glm","modelo":"padrão do atalho","inicio":"2026-12-21T21:10:00Z","fim":"2026-12-21T21:12:00Z","segundos":120,"resultado":"erro"}
{"nome":"008-timeout","executor":"glm","modelo":"padrão do atalho","inicio":"2026-12-21T21:13:00Z","fim":"2026-12-21T21:15:00Z","segundos":120,"resultado":"erro"}
{"nome":"009-done","executor":"deepseek","modelo":"padrão do atalho","inicio":"2026-12-21T21:16:00Z","fim":"2026-12-21T21:17:00Z","segundos":60,"resultado":"ok"}
JSONL
# english-ok-end

echo "── queue-feedback: classification and idempotency ──"
OUT=$(ORACFIT_AGY_QUEUE="$Q" ORACFIT_USAGE_DIR="$UD" ORACFIT_USO_DIR="$UO" python3 "$ROOT/bin/queue-feedback.py")
check "collector reports 8 new failures" 'echo "$OUT" | grep -q "8 new failure"'
SUMMARY=$(python3 -c "
import json
rows=[json.loads(l) for l in open('$UD/usage.jsonl') if l.strip()]
q=[r for r in rows if r.get('source')=='queue']
causes=sorted(set((r.get('extra') or {}).get('cause') for r in q))
print(len(q), ','.join(causes))
")
check "8 queue records with the 6 causes" '[ "$SUMMARY" = "8 empty_output,other,permission,quota,silent_stop,timeout" ]'
DONE_SKIP=$(python3 -c "
import json
rows=[json.loads(l) for l in open('$UD/usage.jsonl') if l.strip()]
q=[r for r in rows if r.get('source')=='queue']
print('skipped' if all(r['task']!='009-done' for r in q) else 'LEAKED')
")
check "a completed ok dispatch is not recorded" '[ "$DONE_SKIP" = "skipped" ]'
FIXES_OK=$(python3 -c "
import json
rows=[json.loads(l) for l in open('$UD/usage.jsonl') if l.strip()]
q=[r for r in rows if r.get('source')=='queue']
assert all((r.get('extra') or {}).get('fix') for r in q), 'missing fix'
print('ok')
")
check "every record carries a suggested fix" '[ "$FIXES_OK" = "ok" ]'
OUT2=$(ORACFIT_AGY_QUEUE="$Q" ORACFIT_USAGE_DIR="$UD" ORACFIT_USO_DIR="$UO" python3 "$ROOT/bin/queue-feedback.py")
check "a second run records nothing new" 'echo "$OUT2" | grep -q "0 new failure"'

echo "── waste endpoint ──"
mkdir -p "$TMP/logs"
ORACFIT_USAGE_DIR="$UD" python3 "$ROOT/bin/oracfit-panel-server.py" --panel-dir "$ROOT/panel" \
  --logs-dir "$TMP/logs" --port "$PORT" --bind 127.0.0.1 --auth-token "$TOKEN" >"$TMP/server.log" 2>&1 &
SERVER_PID=$!
for _ in $(seq 1 50); do curl -s -o /dev/null "http://127.0.0.1:$PORT/login" && break; sleep 0.1; done
BASE="http://127.0.0.1:$PORT"
AUTH=(-H "Authorization: Bearer $TOKEN")
check "waste endpoint needs the token" '[ "$(curl -s -o /dev/null -w "%{http_code}" "$BASE/api/gui/waste")" = 401 ]'
curl -s "${AUTH[@]}" "$BASE/api/gui/waste?days=7" > "$TMP/waste.json"
WASTE_CHECK=$(python3 -c "
import json
d=json.load(open('$TMP/waste.json'))
rows=d['waste']
by={(r['executor'],r['cause']):r for r in rows}
t=by[('glm','timeout')]
p=by[('glm','permission')]
print(len(rows), t['failures'], t['repeat'], p['failures'], p['repeat'], t['minutes_lost'], bool(t['fix']))
")
check "waste endpoint aggregates by executor and cause, flags repeat" '[ "$WASTE_CHECK" = "6 3 True 1 False 6.0 True" ]'
check "subscriptions page renders the waste block" 'curl -s "${AUTH[@]}" "$BASE/subscriptions.html" | grep -q "Desperdício (7 dias)"'  # english-ok: pt-BR UI label

echo
echo "=== result: $pass PASS, $fail FAIL ==="
[ "$fail" -eq 0 ]
