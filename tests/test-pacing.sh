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
# Fake `gh` (GitHub Copilot) and `ssh` (RTX 3090) so the cockpit never touches GitHub or the real
# GPU over SSH (Step 8: no network). gh answers the Copilot endpoint with a fake premium bucket;
# ssh always fails, so the GPU reads as "unknown", never "stopped".
mkdir -p "$TMP/bin"
cat > "$TMP/bin/gh" <<'SH'
#!/bin/bash
if [ "$1" = "api" ] && [ "$2" = "copilot_internal/user" ]; then
  printf '%s' '{"login":"fake-copilot-login","quota_reset_date_utc":"2027-01-01T00:00:00.000Z","quota_snapshots":{"premium_interactions":{"percent_remaining":20.0,"entitlement":200,"remaining":160}}}'
  exit 0
fi
exit 1
SH
cat > "$TMP/bin/ssh" <<'SH'
#!/bin/bash
exit 255
SH
chmod +x "$TMP/bin/gh" "$TMP/bin/ssh"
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
PATH="$TMP/bin:$PATH" FAKE_EXPECT="$TMP/expect" HOME="$TMP/home" ORACFIT_PROVIDERS_FILE="$TMP/providers.json" \
  ORACFIT_SECRETS_FILE="$TMP/home/.config/llms-surf/secrets.env" \
  python3 "$ROOT/bin/oracfit-panel-server.py" --panel-dir "$ROOT/panel" --logs-dir "$TMP/work/.dispatch/logs" \
  --port "$PORT" --bind 127.0.0.1 --auth-token "$TOKEN" >"$TMP/server.log" 2>&1 &
SERVER_PID=$!
B="http://127.0.0.1:$PORT"
for _ in $(seq 1 50); do curl -s -o /dev/null "$B/login" && break; sleep 0.1; done
AUTH=(-H "Authorization: Bearer $TOKEN")
SUBS=$(curl -s "${AUTH[@]}" "$B/api/gui/subscriptions")
check "subscriptions need the token"        '[ "$(curl -s -o /dev/null -w "%{http_code}" "$B/api/gui/subscriptions")" = 401 ]'
check "no example accounts without an owner file" 'echo "$SUBS" | grep -qv "claude-pro-main" && echo "$SUBS" | grep -qv "\"example\""'
check "fake gh yields the real Copilot quota, not an example" 'echo "$SUBS" | python3 -c "import json,sys; d=json.load(sys.stdin); ids=[s[\"id\"] for s in d[\"subscriptions\"]]; print(\"ok\" if ids==[\"copilot\"] else ids)" | grep -qx ok'
check "Copilot quota from fake gh: used, remaining, alert and reset" 'echo "$SUBS" | python3 -c "import json,sys; d=json.load(sys.stdin); s=[x for x in d[\"subscriptions\"] if x[\"id\"]==\"copilot\"][0][\"windows\"][0]; print(s[\"used\"], s[\"remaining_pct\"], s[\"alert\"], s[\"reset_at\"])" | grep -qx "80.0 0.2 warning 2027-01-01T00:00:00Z"'
check "missing owner file is reported as no reading" 'echo "$SUBS" | python3 -c "import json,sys; d=json.load(sys.stdin); s=d[\"sources\"][0]; print(s[\"name\"], s[\"stale\"])" | grep -qx "file True"'
check "cockpit needs the token"           '[ "$(curl -s -o /dev/null -w "%{http_code}" "$B/api/gui/cockpit")" = 401 ]'
COCKPIT=$(curl -s "${AUTH[@]}" "$B/api/gui/cockpit")
check "cockpit returns the aggregated read contract" 'echo "$COCKPIT" | python3 -c "import json,sys; d=json.load(sys.stdin); print(bool(d.get(\"ok\")) and all(k in d for k in (\"updated_at\",\"quotas\",\"balances\",\"unmetered\",\"activity\",\"gpu\",\"objectives\",\"wastes\",\"sources\")))" | grep -qx True'
check "cockpit GPU is unknown with fake ssh, never stopped" 'echo "$COCKPIT" | python3 -c "import json,sys; print(json.load(sys.stdin)[\"gpu\"][\"state\"])" | grep -qx unknown'
check "cockpit leaks no raw gh field, login or nvidia-smi" '! echo "$COCKPIT" | grep -q "quota_snapshots" && ! echo "$COCKPIT" | grep -q "premium_interactions" && ! echo "$COCKPIT" | grep -q "fake-copilot-login" && ! echo "$COCKPIT" | grep -q "NVIDIA-SMI"'
check "owner file provides the real subscriptions" 'mkdir -p "$TMP/home/.config/llms-surf" && printf "{\"schema_version\":\"1.0\",\"updated_at\":\"%s\",\"subscriptions\":[{\"id\":\"mine\",\"label\":\"Mine\",\"policy\":\"BURN_FAST\",\"windows\":[{\"window_id\":\"d\",\"limit\":10,\"used\":1,\"reset_at\":\"2099-01-01T00:00:00Z\",\"burn_rate_1h\":1}]}]}" "$(date -u +%FT%TZ)" > "$TMP/home/.config/llms-surf/subscriptions.json" && curl -s "${AUTH[@]}" "$B/api/gui/subscriptions" | grep -q "\"id\": \"mine\""'
check "quota shows used/remaining percentages and alerts" 'curl -s "${AUTH[@]}" "$B/api/gui/subscriptions" | python3 -c "import json,sys; d=json.load(sys.stdin); w=[s for s in d[\"subscriptions\"] if s[\"id\"]==\"mine\"][0][\"windows\"][0]; print(w[\"used_pct\"], w[\"remaining_pct\"], w[\"alert\"])" | grep -qx "0.1 0.9 None"'
check "broken owner file keeps the last good state" 'printf "{ nope" > "$TMP/home/.config/llms-surf/subscriptions.json" && touch -d "+5 seconds" "$TMP/home/.config/llms-surf/subscriptions.json" && R=$(curl -s "${AUTH[@]}" "$B/api/gui/subscriptions") && echo "$R" | grep -q "\"id\": \"mine\"" && echo "$R" | grep -q "\"stale\": true"'
check "cockpit page, gauges and menu"       'S=$(curl -s "${AUTH[@]}" "$B/subscriptions.html"); C=$(curl -s "${AUTH[@]}" "$B/cockpit.js"); G=$(curl -s "${AUTH[@]}" "$B/gui.js"); grep -q "cockpit.js" <<<"$S" && grep -q "gaugeSvg" <<<"$C" && grep -q "subscriptions.html" <<<"$G"'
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
check "server log has no raw provider output" '! grep -q "NVIDIA-SMI" "$TMP/server.log" && ! grep -q "quota_snapshots" "$TMP/server.log" && ! grep -q "fake-copilot-login" "$TMP/server.log"'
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
# read whole, then search: with pipefail, grep leaving early makes curl fail now and then
check "keys page and menu"                  'K=$(curl -s "${AUTH[@]}" "$B/keys.html"); G=$(curl -s "${AUTH[@]}" "$B/gui.js"); grep -q "autocomplete=\"new-password\"" <<<"$K" && grep -q "keys.html" <<<"$G"'

echo
echo "=== result: $pass PASS, $fail FAIL ==="
[ "$fail" -eq 0 ]
