#!/bin/bash
# tests/test-pacing.sh — Pacing Governor phases 1-2: the math (tests/test_pacing.py), the cockpit API
# and page, and the provider keys screen (value never echoed, file 0600, audit without values).
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d /tmp/llms-surf-pacing.XXXXXX)"
SERVER_PID=""
cleanup() { [ -n "$SERVER_PID" ] && kill "$SERVER_PID" 2>/dev/null; rm -rf "$TMP"; }
trap cleanup EXIT
pass=0; fail=0
ok() { echo "  PASS: $1"; pass=$((pass + 1)); }
not() { echo "  FAIL: $1"; fail=$((fail + 1)); }
check() { if eval "$2"; then ok "$1"; else not "$1"; fi; }

echo "── math (unit tests) ──"
if python3 "$ROOT/tests/test_pacing.py" >"$TMP/unit.log" 2>&1; then ok "test_pacing.py"; else not "test_pacing.py"; cat "$TMP/unit.log"; fi

echo "── cockpit API and page ──"
PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
TOKEN="tok-$(python3 -c 'import secrets; print(secrets.token_hex(12))')"
SECRET_VALUE="sk-test-$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
mkdir -p "$TMP/work/.dispatch/logs" "$TMP/home/.config"
# Fakes for the network sources: gh (Copilot quota) and ssh (the 3090). No real network or ssh.
cat > "$TMP/fake-gh" <<'SH'
#!/bin/bash
echo '{"quota_snapshots":{"premium_interactions":{"percent_remaining":30,"remaining":90,"entitlement":300}},"quota_reset_date":"2099-01-01T00:00:00Z"}'
exit 0
SH
chmod +x "$TMP/fake-gh"
cat > "$TMP/fake-ssh" <<'SH'
#!/bin/bash
if [[ "$*" == *query-compute-apps* ]]; then
  echo "1234, python, 800"
else
  echo "NVIDIA GeForce RTX 3090, 3, 1200, 24576"
fi
exit 0
SH
chmod +x "$TMP/fake-ssh"
cat > "$TMP/fake-cli" <<'SH'
#!/bin/bash
[ -n "${FAKE_KEY:-}" ] && [ "$FAKE_KEY" = "$(cat "$FAKE_EXPECT")" ] && exit 0
exit 7
SH
chmod +x "$TMP/fake-cli"
printf '%s' "$SECRET_VALUE" > "$TMP/expect"
cat > "$TMP/providers.json" <<JSON
{"providers": [
  {"id": "fakecli", "label": "Fake CLI", "env": "FAKE_KEY", "test_cmd": ["$TMP/fake-cli"]},
  {"id": "nokey", "label": "Login only", "kind": "login"},
  {"id": "loginok", "label": "Logged CLI", "kind": "login", "login_cmd": ["true"], "quota": "no quota command"},
  {"id": "loginno", "label": "Missing login", "env": "MISSING_KEY", "login_cmd": ["false"]},
  {"id": "stat", "label": "Status only", "kind": "login", "status_cmd": ["true"]},
  {"id": "statno", "label": "Status missing", "kind": "login", "status_cmd": ["false"]},
  {"id": "http", "label": "HTTP", "env": "HTTP_KEY", "test_url": "http://not-https.example"}
]}
JSON
FAKE_EXPECT="$TMP/expect" HOME="$TMP/home" ORACFIT_PROVIDERS_FILE="$TMP/providers.json" \
  ORACFIT_SECRETS_FILE="$TMP/home/.config/llms-surf/secrets.env" \
  XDG_DATA_HOME="$TMP/data" XDG_CACHE_HOME="$TMP/cache" \
  ORACFIT_COPILOT_CMD="$TMP/fake-gh" ORACFIT_GPU_SSH_CMD="$TMP/fake-ssh" \
  python3 "$ROOT/bin/oracfit-panel-server.py" --panel-dir "$ROOT/panel" --logs-dir "$TMP/work/.dispatch/logs" \
  --port "$PORT" --bind 127.0.0.1 --auth-token "$TOKEN" >"$TMP/server.log" 2>&1 &
SERVER_PID=$!
B="http://127.0.0.1:$PORT"
for _ in $(seq 1 50); do curl -s -o /dev/null "$B/login" && break; sleep 0.1; done
AUTH=(-H "Authorization: Bearer $TOKEN")
SUBS=$(curl -s "${AUTH[@]}" "$B/api/gui/subscriptions")
check "subscriptions need the token"        '[ "$(curl -s -o /dev/null -w "%{http_code}" "$B/api/gui/subscriptions")" = 401 ]'
check "example shown and labelled"          'echo "$SUBS" | grep -q "\"example\": true" && echo "$SUBS" | grep -q "claude-pro-main"'
check "mixed reset example has two windows" 'echo "$SUBS" | python3 -c "import json,sys; d=json.load(sys.stdin); s=[x for x in d[\"subscriptions\"] if x[\"id\"]==\"claude-pro-main\"][0]; print(len(s[\"windows\"]), s[\"governing_window\"])" | grep -qx "2 weekly"'
check "example times follow the clock"      'echo "$SUBS" | python3 -c "import json,sys; d=json.load(sys.stdin); s=[x for x in d[\"subscriptions\"] if x[\"id\"]==\"claude-pro-main\"][0]; print(abs(s[\"windows\"][0][\"hours_to_reset\"]-2.5) < 0.01)" | grep -qx True'
check "owner file replaces the example"     'mkdir -p "$TMP/home/.config/llms-surf" && printf "{\"schema_version\":\"1.0\",\"updated_at\":\"%s\",\"subscriptions\":[{\"id\":\"mine\",\"label\":\"Mine\",\"policy\":\"BURN_FAST\",\"windows\":[{\"window_id\":\"d\",\"limit\":10,\"used\":1,\"reset_at\":\"2099-01-01T00:00:00Z\",\"burn_rate_1h\":1}]}]}" "$(date -u +%FT%TZ)" > "$TMP/home/.config/llms-surf/subscriptions.json" && curl -s "${AUTH[@]}" "$B/api/gui/subscriptions" | grep -q "\"id\": \"mine\""'
check "broken owner file keeps the last good state" 'printf "{ nope" > "$TMP/home/.config/llms-surf/subscriptions.json" && touch -d "+5 seconds" "$TMP/home/.config/llms-surf/subscriptions.json" && R=$(curl -s "${AUTH[@]}" "$B/api/gui/subscriptions") && echo "$R" | grep -q "\"id\": \"mine\"" && echo "$R" | grep -q "\"stale\": true"'
check "cockpit page, gauges and menu"       'curl -s "${AUTH[@]}" "$B/subscriptions.html" | grep -q "cockpit.js" && curl -s "${AUTH[@]}" "$B/cockpit.js" | grep -q "gaugeSvg" && curl -s "${AUTH[@]}" "$B/gui.js" | grep -q "subscriptions.html"'
check "gauge renders in node"               'node -e "const C=require(\"$ROOT/panel/cockpit.js\"); const s=C.gaugeSvg({label:\"x\",pi:0.9,zone:\"green\"}); if(!/<svg/.test(s)||!/0.90/.test(s)) process.exit(1)"'

echo "── provider keys ──"
CSRF=$(curl -s "${AUTH[@]}" "$B/api/gui/csrf" | python3 -c "import json,sys; print(json.load(sys.stdin)['token'])")
keys() { curl -s -w " %{http_code}" -X POST "${AUTH[@]}" -H "Content-Type: application/json" "$@" "$B/api/gui/keys"; }
check "keys list needs the token"           '[ "$(curl -s -o /dev/null -w "%{http_code}" "$B/api/gui/keys")" = 401 ]'
check "keys write needs csrf"               'keys -d "{\"action\":\"set\",\"provider\":\"fakecli\",\"value\":\"$SECRET_VALUE\"}" | grep -q " 403$"'
check "keys write from another site refused" 'keys -H "X-CSRF-Token: $CSRF" -H "Origin: https://evil.example" -d "{\"action\":\"set\",\"provider\":\"fakecli\",\"value\":\"$SECRET_VALUE\"}" | grep -q " 403$"'
SET=$(keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"set\",\"provider\":\"fakecli\",\"value\":\"$SECRET_VALUE\"}")
check "key saved"                           'echo "$SET" | grep -q "\"configured\": true"'
check "save answer never echoes the key"    '! echo "$SET" | grep -q "$SECRET_VALUE"'
LIST=$(curl -s "${AUTH[@]}" "$B/api/gui/keys")
check "list shows configured and last 4 only" 'echo "$LIST" | grep -q "\"last4\": \"…${SECRET_VALUE: -4}\"" && ! echo "$LIST" | grep -q "$SECRET_VALUE"'
check "secrets file is 0600 in a 0700 dir"  '[ "$(stat -c %a "$TMP/home/.config/llms-surf/secrets.env")" = 600 ] && [ "$(stat -c %a "$TMP/home/.config/llms-surf")" = 700 ]'
check "secrets file holds the key"          'grep -qx "FAKE_KEY=$SECRET_VALUE" "$TMP/home/.config/llms-surf/secrets.env"'
check "test passes the stored key to the CLI" 'keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"test\",\"provider\":\"fakecli\"}" | grep -q "\"exit\": 0"'
check "test refuses a non-https address"    'keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"test\",\"provider\":\"http\"}" | grep -q "no_test"'
check "bad key value is refused"            'keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"set\",\"provider\":\"fakecli\",\"value\":\"has space inside\"}" | grep -q " 400$"'
check "login-only provider takes no key"    'keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"set\",\"provider\":\"nokey\",\"value\":\"$SECRET_VALUE\"}" | grep -q " 400$"'
check "remove the key"                      'keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"delete\",\"provider\":\"fakecli\"}" | grep -q "\"configured\": false" && ! grep -q FAKE_KEY "$TMP/home/.config/llms-surf/secrets.env"'
check "audit has no key value"              '[ -s "$TMP/work/.dispatch/logs/keys-audit.jsonl" ] && ! grep -q "$SECRET_VALUE" "$TMP/work/.dispatch/logs/keys-audit.jsonl"'
check "server log has no key value"         '! grep -q "$SECRET_VALUE" "$TMP/server.log"'
check "CLI login found without a key"      'keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"test\",\"provider\":\"loginok\"}" | grep -q "login_ok"'
check "missing CLI login reported"          'keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"test\",\"provider\":\"loginno\"}" | grep -q "login_missing"'
check "cockpit lists providers with no quota reading" 'curl -s "${AUTH[@]}" "$B/api/gui/subscriptions" | python3 -c "import json,sys; d=json.load(sys.stdin); print([p[\"quota\"] for p in d[\"unmetered\"] if p[\"id\"]==\"loginok\"])" | grep -q "no quota command"'
check "login state from status commands"    'curl -s "${AUTH[@]}" "$B/api/gui/keys/login-state" | python3 -c "import json,sys; d=json.load(sys.stdin)[\"states\"]; print(d[\"stat\"], d[\"statno\"])" | grep -qx "logged not_logged"'
check "login state needs the token"         '[ "$(curl -s -o /dev/null -w "%{http_code}" "$B/api/gui/keys/login-state")" = 401 ]'
ADD=$(keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"add_plan\",\"plan\":{\"label\":\"Kimi Pro\",\"kind\":\"api_key\",\"env\":\"KIMI_API_KEY\",\"test_url\":\"https://api.example.com/v1/models\",\"limit\":\"500 msgs/5h\"}}")
check "custom plan added"                   'echo "$ADD" | grep -q "custom-kimi-pro"'
check "custom plan listed with its limit"   'curl -s "${AUTH[@]}" "$B/api/gui/keys" | python3 -c "import json,sys; d=json.load(sys.stdin); p=[x for x in d[\"providers\"] if x[\"id\"]==\"custom-kimi-pro\"][0]; print(p[\"custom\"], p[\"env\"], p[\"limit\"])" | grep -qx "True KIMI_API_KEY 500 msgs/5h"'
check "custom plan file is 0600"            '[ "$(stat -c %a "$TMP/home/.config/llms-surf/plans.json")" = 600 ]'
check "custom plan takes a key"             'keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"set\",\"provider\":\"custom-kimi-pro\",\"value\":\"$SECRET_VALUE\"}" | grep -q "\"configured\": true" && grep -q "^KIMI_API_KEY=" "$TMP/home/.config/llms-surf/secrets.env"'
check "custom plan refuses a command or a non-https test" 'keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"add_plan\",\"plan\":{\"label\":\"Bad\",\"env\":\"BAD_API_KEY\",\"test_url\":\"http://x.example\",\"test_cmd\":[\"rm\"]}}" | grep -q " 400$" && ! grep -q test_cmd "$TMP/home/.config/llms-surf/plans.json"'
check "custom plan refuses a bad variable name" 'keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"add_plan\",\"plan\":{\"label\":\"Bad\",\"env\":\"PATH\"}}" | grep -q " 400$"'
check "custom plan refuses a taken variable" 'keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"add_plan\",\"plan\":{\"label\":\"Dup\",\"env\":\"KIMI_API_KEY\"}}" | grep -q " 400$"'
check "built-in plan cannot be removed"     'keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"remove_plan\",\"provider\":\"fakecli\"}" | grep -q " 400$"'
check "removing a custom plan drops its key" 'keys -H "X-CSRF-Token: $CSRF" -d "{\"action\":\"remove_plan\",\"provider\":\"custom-kimi-pro\"}" | grep -q "\"removed\": true" && ! grep -q KIMI_API_KEY "$TMP/home/.config/llms-surf/secrets.env"'
check "keys page and menu"                  'curl -s "${AUTH[@]}" "$B/keys.html" | grep -q "autocomplete=\"new-password\"" && curl -s "${AUTH[@]}" "$B/gui.js" | grep -q "keys.html"'

echo "── engine shim (fake opencode) ──"
cat > "$TMP/fake-opencode.sh" <<'SH'
#!/bin/bash
echo '{"type":"text","part":{"type":"text","text":"hi"}}'
echo '{"type":"tool_use","part":{"type":"tool","tool":"bash","state":{"title":"ls"}}}'
echo '{"type":"step_finish","part":{"tokens":{"input":100,"output":20,"reasoning":5,"cache":{"read":800,"write":10}},"cost":0.0021}}'
echo "leak $FAKE_KEY"
exit "${SHIM_EXIT:-0}"
SH
chmod +x "$TMP/fake-opencode.sh"
printf 'do a thing\n' > "$TMP/task.md"
SHIM_OUT=$(XDG_DATA_HOME="$TMP/data" FAKE_KEY="$SECRET_VALUE" ENGINE_SHIM_CMD="$TMP/fake-opencode.sh" \
  python3 "$ROOT/bin/engine-shim.py" ds deepseek/deepseek-flash "$TMP/task.md"); SHIM_RC=$?
check "shim keeps the engine exit code"      '[ "$SHIM_RC" = 0 ]'
check "shim prints the model text and tools" 'echo "$SHIM_OUT" | grep -q "^hi$" && echo "$SHIM_OUT" | grep -q "^tool bash: ls$"'
check "shim never prints the key"            '! echo "$SHIM_OUT" | grep -q "$SECRET_VALUE" && echo "$SHIM_OUT" | grep -q "\[key\]"'
check "shim records usage with cache and cost" 'grep -q "\"cache_read\": 800" "$TMP/data/llms-surf/engine-usage.jsonl" && grep -q "\"cost\": 0.0021" "$TMP/data/llms-surf/engine-usage.jsonl"'
check "shim usage file has no key"           '! grep -q "$SECRET_VALUE" "$TMP/data/llms-surf/engine-usage.jsonl"'
check "shim usage dir is 0700"               '[ "$(stat -c %a "$TMP/data/llms-surf")" = 700 ]'
XDG_DATA_HOME="$TMP/data" FAKE_KEY="$SECRET_VALUE" ENGINE_SHIM_CMD="$TMP/fake-opencode.sh" SHIM_EXIT=7 \
  python3 "$ROOT/bin/engine-shim.py" ds deepseek/deepseek-flash "$TMP/task.md" >/dev/null; SHIM_RC7=$?
check "shim keeps a failing exit code"       '[ "$SHIM_RC7" = 7 ]'

echo "── engine usage endpoint ──"
USAGE=$(curl -s "${AUTH[@]}" "$B/api/gui/engine-usage?days=7")
check "engine-usage needs the token"         '[ "$(curl -s -o /dev/null -w "%{http_code}" "$B/api/gui/engine-usage")" = 401 ]'
check "engine-usage aggregates executions and success" 'echo "$USAGE" | python3 -c "import json,sys; d=json.load(sys.stdin); r=[x for x in d[\"executors\"] if x[\"engine\"]==\"ds\"][0]; print(r[\"executions\"], r[\"success\"], r[\"success_pct\"])" | grep -qx "2 1 50.0"'
check "engine-usage computes the cache hit rate" 'echo "$USAGE" | python3 -c "import json,sys; d=json.load(sys.stdin); r=[x for x in d[\"executors\"] if x[\"engine\"]==\"ds\"][0]; print(round(r[\"cache_hit_rate\"],4), r[\"cache_read\"])" | grep -qx "0.8889 1600"'
check "engine-usage declares its sources"    'echo "$USAGE" | grep -q "\"name\": \"engine-usage\""'

echo "── copilot, alerts and 3090 over the fake commands ──"
check "copilot quota is read through the fake gh" 'curl -s "${AUTH[@]}" "$B/api/gui/subscriptions" | python3 -c "import json,sys; d=json.load(sys.stdin); c=[s for s in d[\"subscriptions\"] if s[\"id\"]==\"copilot\"][0]; print(c[\"windows\"][0][\"used\"], c[\"remaining\"], c[\"entitlement\"])" | grep -qx "70.0 90 300"'
GPU=$(curl -s "${AUTH[@]}" "$B/api/gui/gpu")
check "gpu reads the 3090 over the fake ssh" 'echo "$GPU" | grep -q "\"connected\": true" && echo "$GPU" | grep -q "NVIDIA GeForce RTX 3090" && echo "$GPU" | grep -q "python" && echo "$GPU" | grep -q "\"idle_seconds\": 0"'
check "gpu needs the token"                  '[ "$(curl -s -o /dev/null -w "%{http_code}" "$B/api/gui/gpu")" = 401 ]'
cat > "$TMP/home/.config/llms-surf/subscriptions.json" <<JSON
{"schema_version":"1.0","updated_at":"$(date -u +%FT%TZ)","subscriptions":[
  {"id":"tight","label":"Tight","policy":"PACE_TO_RESET","windows":[{"window_id":"d","label":"Janela 5h","limit":100,"used":85,"reset_at":"2099-01-01T10:00:00Z"}]},
  {"id":"gone","label":"Gone","policy":"PACE_TO_RESET","windows":[{"window_id":"w","label":"Semanal","limit":100,"used":100,"reset_at":"2099-01-02T10:00:00Z"}]}
]}
JSON
ALERTS=$(curl -s "${AUTH[@]}" "$B/api/gui/subscriptions")
check "yellow alert over 80% with the Brasilia reset" 'echo "$ALERTS" | python3 -c "import json,sys; d=json.load(sys.stdin); a=[x for x in d[\"alerts\"] if x[\"level\"]==\"yellow\"][0]; print(a[\"used_pct\"], a[\"reset_hhmm\"])" | grep -qx "85.0 07:00"'
check "red alert at 100%"                    'echo "$ALERTS" | grep -q "\"level\": \"red\""'
check "cockpit page has usage, quotas, gpu and refresh" 'P=$(curl -s "${AUTH[@]}" "$B/subscriptions.html"); echo "$P" | grep -q "Uso por executor (7 dias)" && echo "$P" | grep -q "Cotas por executor" && echo "$P" | grep -q ">3090<" && echo "$P" | grep -q "atualizado há" && echo "$P" | grep -q "document.hidden"'  # english-ok: pt-BR UI strings asserted by the page
check "cockpit.js renders alerts and idle time" 'curl -s "${AUTH[@]}" "$B/cockpit.js" | grep -q "alertsHtml" && curl -s "${AUTH[@]}" "$B/cockpit.js" | grep -q "idleText"'
check "home has a Cotas block with the cockpit" 'curl -s "${AUTH[@]}" "$B/home.html" | grep -q "id=\"cotas-box\"" && curl -s "${AUTH[@]}" "$B/home.html" | grep -q "cockpit.js"'

echo
echo "=== result: $pass PASS, $fail FAIL ==="
[ "$fail" -eq 0 ]
