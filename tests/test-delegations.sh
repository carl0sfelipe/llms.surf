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
printf '{"restante_pct":81,"semanal_pct":88,"cinco_horas_pct":81,"tokens_7_dias":42000,"maximo_agora":3,"pausa_ate":null,"renova_5h":"2026-12-21T18:37:01Z"}\n' > "$Q/respostas-beelink/_cota.json"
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
check "home links to Delegations"            'curl -s "${AUTH[@]}" "$BASE/home.html" | grep -q "href=\"delegations.html\">Abrir Delegações"'  # english-ok: pt-BR UI label
check "list needs the token"            '[ "$(curl -s -o /dev/null -w "%{http_code}" "$BASE/api/gui/delegations")" = 401 ]'
LIST=$(curl -s "${AUTH[@]}" "$BASE/api/gui/delegations")
check "list has the agy items"          'echo "$LIST" | grep -q "agy:omarchy:001-disk" && echo "$LIST" | grep -q "agy:beelink:009-hosting"'
check "list declares one source per machine" 'echo "$LIST" | grep -q "\"name\": \"agy-ponte (omarchy)\"" && echo "$LIST" | grep -q "\"name\": \"agy-ponte (beelink)\""'
check "list includes detailed quota fields" 'echo "$LIST" | python3 -c "import json,sys; d=json.load(sys.stdin); q=[s[\"quota\"] for s in d[\"sources\"] if s.get(\"machine\")==\"beelink\"][0]; assert q[\"weekly_pct\"]==88 and q[\"five_hour_pct\"]==81 and q[\"tokens_7d\"]==42000"'
check "detail endpoint needs the token"   '[ "$(curl -s -o /dev/null -w "%{http_code}" "$BASE/api/gui/delegations/agy:omarchy:001-disk")" = 401 ]'
check "detail returns request, steps and answer" 'curl -s "${AUTH[@]}" "$BASE/api/gui/delegations/agy:omarchy:001-disk" | python3 -c "import json,sys; it=json.load(sys.stdin)[\"item\"]; assert \"run df -h\" in it[\"request\"] and \"80% used\" in it[\"response\"] and len(it[\"steps\"])>=2"'
check "detail 404 on unknown task"        '[ "$(curl -s -o /dev/null -w "%{http_code}" "${AUTH[@]}" "$BASE/api/gui/delegations/agy:omarchy:missing-task")" = 404 ]'
check "detail 400 on invalid id"          '[ "$(curl -s -o /dev/null -w "%{http_code}" "${AUTH[@]}" "$BASE/api/gui/delegations/BAD!ID")" = 400 ]'
check "health endpoint needs the token"   '[ "$(curl -s -o /dev/null -w "%{http_code}" "$BASE/api/gui/health")" = 401 ]'
HEALTH_OUT=$(python3 -c "
import http.server, json, os, sys, threading
sys.path.insert(0, '$ROOT/bin')
import lib_health
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/ok':
            self.send_response(200); self.end_headers(); self.wfile.write(b'ok')
        elif self.path == '/redir':
            self.send_response(303); self.send_header('Location', '/login'); self.end_headers()
        elif self.path == '/fail':
            self.send_response(502); self.end_headers(); self.wfile.write(b'bad')
        else:
            self.send_response(404); self.end_headers()
    def log_message(self, *a): pass
srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
p = srv.server_address[1]
t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
os.environ['ORACFIT_OMARCHY_HEALTH_URL'] = f'http://127.0.0.1:{p}/ok'
os.environ['ORACFIT_OMARCHY_FALLBACK_URL'] = ''
os.environ['ORACFIT_HEALTH_TIMEOUT'] = '1.0'
os.environ['ORACFIT_HEALTH_CACHE_TTL'] = '60'
os.environ['ORACFIT_HEALTH_SITES_JSON'] = json.dumps([
    {'id': 's_ok', 'label': 's_ok', 'url': f'http://127.0.0.1:{p}/ok'},
    {'id': 's_redir', 'label': 's_redir', 'url': f'http://127.0.0.1:{p}/redir'},
    {'id': 's_fail', 'label': 's_fail', 'url': f'http://127.0.0.1:{p}/fail'},
])
os.environ['ORACFIT_GPU_REPORT'] = '$TMP/no-such-report.md'
lib_health.clear_cache()
r1 = lib_health.check('$TMP', force=False)
r2 = lib_health.check('$TMP', force=False)
with open('$TMP/RELATORIO.md', 'w') as f: f.write('# 4090 watch\nall good\n')
os.environ['ORACFIT_GPU_REPORT'] = '$TMP/RELATORIO.md'
lib_health.clear_cache()
r3 = lib_health.check('$TMP', force=True)
srv.shutdown()
by_id = {s['id']: s['online'] for s in r1['sites']}
om = [m for m in r1['machines'] if m['id']=='omarchy'][0]
print(json.dumps({
    'ok': by_id['s_ok'], 'redir': by_id['s_redir'], 'fail': by_id['s_fail'],
    'omarchy': om['online'], 'cached2': r2['cached'],
    'gpu_absent': r1['gpu_4090']['present'], 'gpu_present': r3['gpu_4090']['present'],
    'gpu_has_text': 'all good' in r3['gpu_4090']['report'],
    'online_count': r1['summary']['sites_online'],
}))
")
check "health marks 200 and 303 online, 502 offline" 'echo "$HEALTH_OUT" | python3 -c "import json,sys; d=json.load(sys.stdin); assert d[\"ok\"] and d[\"redir\"] and not d[\"fail\"] and d[\"online_count\"]==2"'
check "health probes omarchy and caches result"     'echo "$HEALTH_OUT" | python3 -c "import json,sys; d=json.load(sys.stdin); assert d[\"omarchy\"] and d[\"cached2\"]"'
check "health handles missing and present 4090 report" 'echo "$HEALTH_OUT" | python3 -c "import json,sys; d=json.load(sys.stdin); assert (not d[\"gpu_absent\"]) and d[\"gpu_present\"] and d[\"gpu_has_text\"]"'
check "mobile menu drawer present in gui.js"       'curl -s "${AUTH[@]}" "$BASE/gui.js" | grep -q "menu-toggle" && curl -s "${AUTH[@]}" "$BASE/gui.js" | grep -q "nav-backdrop"'
check "new home has machine cards, infra and task sheet" 'H=$(curl -s "${AUTH[@]}" "$BASE/home.html"); grep -q "machines-section" <<<"$H" && grep -q "infra-panel" <<<"$H" && grep -q "task-sheet-backdrop" <<<"$H"'
check "page is served"                  'curl -s "${AUTH[@]}" "$BASE/delegations.html" | grep -q "Delegações"'  # english-ok: pt-BR UI label
# english-ok-begin: asserting literal pt-BR UI strings in panel pages
check "home uses pt-BR labels"          'H=$(curl -s "${AUTH[@]}" "$BASE/home.html"); grep -q "Precisa de você" <<<"$H" && grep -q "Mostrar mais" <<<"$H" && grep -q "<h4>Pedido</h4>" <<<"$H" && grep -q "<h4>Progresso" <<<"$H" && grep -q "Resposta" <<<"$H" && grep -q "rodando" <<<"$H" && grep -q "na fila" <<<"$H" && grep -q "falhou" <<<"$H" && grep -q "concluída" <<<"$H"'
check "delegations uses pt-BR labels"   'D=$(curl -s "${AUTH[@]}" "$BASE/delegations.html"); grep -q "todas" <<<"$D" && grep -q "rodando" <<<"$D" && grep -q "na fila" <<<"$D" && grep -q "falhou" <<<"$D" && grep -q "concluídas" <<<"$D" && grep -q "sem dados desta fonte ainda" <<<"$D"'
check "delegations fixes plural and hides absent sources" 'D=$(curl -s "${AUTH[@]}" "$BASE/delegations.html"); grep -q "pluralPt(" <<<"$D" && ! grep -q "} steps" <<<"$D" && grep -q "id=\"absent-sources\"" <<<"$D" && ! grep -q "badge-warning.*absent" <<<"$D"'
check "compact counts precede task list on mobile" 'H=$(curl -s "${AUTH[@]}" "$BASE/home.html"); grep -q "mc-counts-line" <<<"$H" && curl -s "${AUTH[@]}" "$BASE/delegations.html" | grep -q "mc-counts-line"'
# english-ok-end
if [ -x /usr/bin/chromium ] && [ -d /home/beelink/.hermes/hermes-agent/node_modules/playwright ]; then
  # Separate server with no store/events files so missing sources are exercised end-to-end.
  UI_LOGS="$TMP/ui-empty-logs"; mkdir -p "$UI_LOGS"
  UI_Q="$TMP/ui-queue"; mkdir -p "$UI_Q/tarefas" "$UI_Q/respostas"  # english-ok: queue dir names
  printf 'pasta: /home/carlos/very/deep/project/path/exceeding/mobile/viewport/sub\n# Single step task\n' > "$UI_Q/tarefas/001-one-step.md"  # english-ok: queue header
  printf '# Two step task\n' > "$UI_Q/tarefas/002-two-steps.md"  # english-ok: queue dir name
  printf '{"status":"SUCCESS","response":"ok"}\n' > "$UI_Q/respostas/002-two-steps.json"  # english-ok: queue dir name
  UI_PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
  python3 "$ROOT/bin/oracfit-panel-server.py" --panel-dir "$ROOT/panel" --logs-dir "$UI_LOGS" \
    --port "$UI_PORT" --bind 127.0.0.1 --auth-token "$TOKEN" --agy-queue "$UI_Q" >>"$TMP/ui-server.log" 2>&1 &
  UI_PID=$!
  for _ in $(seq 1 50); do curl -s -o /dev/null "http://127.0.0.1:$UI_PORT/login" && break; sleep 0.1; done
  UI_OUT=$(TOKEN="$TOKEN" UI_PORT="$UI_PORT" node -e '
const { chromium } = require("/home/beelink/.hermes/hermes-agent/node_modules/playwright");
(async () => {
  const browser = await chromium.launch({ executablePath: "/usr/bin/chromium", args: ["--no-sandbox"] });
  const base = "http://127.0.0.1:" + process.env.UI_PORT;
  const results = {};
  for (const vp of [{ width: 360, height: 800 }, { width: 400, height: 800 }]) {
    const ctx = await browser.newContext({ viewport: vp, extraHTTPHeaders: { Authorization: "Bearer " + process.env.TOKEN } });
    const page = await ctx.newPage();
    for (const pg of ["/home.html", "/delegations.html"]) {
      await page.goto(base + pg, { waitUntil: "domcontentloaded" });
      await page.waitForSelector(pg === "/home.html" ? ".mc-machine" : ".dl-title-line", { timeout: 8000 });
      await page.waitForTimeout(300);
      const r = await page.evaluate(() => {
        const vw = window.innerWidth;
        const docSw = document.documentElement.scrollWidth;
        let clipped = 0;
        for (const el of document.querySelectorAll("body *")) {
          const rect = el.getBoundingClientRect();
          if (rect.width === 0 || rect.height === 0) continue;
          const st = getComputedStyle(el);
          if (st.display === "none" || st.visibility === "hidden") continue;
          if (rect.right > vw + 1) clipped++;
        }
        const txt = document.body.innerText;
        const absentEl = document.getElementById("absent-sources");
        return {
          overflow: docSw > vw,
          clipped,
          hasOneStep: /\b1 passo\b/.test(txt), // english-ok: pt-BR UI assertion
          hasTwoSteps: /\b2 passos\b/.test(txt), // english-ok: pt-BR UI assertion
          hasWrongPlural: /\b1 steps\b/i.test(txt),
          hasShortFolder: txt.includes("sub"),
          hasFullFolderVisible: txt.includes("/home/carlos/very/deep/project/path/exceeding/mobile/viewport/sub"),
          hasCutDate: /\b\d{2}:\s*$/.test(txt),
          hasCompleteDate: /\d{2}\/\d{2} \d{2}:\d{2}/.test(txt),
          absentCollapsed: absentEl ? !absentEl.open : null,
          absentBadBadge: absentEl ? Boolean(absentEl.querySelector(".badge-warning, .badge-critical")) : false,
        };
      });
      results[vp.width + pg] = r;
    }
    await ctx.close();
  }
  await browser.close();
  console.log(JSON.stringify(results));
})();
')
  kill "$UI_PID" 2>/dev/null; wait "$UI_PID" 2>/dev/null
  check "no horizontal overflow or clipping at 360/400px" 'echo "$UI_OUT" | python3 -c "import json,sys; d=json.load(sys.stdin); assert all((not v[\"overflow\"]) and v[\"clipped\"]==0 for v in d.values()), d"'
  check "rendered plural is 1 passo / 2 passos, never 1 steps" 'echo "$UI_OUT" | python3 -c "import json,sys; d=json.load(sys.stdin); v=d[\"360/delegations.html\"]; assert v[\"hasOneStep\"] and v[\"hasTwoSteps\"] and not v[\"hasWrongPlural\"], v"'  # english-ok: pt-BR test description
  check "rendered absent sources stay collapsed without warning/red" 'echo "$UI_OUT" | python3 -c "import json,sys; d=json.load(sys.stdin); v=d[\"360/delegations.html\"]; assert v[\"absentCollapsed\"] is True and not v[\"absentBadBadge\"], v"'
  check "rendered long paths shorten and dates stay complete" 'echo "$UI_OUT" | python3 -c "import json,sys; d=json.load(sys.stdin); v=d[\"360/delegations.html\"]; assert v[\"hasShortFolder\"] and not v[\"hasFullFolderVisible\"] and v[\"hasCompleteDate\"] and not v[\"hasCutDate\"], v"'
fi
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

# english-ok-begin: fixtures and checks below mirror the owner's Portuguese queue (names, headers, plans)
echo "── owner actions on queue tasks (git queue, ORACFIT_AGY_ACTIONS=1) ──"
GQ_REMOTE="$TMP/queue-remote.git"; GQ="$TMP/queue-clone"; GQ2="$TMP/queue-other"
git init -q --bare "$GQ_REMOTE"
git clone -q "$GQ_REMOTE" "$GQ" 2>/dev/null
git -C "$GQ" config user.email t@example.com; git -C "$GQ" config user.name t
mkdir -p "$GQ/tarefas-beelink" "$GQ/respostas-beelink"
printf 'pasta: ~/w\nmodelo: gemini-helium-xhigh\n# Old task\ndo it\n' > "$GQ/tarefas-beelink/020-old.md"
printf '# Broken\n' > "$GQ/tarefas-beelink/021-broken.md"
printf 'rc=1\n' > "$GQ/respostas-beelink/021-broken.erro.txt"
printf '# Busy\n' > "$GQ/tarefas-beelink/022-busy.md"
printf '{"rodando":[{"nome":"022-busy","inicio":"2026-12-21T13:47:47-0300"}]}\n' > "$GQ/respostas-beelink/_status.json"
{
  printf '{"hora":"2026-12-21T14:00:00-0300","tipo":"pensamento","conteudo":"I should read the config first"}\n'
  printf '{"ts":"2026-12-21T17:00:01Z","type":"tool","content":"read_file ~/w/config.yml"}\n'
  printf '{"ts":"2026-12-21T17:00:02Z","tipo":"comando","conteudo":"ls -la"}\n'
  printf 'not json\n'
  printf '{"ts":"2026-12-21T17:00:03Z","tipo":"arquivo","conteudo":"wrote notes.md"}\n'
  printf '{"t":"2026-12-21T15:06:45-03:00","tipo":"comando","texto":"run_command: ls /tmp","passo":2}\n'
  printf '{"t":"2026-12-21T15:06:46-03:00","tipo":"resultado","texto":"a\\nb","passo":2}\n'
} > "$GQ/respostas-beelink/022-busy.live.jsonl"
cat > "$GQ/objetivos.yml" <<'YML'
planos:
  - id: painel
    titulo: Painel e orquestracao
    meta: Ver e mandar em tudo pelo painel
    objetivos:
      - titulo: Painel
        tarefas:
          - titulo: Painel no ar
            status: a_fazer
            delegacoes: [020-old]
          - titulo: Consertar o quebrado
            status: feito
            delegacoes:
              - 021-broken
          - titulo: Rodando agora
            delegacoes: [022-busy]
          - titulo: Conector no claude.ai
            status: a_fazer
            nota: passo do Carlos
          - titulo: Liga em tarefa que nao existe
            status: feito
            delegacoes: [999-nope]
  - id: vazio
    titulo: Plano sem tarefas
    objetivos:
      - titulo: Ainda por definir
YML
git -C "$GQ" add -A; git -C "$GQ" commit -qm init; git -C "$GQ" push -q origin HEAD 2>/dev/null
PORT2=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
B2="http://127.0.0.1:$PORT2"
ORACFIT_AGY_ACTIONS=1 python3 "$ROOT/bin/oracfit-panel-server.py" --panel-dir "$ROOT/panel" --logs-dir "$LOGS" \
  --port "$PORT2" --bind 127.0.0.1 --auth-token "$TOKEN" --agy-queue "$GQ" >"$TMP/server2.log" 2>&1 &
SERVER_PID=$!
for _ in $(seq 1 50); do curl -s -o /dev/null "$B2/login" && break; sleep 0.1; done
CSRF=$(curl -s "${AUTH[@]}" "$B2/api/gui/csrf" | python3 -c "import json,sys; print(json.load(sys.stdin)['token'])")
act() {  # act <json> [extra curl args...] -> "<http code> <body>"
  local body="$1"; shift
  curl -s -w ' %{http_code}' -X POST "${AUTH[@]}" -H "Content-Type: application/json" "$@" "$B2/api/gui/delegations/action" -d "$body"
}
remote_files() { git -C "$GQ_REMOTE" ls-tree -r --name-only HEAD; }
check "csrf endpoint says actions are on"     'curl -s "${AUTH[@]}" "$B2/api/gui/csrf" | grep -q "\"actions_enabled\": true"'
check "action without csrf token is refused"   'act "{\"id\":\"agy:beelink:020-old\",\"action\":\"retry\"}" | grep -q " 403$"'
check "action with a wrong csrf token is refused" 'act "{\"id\":\"agy:beelink:020-old\",\"action\":\"retry\"}" -H "X-CSRF-Token: nope" | grep -q " 403$"'
check "action from another site is refused"    'act "{\"id\":\"agy:beelink:020-old\",\"action\":\"retry\"}" -H "X-CSRF-Token: $CSRF" -H "Origin: https://evil.example" | grep -q " 403$"'
check "discard needs confirm"                  'act "{\"id\":\"agy:beelink:020-old\",\"action\":\"discard\"}" -H "X-CSRF-Token: $CSRF" | grep -q "needs confirm"'
check "discard refused while running"          'act "{\"id\":\"agy:beelink:022-busy\",\"action\":\"discard\",\"confirm\":true}" -H "X-CSRF-Token: $CSRF" | grep -q "running"'
check "retry without an error is refused"      'act "{\"id\":\"agy:beelink:020-old\",\"action\":\"retry\"}" -H "X-CSRF-Token: $CSRF" | grep -q "no error to retry"'
check "unknown id is refused"                  'act "{\"id\":\"agy:beelink:../../etc\",\"action\":\"retry\"}" -H "X-CSRF-Token: $CSRF" | grep -q " 400$"'
check "retry removes the error file and pushes" 'act "{\"id\":\"agy:beelink:021-broken\",\"action\":\"retry\"}" -H "X-CSRF-Token: $CSRF" | grep -q "\"pushed\": true" && ! remote_files | grep -q "021-broken.erro.txt"'
MSG=$(act "{\"id\":\"agy:beelink:020-old\",\"action\":\"message\",\"text\":\"Now also check the logs.\"}" -H "X-CSRF-Token: $CSRF")
check "message creates a numbered task on the same queue" 'echo "$MSG" | grep -q "\"new_task\": \"agy:beelink:023-msg-020-old\"" && remote_files | grep -q "tarefas-beelink/023-msg-020-old.md"'
check "message keeps folder and model and quotes the text" 'git -C "$GQ_REMOTE" show HEAD:tarefas-beelink/023-msg-020-old.md | head -2 | grep -q "pasta: ~/w" && git -C "$GQ_REMOTE" show HEAD:tarefas-beelink/023-msg-020-old.md | grep -q "Now also check the logs."'
check "discard moves the file, never deletes"  'act "{\"id\":\"agy:beelink:020-old\",\"action\":\"discard\",\"confirm\":true}" -H "X-CSRF-Token: $CSRF" | grep -q "descartadas/tarefas-beelink/020-old.md" && remote_files | grep -q "^descartadas/tarefas-beelink/020-old.md$" && ! remote_files | grep -q "^tarefas-beelink/020-old.md$"'
check "every action that reached the queue is in the ledger" '[ "$(grep -c "\"action\"" "$LOGS/delegation-actions.jsonl")" -ge 6 ] && grep -q "\"ok\": false" "$LOGS/delegation-actions.jsonl"'
git clone -q "$GQ_REMOTE" "$GQ2" 2>/dev/null
check "another machine pulls the changes"      '[ -f "$GQ2/tarefas-beelink/023-msg-020-old.md" ] && [ -f "$GQ2/descartadas/tarefas-beelink/020-old.md" ]'

echo "── live feed ──"
LIVE=$(curl -s "${AUTH[@]}" "$B2/api/gui/live?id=agy:beelink:022-busy&offset=0")
check "live feed reads every whole line"       'echo "$LIVE" | python3 -c "import json,sys; d=json.load(sys.stdin); print([e[\"kind\"] for e in d[\"events\"]])" | grep -q "thinking.*tool.*command.*text.*file"'
check "queue runner format (t, tipo, texto) is read" 'echo "$LIVE" | grep -q "\"ts\": \"2026-12-21T18:06:45Z\", \"kind\": \"command\", \"text\": \"run_command: ls /tmp\"" && echo "$LIVE" | grep -q "\"kind\": \"result\""'
check "live feed converts local time to UTC"   'echo "$LIVE" | grep -q "2026-12-21T17:00:00Z"'
check "live feed knows the task is running"    'echo "$LIVE" | grep -q "\"state\": \"running\""'
OFF=$(echo "$LIVE" | python3 -c "import json,sys; print(json.load(sys.stdin)['offset'])")
printf '{"ts":"2026-12-21T17:00:04Z","tipo":"texto","conteudo":"half' >> "$GQ/respostas-beelink/022-busy.live.jsonl"
check "a half-written line is not sent yet"    'curl -s "${AUTH[@]}" "$B2/api/gui/live?id=agy:beelink:022-busy&offset=$OFF" | grep -q "\"events\": \[\]"'
printf ' done"}\n' >> "$GQ/respostas-beelink/022-busy.live.jsonl"
check "only new events after the offset"       'curl -s "${AUTH[@]}" "$B2/api/gui/live?id=agy:beelink:022-busy&offset=$OFF" | python3 -c "import json,sys; d=json.load(sys.stdin); print(len(d[\"events\"]), d[\"events\"][0][\"text\"])" | grep -qx "1 half done"'
check "a task without a live file says so"     'curl -s "${AUTH[@]}" "$B2/api/gui/live?id=agy:beelink:021-broken" | grep -q "\"present\": false"'
check "live feed needs the token"              '[ "$(curl -s -o /dev/null -w "%{http_code}" "$B2/api/gui/live?id=agy:beelink:022-busy")" = 401 ]'
check "running task carries its last actions"  'curl -s "${AUTH[@]}" "$B2/api/gui/delegations" | python3 -c "import json,sys; d=json.load(sys.stdin); it=[i for i in d[\"items\"] if i[\"id\"]==\"agy:beelink:022-busy\"][0]; print(it[\"live_tail\"][-1][\"text\"])" | grep -qx "half done"'
check "home lists the running task with its tail" 'curl -s "${AUTH[@]}" "$B2/api/gui/home" | grep -q "half done"'
check "task page and tools are served"         'curl -s "${AUTH[@]}" "$B2/task.html" | grep -q "task-tools.js" && curl -s "${AUTH[@]}" "$B2/task-tools.js" | grep -q "api/gui/live"'

echo "── objectives ──"
OBJ=$(curl -s "${AUTH[@]}" "$B2/api/gui/objectives")
obj_state() { echo "$OBJ" | python3 -c "import json,sys; d=json.load(sys.stdin); print([t['state'] for p in d['plans'] for o in p['objectives'] for t in o['tasks'] if t['title']==sys.argv[1]][0])" "$1"; }
check "objectives file is read"                'echo "$OBJ" | grep -q "\"present\": true"'
check "discarded link falls back to the written state" '[ "$(obj_state "Painel no ar")" = todo ]'
check "linked task that is queued again shows queued" '[ "$(obj_state "Consertar o quebrado")" = queued ]'
check "linked running task shows doing"        '[ "$(obj_state "Rodando agora")" = doing ]'
check "unlinked task keeps the written state"  '[ "$(obj_state "Conector no claude.ai")" = todo ]'
check "link to a missing task is flagged, state kept" 'echo "$OBJ" | grep -q "\"name\": \"999-nope\", \"found\": false" && [ "$(obj_state "Liga em tarefa que nao existe")" = done ]'
check "progress per plan"                      'echo "$OBJ" | python3 -c "import json,sys; p=json.load(sys.stdin)[\"plans\"][0]; print(p[\"done\"], p[\"total\"], p[\"progress_pct\"])" | grep -qx "1 5 20"'
check "plan without tasks is kept"             'echo "$OBJ" | grep -q "Plano sem tarefas"'
check "objectives page and menu link"          'curl -s "${AUTH[@]}" "$B2/objectives.html" | grep -q "api/gui/objectives" && curl -s "${AUTH[@]}" "$B2/gui.js" | grep -q "objectives.html" && curl -s "${AUTH[@]}" "$B2/home.html" | grep -q "href=\"objectives.html\""'
printf 'planos:\n  - titulo: [broken\n' > "$TMP/badq.yml"
check "works without PyYAML too"               'python3 -c "
import sys, builtins; sys.path.insert(0, \"$ROOT/bin\")
real = builtins.__import__
def no_yaml(name, *a, **k):
    if name == \"yaml\": raise ImportError(name)
    return real(name, *a, **k)
builtins.__import__ = no_yaml
import lib_objectives as lo
d = lo.build(\"$GQ\", \"$LOGS\")
print(len(d[\"plans\"]), d[\"plans\"][0][\"total\"])" | grep -qx "2 5"'
kill "$SERVER_PID" 2>/dev/null; wait "$SERVER_PID" 2>/dev/null; SERVER_PID=""
check "actions stay off without ORACFIT_AGY_ACTIONS" 'grep -q "actions_enabled: bool = os.environ.get(\"ORACFIT_AGY_ACTIONS\") == \"1\"" "$ROOT/bin/oracfit-panel-server.py"'
# english-ok-end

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

echo "-- llms-delegate: pay-per-use engines recorded in the panel --"
LD="$TMP/ld"; mkdir -p "$LD/logs" "$LD/w"
UD="$TMP/usage"; UO="$TMP/uso"; mkdir -p "$UD" "$UO"
printf '# task\n## Oracle\ntest -f done.txt\n' > "$LD/spec.md"
cat > "$LD/fake.sh" <<'FAKE'
#!/bin/bash
echo '{"type":"tool_use","part":{"type":"tool","tool":"write","state":{"title":"done.txt"}}}'
echo '{"type":"step_finish","part":{"tokens":{"input":100,"output":20},"cost":0.0012}}'
echo "leak attempt $DEEPSEEK_API_KEY"
[ "${FAKE_SKIP:-}" = 1 ] || touch done.txt
FAKE
chmod +x "$LD/fake.sh"
printf 'DEEPSEEK_API_KEY=sk-delegate-test-123456\n' > "$LD/secrets.env"
DID=$(ORACFIT_SECRETS_FILE="$LD/secrets.env" ENGINE_CMD="$LD/fake.sh" ORACFIT_USAGE_DIR="$UD" ORACFIT_USO_DIR="$UO" \
  python3 "$ROOT/bin/llms-delegate.py" --engine ds \
  --title "fixture task" --spec "$LD/spec.md" --workdir "$LD/w" --logs-dir "$LD/logs" --oracle "test -f done.txt")
check "llms-delegate opens an item with engine and model" 'grep -q "\"agent\": \"DeepSeek API\", \"model\": \"deepseek/deepseek-flash\"" "$LD/logs/delegations.jsonl"'
check "llms-delegate records tools, tokens and cost"      'grep -q "tool write" "$LD/logs/delegations.jsonl" && grep -q "120 tokens, US\$ 0.0012" "$LD/logs/delegations.jsonl"'
check "llms-delegate: oracle passed means done"           'grep -q "\"id\": \"$DID\", \"state\": \"done\"" "$LD/logs/delegations.jsonl"'
check "llms-delegate never writes the key"                '! grep -q "sk-delegate-test" "$LD/logs/delegations.jsonl"'
rm -f "$LD/w/done.txt"
DID2=$(FAKE_SKIP=1 ORACFIT_SECRETS_FILE="$LD/secrets.env" ENGINE_CMD="$LD/fake.sh" ORACFIT_USAGE_DIR="$UD" ORACFIT_USO_DIR="$UO" \
  python3 "$ROOT/bin/llms-delegate.py" --engine ds \
  --title "fixture fail" --spec "$LD/spec.md" --workdir "$LD/w" --logs-dir "$LD/logs" --oracle "test -f done.txt")
check "llms-delegate: failed oracle means failed"         'grep -q "\"id\": \"$DID2\", \"state\": \"failed\"" "$LD/logs/delegations.jsonl"'
DID3=$(ORACFIT_SECRETS_FILE="$LD/none.env" ORACFIT_USAGE_DIR="$UD" ORACFIT_USO_DIR="$UO" python3 "$ROOT/bin/llms-delegate.py" --engine glm \
  --title "no key" --spec "$LD/spec.md" --workdir "$LD/w" --logs-dir "$LD/logs")
check "llms-delegate without a key fails and says where"  'grep -q "no ZAI_API_KEY in the panel" "$LD/logs/delegations.jsonl"'
check "llms-delegate emits usage on success and failure, never the key" 'python3 -c "
import json
rows=[json.loads(l) for l in open(\"$UD/usage.jsonl\") if l.strip()]
dlg=[r for r in rows if r.get(\"source\")==\"delegate\"]
assert any(r.get(\"result\")==\"success\" for r in dlg), dlg
assert any(r.get(\"result\")==\"failure\" for r in dlg), dlg
for r in dlg:
    e=r.get(\"extra\") or {}
    assert {\"engine\",\"model\",\"seconds\",\"tokens\",\"cost\",\"error\"} <= set(e), e
data=open(\"$UD/usage.jsonl\").read()
assert \"sk-delegate-test\" not in data
print(\"ok\")
"'

echo
echo "=== result: $pass PASS, $fail FAIL ==="
[ "$fail" -eq 0 ]
