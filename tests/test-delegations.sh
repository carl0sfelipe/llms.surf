#!/bin/bash
# tests/test-delegations.sh — Delegations to-do list, the llms.surf MCP connector, and the
# antigravity adapter (with a fake `agy`). No model, no network: everything runs on 127.0.0.1.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d /tmp/llms-surf-delegations.XXXXXX)"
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

echo "── delegations: agy queue reader ──"
Q="$TMP/queue"
# english-ok-begin: the queue's own directory names, header keys and error file name
mkdir -p "$Q/tarefas" "$Q/respostas"
printf 'modelo: gemini-helium-xhigh\n# Check disk space\nrun df -h\n' > "$Q/tarefas/001-disk.md"
printf '{"status":"SUCCESS","response":"80%% used","duration_seconds":6.7,"usage":{"total_tokens":10}}\n' > "$Q/respostas/001-disk.json"
printf '# Waiting task\n' > "$Q/tarefas/002-wait.md"
printf 'pasta: /nope\n# Broken task\n' > "$Q/tarefas/003-broken.md"
printf 'pasta does not exist\n' > "$Q/respostas/003-broken.erro.txt"
mkdir -p "$Q/tarefas-beelink" "$Q/respostas-beelink"
printf '# Research hosting\n' > "$Q/tarefas-beelink/009-hosting.md"
printf '# Waiting on beelink\n' > "$Q/tarefas-beelink/010-wait.md"
printf '# Finished on beelink\n' > "$Q/tarefas-beelink/011-done.md"
printf '{"status":"SUCCESS","response":"ok","ponte_fim":"2026-12-21T13:44:44-0300"}\n' > "$Q/respostas-beelink/011-done.json"
printf '{"rodando":[{"nome":"009-hosting","inicio":"2026-12-21T13:47:47-0300"}],"fila":["010-wait"]}\n' > "$Q/respostas-beelink/_status.json"
printf '{"restante_pct":81,"maximo_agora":3,"pausa_ate":null,"renova_5h":"2026-12-21T18:37:01Z"}\n' > "$Q/respostas-beelink/_cota.json"
# english-ok-end
Q_BEFORE=$(cd "$Q" && find . -type f -exec sha1sum {} + | sort)

LOGS="$TMP/work/.dispatch/logs"
mkdir -p "$LOGS"
OUT=$(python3 -c "
import sys, json; sys.path.insert(0, '$ROOT/bin')
import lib_delegations as dl
d = dl.build('$LOGS', '$Q')
print(json.dumps({it['id']: [it['state'], it['model'], it['title'], it['updated_at']] for it in d['items']}))
print(json.dumps({s['name']: (s.get('quota') or {}).get('left_pct') for s in d['sources']}))
")
check "done item from a json answer"    'echo "$OUT" | grep -q "\"agy:omarchy:001-disk\": \[\"done\", \"gemini-helium-xhigh\", \"Check disk space\""'
check "queued item without an answer"   'echo "$OUT" | grep -q "\"agy:omarchy:002-wait\": \[\"queued\""'
check "failed item from the error file" 'echo "$OUT" | grep -q "\"agy:omarchy:003-broken\": \[\"failed\""'
check "second machine: running from _status.json, start time in UTC" 'echo "$OUT" | grep -q "\"agy:beelink:009-hosting\": \[\"running\", \"gemini-helium-high\", \"Research hosting\", \"2026-12-21T16:47:47Z\"\]"'
check "second machine: queued"          'echo "$OUT" | grep -q "\"agy:beelink:010-wait\": \[\"queued\""'
check "second machine: done at ponte_fim" 'echo "$OUT" | grep -q "\"agy:beelink:011-done\": \[\"done\", \"gemini-helium-high\", \"Finished on beelink\", \"2026-12-21T16:44:44Z\"\]"'
check "quota per machine in the sources" 'echo "$OUT" | grep -q "\"agy-ponte (beelink)\": 81"'
check "status files are not tasks"     '! echo "$OUT" | grep -q "_status"'
check "queue left untouched"            '[ "$Q_BEFORE" = "$(cd "$Q" && find . -type f -exec sha1sum {} + | sort)" ]'

echo "── delegations: store + dispatch events ──"
OUT=$(python3 -c "
import sys, json; sys.path.insert(0, '$ROOT/bin')
import lib_delegations as dl
c = dl.create('$LOGS', 'Write the report', 'claude', 'opus', state='running')
dl.add_step('$LOGS', c['id'], 'read the inputs')
dl.add_step('$LOGS', c['id'], 'the numbers do not add up', kind='thinking')
dl.set_state('$LOGS', c['id'], 'done', 'report written')
d = dl.append('$LOGS', {'op': 'create', 'id': 'd-linked', 'title': 'Linked run', 'agent': 'stub', 'task': 'dlg-x'})
it = dl.get('$LOGS', c['id'])
print(it['state'], len(it['steps']), len(it['thinking']), it['summary'])
")
check "track/step/finish fold"          '[ "$OUT" = "done 3 1 report written" ]'
cat >> "$LOGS/events.jsonl" <<'EOF'
{"v":1,"ts":"2099-01-01T00:00:01+00:00","run_id":"r1","type":"run_started","mode":"normal","task":"dlg-x","model_id":"tier:cheap"}
{"v":1,"ts":"2099-01-01T00:00:02+00:00","run_id":"r1","type":"thinking","detail":"looking at the spec"}
{"v":1,"ts":"2099-01-01T00:00:03+00:00","run_id":"r1","type":"oracle_result","exit":"0","attempt":"1"}
{"v":1,"ts":"2099-01-01T00:00:04+00:00","run_id":"r1","type":"run_finished","status":"pass"}
not json at all
EOF
OUT=$(python3 -c "
import sys; sys.path.insert(0, '$ROOT/bin')
import lib_delegations as dl
it = dl.get('$LOGS', 'd-linked')
print(it['state'], it['run_id'], it['thinking'][-1]['text'])
")
check "dispatch run linked by task"     '[ "$OUT" = "done r1 looking at the spec" ]'

echo "── panel server: /api/gui/delegations + /mcp ──"
python3 "$ROOT/bin/oracfit-panel-server.py" --panel-dir "$ROOT/panel" --logs-dir "$LOGS" \
  --port "$PORT" --bind 127.0.0.1 --auth-token "$TOKEN" --agy-queue "$Q" >"$TMP/server.log" 2>&1 &
SERVER_PID=$!
for _ in $(seq 1 50); do curl -s -o /dev/null "http://127.0.0.1:$PORT/login" && break; sleep 0.1; done
BASE="http://127.0.0.1:$PORT"
AUTH=(-H "Authorization: Bearer $TOKEN")
rpc() {  # rpc <url> <json>
  curl -s -X POST -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' "$1" -d "$2"
}

head_code() { curl -s -o /dev/null -I -w "%{http_code}" "$@"; }
check "HEAD / without token redirects to login"       '[ "$(head_code "$BASE/")" = 303 ]'
check "HEAD page without token redirects to login"    '[ "$(head_code "$BASE/delegations.html")" = 303 ]'
check "HEAD logs without token is refused"            '[ "$(head_code "$BASE/logs/delegations.jsonl")" = 401 ]'
check "HEAD api without token is refused"             '[ "$(head_code "$BASE/api/gui/delegations")" = 401 ]'
check "HEAD mcp without token is refused"             '[ "$(head_code "$BASE/mcp")" = 401 ]'
check "HEAD login page stays open"                    '[ "$(head_code "$BASE/login")" != 401 ]'
check "HEAD page with token works"                    '[ "$(head_code "${AUTH[@]}" "$BASE/delegations.html")" = 200 ]'
loc() { curl -s -o /dev/null -w "%{redirect_url}" "$@"; }
check "GET page without token keeps the page in next" '[ "$(loc "$BASE/delegations.html")" = "$BASE/login?next=%2Fdelegations.html" ]'
check "HEAD page without token keeps it too"           'curl -s -I "$BASE/delegations.html" | grep -qi "^location: /login?next=%2Fdelegations.html"'
login_next() {  # login_next <next> -> the "next" the server answers
  curl -s -X POST -H "Content-Type: application/json" "$BASE/login" \
    -d "{\"token\":\"$TOKEN\",\"next\":$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$1")}" |
    python3 -c "import json,sys; print(json.load(sys.stdin)[\"next\"])"
}
check "login returns to the page asked for"  '[ "$(login_next /delegations.html)" = /delegations.html ]'
check "login keeps a local query"            '[ "$(login_next "/index.html?run=abc")" = "/index.html?run=abc" ]'
for bad in "https://evil.example/x" "//evil.example/x" "/\\evil.example" "/../etc/passwd" "/login" "javascript:alert(1)" "/a b" ""; do
  check "login refuses next=$bad"            '[ "$(login_next "$bad")" = /home.html ]'
done
check "signed-in /login?next= goes to that page" '[ "$(loc "${AUTH[@]}" "$BASE/login?next=%2Fdelegations.html")" = "$BASE/delegations.html" ]'
check "signed-in /login?next= never leaves the panel" '[ "$(loc "${AUTH[@]}" "$BASE/login?next=%2F%2Fevil.example")" = "$BASE/home.html" ]'
check "wrong token gets no next"             '[ "$(curl -s -o /dev/null -w "%{http_code}" -X POST -H "Content-Type: application/json" "$BASE/login" -d "{\"token\":\"nope-nope-nope-nope\",\"next\":\"/delegations.html\"}")" = 401 ]'
HOME_JSON=$(curl -s "${AUTH[@]}" "$BASE/api/gui/home")
home_has() { echo "$HOME_JSON" | python3 -c "import json,sys; d=json.load(sys.stdin); print(' '.join(sorted(x['id']+'='+x['state'] for x in d.get('active_delegations', []))))"; }
check "home lists running agent tasks"       'home_has | grep -q "agy:beelink:009-hosting=running"'
check "home lists queued agent tasks"        'home_has | grep -q "agy:beelink:010-wait=queued" && home_has | grep -q "agy:omarchy:002-wait=queued"'
check "home leaves out finished tasks"       '! home_has | grep -q "011-done\|001-disk\|003-broken"'
check "home counts agent tasks as live"      'curl -s "${AUTH[@]}" "$BASE/home.html" | grep -q "active_delegations"'
if ! kill -0 "$SERVER_PID" 2>/dev/null; then echo "  server stopped; its log:"; tail -40 "$TMP/server.log"; fi
echo "── session: 30 days, survives a restart, password managers, sign out ──"
LOGIN_H=$(curl -s -D - -o /dev/null -X POST -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "username=painel" --data-urlencode "password=$TOKEN" --data-urlencode "next=/delegations.html" "$BASE/login")
COOKIE=$(echo "$LOGIN_H" | tr -d '\r' | sed -n 's/^[Ss]et-[Cc]ookie: oracfit_auth=\([^;]*\).*/\1/p')
check "form login answers 303 to the page asked for" 'echo "$LOGIN_H" | tr -d "\r" | grep -qi "^location: /delegations.html$"'
check "session cookie is Lax, HttpOnly, 30 days"     'echo "$LOGIN_H" | grep -i "^set-cookie" | grep -q "HttpOnly; SameSite=Lax; Max-Age=2592000"'
check "cookie never carries the token"               '[ -n "$COOKIE" ] && [ "$COOKIE" != "$TOKEN" ] && ! echo "$COOKIE" | grep -q "$TOKEN"'
check "session cookie opens pages"                   '[ "$(curl -s -o /dev/null -w "%{http_code}" -H "Cookie: oracfit_auth=$COOKIE" "$BASE/delegations.html")" = 200 ]'
check "Secure behind https"                          'curl -s -D - -o /dev/null -X POST -H "X-Forwarded-Proto: https" -H "Content-Type: application/x-www-form-urlencoded" --data-urlencode "password=$TOKEN" "$BASE/login" | grep -i "^set-cookie" | grep -q "; Secure"'
BAD_H=$(curl -s -D - -o /dev/null -X POST -H "Content-Type: application/x-www-form-urlencoded" --data-urlencode "password=wrong-wrong-wrong-1" --data-urlencode "next=/delegations.html" "$BASE/login")
check "wrong form password: back to login, no cookie" 'echo "$BAD_H" | tr -d "\r" | grep -qi "^location: /login?error=1&next=%2Fdelegations.html$" && ! echo "$BAD_H" | grep -qi "^set-cookie"'
check "form login refuses an outside next"           'curl -s -D - -o /dev/null -X POST -H "Content-Type: application/x-www-form-urlencoded" --data-urlencode "password=$TOKEN" --data-urlencode "next=//evil.example" "$BASE/login" | tr -d "\r" | grep -qi "^location: /home.html$"'
check "login page is a real form for password managers" 'P=$(curl -s "$BASE/login"); echo "$P" | grep -q "method=\"post\" action=\"/login\"" && echo "$P" | grep -q "autocomplete=\"username\"" && echo "$P" | grep -q "type=\"password\" id=\"t\" name=\"password\" autocomplete=\"current-password\""'
OLD=$(python3 -c "
import sys, hmac, hashlib, time; sys.argv=['x']
token='$TOKEN'; exp=int(time.time())+5*24*3600
key=hashlib.sha256(b'llms-surf-session:'+token.encode()).digest()
print(f'v1.{exp}.'+hmac.new(key, f'v1.{exp}'.encode(), hashlib.sha256).hexdigest())")
check "an older session is renewed when used"        'curl -s -D - -o /dev/null -H "Cookie: oracfit_auth=$OLD" "$BASE/delegations.html" | grep -i "^set-cookie" | grep -q "Max-Age=2592000"'
EXPIRED="v1.1000.$(printf '0%.0s' $(seq 1 64))"
check "expired or forged session is refused"         '[ "$(curl -s -o /dev/null -w "%{http_code}" -H "Cookie: oracfit_auth=$EXPIRED" "$BASE/api/gui/delegations")" = 401 ]'
check "old raw-token cookie still works and is swapped" 'curl -s -D - -o /dev/null -H "Cookie: oracfit_auth=$TOKEN" "$BASE/delegations.html" | grep -i "^set-cookie" | grep -q "oracfit_auth=v1\."'
LOGOUT_H=$(curl -s -D - -o /dev/null -H "Cookie: oracfit_auth=$COOKIE" "$BASE/logout")
check "sign out clears the cookie"                   'echo "$LOGOUT_H" | grep -i "^set-cookie" | grep -q "oracfit_auth=; .*Max-Age=0" && echo "$LOGOUT_H" | tr -d "\r" | grep -qi "^location: /login$"'
check "sidebar has Sign out"                         'curl -s "${AUTH[@]}" "$BASE/gui.js" | grep -q "href=\"/logout\""'
kill "$SERVER_PID" 2>/dev/null; wait "$SERVER_PID" 2>/dev/null
python3 "$ROOT/bin/oracfit-panel-server.py" --panel-dir "$ROOT/panel" --logs-dir "$LOGS" \
  --port "$PORT" --bind 127.0.0.1 --auth-token "$TOKEN" --agy-queue "$Q" >>"$TMP/server.log" 2>&1 &
SERVER_PID=$!
for _ in $(seq 1 50); do curl -s -o /dev/null "$BASE/login" && break; sleep 0.1; done
check "session survives a server restart"            '[ "$(curl -s -o /dev/null -w "%{http_code}" -H "Cookie: oracfit_auth=$COOKIE" "$BASE/delegations.html")" = 200 ]'
check "home links to Delegations"            'curl -s "${AUTH[@]}" "$BASE/home.html" | grep -q "href=\"delegations.html\">Open Delegations"'
check "list needs the token"            '[ "$(curl -s -o /dev/null -w "%{http_code}" "$BASE/api/gui/delegations")" = 401 ]'
LIST=$(curl -s "${AUTH[@]}" "$BASE/api/gui/delegations")
check "list has the agy items"          'echo "$LIST" | grep -q "agy:omarchy:001-disk" && echo "$LIST" | grep -q "agy:beelink:009-hosting"'
check "list declares one source per machine" 'echo "$LIST" | grep -q "\"name\": \"agy-ponte (omarchy)\"" && echo "$LIST" | grep -q "\"name\": \"agy-ponte (beelink)\""'
check "page is served"                  'curl -s "${AUTH[@]}" "$BASE/delegations.html" | grep -q "Delegations"'
check "mcp without token is refused"    '[ "$(curl -s -o /dev/null -w "%{http_code}" -X POST -H "Content-Type: application/json" "$BASE/mcp" -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"ping\"}")" = 401 ]'
check "mcp with a wrong path token"     '[ "$(curl -s -o /dev/null -w "%{http_code}" -X POST -H "Content-Type: application/json" "$BASE/mcp/wrong-token-1234567" -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"ping\"}")" = 401 ]'
MCP="$BASE/mcp/$TOKEN"
INIT=$(rpc "$MCP" '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"t","version":"0"}}}')
check "initialize"                      'echo "$INIT" | grep -q "\"name\": \"llms-surf\""'
check "notification gets 202"           '[ "$(curl -s -o /dev/null -w "%{http_code}" -X POST -H "Content-Type: application/json" "$MCP" -d "{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}")" = 202 ]'
TOOLS=$(rpc "$MCP" '{"jsonrpc":"2.0","id":2,"method":"tools/list"}')
check "six tools listed"                '[ "$(echo "$TOOLS" | python3 -c "import json,sys; print(len(json.load(sys.stdin)[\"result\"][\"tools\"]))")" = 6 ]'
TRACK=$(rpc "$MCP" '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"track","arguments":{"title":"Cloud thread work","agent":"claude (cloud)"}}}')
DID=$(echo "$TRACK" | python3 -c "import json,sys; print(json.load(sys.stdin)['result']['structuredContent']['id'])")
check "track returns an id"             'echo "$DID" | grep -q "^d-"'
rpc "$MCP" "{\"jsonrpc\":\"2.0\",\"id\":4,\"method\":\"tools/call\",\"params\":{\"name\":\"step\",\"arguments\":{\"id\":\"$DID\",\"text\":\"weighing two options\",\"kind\":\"thinking\"}}}" >/dev/null
rpc "$MCP" "{\"jsonrpc\":\"2.0\",\"id\":5,\"method\":\"tools/call\",\"params\":{\"name\":\"finish\",\"arguments\":{\"id\":\"$DID\",\"ok\":true,\"summary\":\"shipped\"}}}" >/dev/null
EV=$(rpc "$MCP" "{\"jsonrpc\":\"2.0\",\"id\":6,\"method\":\"tools/call\",\"params\":{\"name\":\"events\",\"arguments\":{\"id\":\"$DID\"}}}")
check "events show the reasoning"       'echo "$EV" | grep -q "weighing two options"'
check "finished item is done"           'curl -s "${AUTH[@]}" "$BASE/api/gui/delegations" | python3 -c "import json,sys; d=json.load(sys.stdin); print([i[\"state\"] for i in d[\"items\"] if i[\"id\"]==\"$DID\"][0])" | grep -qx done'
BAD=$(rpc "$MCP" '{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"step","arguments":{"id":"d-nope","text":"x"}}}')
check "unknown id is a tool error"      'echo "$BAD" | grep -q "\"isError\": true"'
DLG=$(rpc "$MCP" '{"jsonrpc":"2.0","id":8,"method":"tools/call","params":{"name":"delegate","arguments":{"title":"t","spec":"# x\n## Oracle\ntrue","adapter":"stub"}}}')
check "delegate refused without --enable-dispatch" 'echo "$DLG" | grep -q "dispatch is off"'
check "token never logged"              '! grep -q "$TOKEN" "$TMP/server.log"'
kill "$SERVER_PID" 2>/dev/null; wait "$SERVER_PID" 2>/dev/null; SERVER_PID=""

echo "── antigravity adapter (fake agy) ──"
FAKE="$TMP/agy"
cat > "$FAKE" <<'EOF'
#!/bin/bash
# fake agy: echoes its args to a file and answers like the real one
printf '%s\n' "$@" > "$FAKE_ARGS"
if [ "${FAKE_MODE:-ok}" = "fail" ]; then
  echo '{"status":"FAILURE","response":"could not","usage":{}}'; exit 0
fi
echo '{"conversation_id":"c1","status":"SUCCESS","response":"line one\nline two","duration_seconds":1.5,"num_turns":1,"usage":{"input_tokens":10,"output_tokens":5,"thinking_tokens":3}}'
EOF
chmod +x "$FAKE"
REG="$TMP/registry.json"
echo '{"models":[{"id":"gemini-helium-high","cli_hints":{"agy":"gemini-helium-high"}},{"id":"other","cli_hints":{"opencode":"x/other"}}]}' > "$REG"
echo "# spec" > "$TMP/spec.md"
RUN="$ROOT/adapters/antigravity/runner.sh"
OUT=$(AGY_BIN="$FAKE" FAKE_ARGS="$TMP/args" MODEL_REGISTRY="$REG" ORACFIT_COST_FILE="$TMP/cost" bash "$RUN" gemini-helium-high "$TMP/spec.md" 2>/dev/null); RC=$?
check "runner exit 0 on SUCCESS"        '[ "$RC" = 0 ]'
check "runner prints the response"      'echo "$OUT" | grep -q "line two"'
check "runner passes the model hint"    'grep -qx "gemini-helium-high" "$TMP/args"'
check "no skip-permissions by default"  '! grep -q dangerously "$TMP/args"'
check "cost line written"               'grep -q "\"thinking_tok\": 3" "$TMP/cost"'
AGY_BIN="$FAKE" FAKE_ARGS="$TMP/args" MODEL_REGISTRY="$REG" DISPATCH_UNSAFE=1 bash "$RUN" gemini-helium-high "$TMP/spec.md" >/dev/null 2>&1
check "DISPATCH_UNSAFE=1 skips prompts"  'grep -q dangerously-skip-permissions "$TMP/args"'
AGY_BIN="$FAKE" FAKE_ARGS="$TMP/args" FAKE_MODE=fail MODEL_REGISTRY="$REG" bash "$RUN" gemini-helium-high "$TMP/spec.md" >/dev/null 2>&1; RC=$?
check "status FAILURE exits 1"          '[ "$RC" = 1 ]'
AGY_BIN="$FAKE" FAKE_ARGS="$TMP/args" MODEL_REGISTRY="$REG" bash "$RUN" other "$TMP/spec.md" >/dev/null 2>&1; RC=$?
check "model without cli_hints.agy exits 3" '[ "$RC" = 3 ]'

echo
echo "=== result: $pass PASS, $fail FAIL ==="
[ "$fail" -eq 0 ]
