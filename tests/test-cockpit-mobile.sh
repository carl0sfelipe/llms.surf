#!/bin/bash
# tests/test-cockpit-mobile.sh — the owner's cockpit (panel/subscriptions.html) on a 412 px phone: start an
# isolated panel server over fake fixtures (no secrets, no network, no model), load /subscriptions.html in
# headless Chromium at 412x915, save a screenshot in a temp dir, and assert that quotas, Brasilia
# resets, activity, objectives and waste render without horizontal overflow or clipped text.
# Unlike tests/test-media.sh, a missing Chromium/Playwright fails the run: this test never claims
# success by skipping the capture.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d /tmp/llms-surf-cockpit-mobile.XXXXXX)"
SERVER_PID=""
cleanup() {
  [ -n "$SERVER_PID" ] && kill "$SERVER_PID" 2>/dev/null
  rm -rf "$TMP"
}
trap cleanup EXIT
pass=0; fail=0
ok() { echo "  PASS: $1"; pass=$((pass + 1)); }
not() { echo "  FAIL: $1"; fail=$((fail + 1)); }
check() { if eval "$2"; then ok "$1"; else not "$1"; fi; }
expect() {  # expect <description> <json document> <python expression over d> <expected JSON>
  local got
  got=$(printf '%s' "$2" | python3 -c "import json,sys; d=json.load(sys.stdin); print(json.dumps($3, ensure_ascii=False))" 2>&1) || true
  if [ "$got" = "$4" ]; then ok "$1"; else not "$1"; echo "    got: $got" >&2; fi
}

if [ ! -x "${CHROMIUM:=/usr/bin/chromium}" ] || [ ! -d "${PLAYWRIGHT:=$HOME/.hermes/hermes-agent/node_modules/playwright}" ]; then
  echo "FAIL: headless Chromium or Playwright is missing — the 412 px capture cannot run" >&2
  exit 1
fi

PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
TOKEN="tok-$(python3 -c 'import secrets; print(secrets.token_hex(12))')"
B="http://127.0.0.1:$PORT"
SHOT="$TMP/cockpit-412.png"

echo "── fixtures: quotas, activity, objectives and waste, no network ──"
Q="$TMP/queue"; LOGS="$TMP/work/.dispatch/logs"; HOME_DIR="$TMP/home"; BIN="$TMP/bin"
# english-ok-begin: the queue writes these Portuguese folder names (tarefas, respostas)
mkdir -p "$Q/tarefas" "$Q/respostas" "$LOGS" "$HOME_DIR/.config" "$BIN" \
  "$TMP/root" "$TMP/codex/sessions" "$TMP/cache"
# english-ok-end

# Timestamps relative to now so "running" and "fresh" stay real, never fixed past dates.
NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)
NOW_1M=$(date -u -d "1 minute ago" +%Y-%m-%dT%H:%M:%SZ)
NOW_5M=$(date -u -d "5 minutes ago" +%Y-%m-%dT%H:%M:%SZ)
NOW_10M=$(date -u -d "10 minutes ago" +%Y-%m-%dT%H:%M:%SZ)
NOW_30M=$(date -u -d "30 minutes ago" +%Y-%m-%dT%H:%M:%SZ)
NOW_2H=$(date -u -d "2 hours ago" +%Y-%m-%dT%H:%M:%SZ)
IN_3H=$(date -u -d "+3 hours" +%Y-%m-%dT%H:%M:%SZ)
IN_5D=$(date -u -d "+5 days" +%Y-%m-%dT%H:%M:%SZ)
CODEX_5H=$(date -u -d "+3 hours" +%s)
CODEX_W=$(date -u -d "+5 days" +%s)

# Fake `gh` (Copilot: 20% left -> 80% used) and fake `ssh` (RTX 3090 busy): no GitHub, no real GPU.
cat > "$BIN/gh" <<'SH'
#!/bin/bash
if [ "$1" = "api" ] && [ "$2" = "copilot_internal/user" ]; then
  printf '%s' '{"login":"fake-copilot-login","quota_reset_date_utc":"2027-01-01T00:00:00.000Z","quota_snapshots":{"premium_interactions":{"percent_remaining":20.0,"entitlement":200,"remaining":160}}}'
  exit 0
fi
exit 1
SH
cat > "$BIN/ssh" <<'NVIDIA'
#!/bin/bash
cat <<'SMI'
Wed Dec 22 02:44:00 2026
+-----------------------------------------------------------------------------+
| NVIDIA-SMI 525.60.11    Driver Version: 525.60.11    CUDA Version: 12.0     |
|-------------------------------+----------------------+----------------------+
| GPU  Name        Persistence-M| Bus-Id        Disp.A | Volatile Uncorr. ECC |
| Fan  Temp  Perf  Pwr:Usage/Cap|         Memory-Usage | GPU-Util  Compute M. |
|                               |                      |               MIG M. |
|===============================+======================+======================|
|   0  NVIDIA GeForce RTX 3090  Off  | 00000000:01:00.0 Off |                  N/A |
| 30%   45C    P8    22W / 350W |    800MiB / 24576MiB |     85%      Default |
|                               |                      |                  N/A |
+-------------------------------+----------------------+----------------------+
| Processes:                                                                  |
|  GPU   GI   CI        PID   Type   Process name                  GPU Memory |
|        ID   ID                                                   Usage      |
|=============================================================================|
|    0   N/A  N/A      1234      C   python                            780MiB |
+-----------------------------------------------------------------------------+
SMI
exit 0
NVIDIA
chmod +x "$BIN/gh" "$BIN/ssh"

# OpenCode Go and Cursor are plans without a meter; the cockpit must say "sem medidor", never zero.
cat > "$TMP/providers.json" <<'JSON'
{"providers": [
  {"id": "opencode-go", "label": "OpenCode Go"},
  {"id": "cursor", "label": "Cursor"}
]}
JSON

# Antigravity quota: 15% left of the 5 h window (85% used), 60% left of the weekly one.
# english-ok-begin: the queue writes _cota.json with these Portuguese keys
cat > "$Q/respostas/_cota.json" <<JSON
{"cinco_horas_pct": 15, "semanal_pct": 60, "renova_5h": "$IN_3H", "renova_semanal": "$IN_5D", "atualizado_em": "$NOW"}
JSON
# english-ok-end

# Codex sessions: 85% used of the short window (warning), 30% of the weekly one.
cat > "$TMP/codex/sessions/session.jsonl" <<JSON
{"timestamp":"$NOW_1M","type":"event_msg","payload":{"type":"token_count","rate_limits":{"limit_id":"codex","primary":{"used_percent":85.0,"window_minutes":300,"resets_at":$CODEX_5H},"secondary":{"used_percent":30.0,"window_minutes":10080,"resets_at":$CODEX_W}}}}
JSON

# Store delegations: one running, one permission failure, one silent stop.
{ printf '%s\n' \
  "{\"v\":1,\"ts\":\"$NOW_5M\",\"op\":\"create\",\"id\":\"d-live\",\"title\":\"Rewrite the landing page\",\"agent\":\"opencode\",\"model\":\"glm-5.4\",\"source\":\"mcp\"}" \
  "{\"v\":1,\"ts\":\"$NOW_5M\",\"op\":\"state\",\"id\":\"d-live\",\"state\":\"running\"}" \
  "{\"v\":1,\"ts\":\"$NOW_1M\",\"op\":\"step\",\"id\":\"d-live\",\"text\":\"writing index.html\"}" \
  "{\"v\":1,\"ts\":\"$NOW_2H\",\"op\":\"create\",\"id\":\"d-perm\",\"title\":\"Scrape the docs\",\"agent\":\"glm\",\"source\":\"mcp\"}" \
  "{\"v\":1,\"ts\":\"$NOW_2H\",\"op\":\"state\",\"id\":\"d-perm\",\"state\":\"running\"}" \
  "{\"v\":1,\"ts\":\"$NOW_10M\",\"op\":\"state\",\"id\":\"d-perm\",\"state\":\"failed\",\"summary\":\"permission denied reading /root\"}" \
  "{\"v\":1,\"ts\":\"$NOW_2H\",\"op\":\"create\",\"id\":\"d-silent\",\"title\":\"Long background job\",\"agent\":\"deepseek\",\"source\":\"mcp\"}" \
  "{\"v\":1,\"ts\":\"$NOW_2H\",\"op\":\"state\",\"id\":\"d-silent\",\"state\":\"running\"}" \
  ; } > "$LOGS/delegations.jsonl"

# Queue outcomes: a timeout and a quota failure (the other two waste classes).
# english-ok-begin: the queue writes _despachos.jsonl with these Portuguese error strings
{ printf '%s\n' \
  "{\"ts\":\"$NOW_30M\",\"task\":\"005-timeout\",\"executor\":\"glm\",\"state\":\"failed\",\"error\":\"timeout de 30 min\"}" \
  "{\"ts\":\"$NOW_10M\",\"task\":\"006-quota\",\"executor\":\"deepseek\",\"error\":\"cota de 5 h esgotada\"}" \
  ; } > "$Q/respostas/_despachos.jsonl"
# english-ok-end

# Objectives: plan > objective > task, with a blocked task so the tree and stalls show.
# english-ok-begin: the owner's objetivos.yml is written in Portuguese
cat > "$Q/objetivos.yml" <<'YML'
planos:
  - id: painel
    titulo: Painel do dono
    meta: Ver tudo em um só lugar
    objetivos:
      - titulo: Cotas reais
        tarefas:
          - titulo: Ler Copilot
            status: fazendo
          - titulo: Ler Antigravity
            status: feito
      - titulo: Desperdício
        tarefas:
          - titulo: Classificar falhas
            status: travado
            nota: aguardando evidência no registro
YML
# english-ok-end

PATH="$BIN:$PATH" HOME="$HOME_DIR" ORACFIT_PROVIDERS_FILE="$TMP/providers.json" \
  ORACFIT_SECRETS_FILE="$HOME_DIR/.config/llms-surf/secrets.env" CODEX_HOME="$TMP/codex" \
  XDG_CACHE_HOME="$TMP/cache" \
  python3 "$ROOT/bin/oracfit-panel-server.py" --panel-dir "$ROOT/panel" --logs-dir "$LOGS" \
  --port "$PORT" --bind 127.0.0.1 --auth-token "$TOKEN" --agy-queue "$Q" \
  --oracfit-root "$TMP/root" >"$TMP/server.log" 2>&1 &
SERVER_PID=$!
for _ in $(seq 1 50); do curl -s -o /dev/null "$B/login" && break; sleep 0.1; done
AUTH=(-H "Authorization: Bearer $TOKEN")

echo "── cockpit API over fake sources ──"
COCKPIT=$(curl -s "${AUTH[@]}" "$B/api/gui/cockpit")
check "cockpit needs the token" '[ "$(curl -s -o /dev/null -w "%{http_code}" "$B/api/gui/cockpit")" = 401 ]'
expect "real quotas, no-meter plans and the four waste classes" "$COCKPIT" \
  "[sorted(s['id'] for s in d['quotas']), sorted(p['id'] for p in d['unmetered']), sorted(k for k,v in d['wastes_by_kind'].items() if v)]" \
  '[["antigravity-omarchy", "codex", "copilot"], ["cursor", "opencode-go"], ["permission", "quota", "silent_stop", "timeout"]]'
expect "one executor row per configured executor, quota rows carry model and reset" "$COCKPIT" \
  "[[r['id'] for r in d['executors']], [r['kind'] for r in d['executors'] if r['id']=='copilot'], bool([r for r in d['executors'] if r['id']=='copilot'][0].get('reset_at'))]" \
  '[["glm", "deepseek", "antigravity", "copilot", "codex", "opencode-go", "cursor", "rtx3090"], ["quota"], true]'
check "the API leaks no raw field, login or nvidia-smi" \
  '! grep -q "quota_snapshots" <<<"$COCKPIT" && ! grep -q "fake-copilot-login" <<<"$COCKPIT" && ! grep -q "NVIDIA-SMI" <<<"$COCKPIT"'

echo "── on a 412 px phone (headless Chromium) ──"
cat > "$TMP/capture.js" <<'JS'
"use strict";
const { chromium } = require(process.env.PW);
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM, args: ["--no-sandbox", "--headless=shell"] });
  const base = "http://127.0.0.1:" + process.env.PORT;
  const ctx = await browser.newContext({ viewport: { width: 412, height: 915 }, extraHTTPHeaders: { Authorization: "Bearer " + process.env.TOKEN } });
  const page = await ctx.newPage();
  const measure = () => page.evaluate(() => {
    const vw = window.innerWidth;
    let clipped = 0;
    for (const el of document.querySelectorAll("body *")) {
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;
      const st = getComputedStyle(el);
      if (st.display === "none" || st.visibility === "hidden") continue;
      if (r.right > vw + 1) clipped++;
    }
    return { overflow: document.documentElement.scrollWidth > vw, clipped };
  });
  await page.goto(base + "/subscriptions.html", { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => {
    const el = document.getElementById("last-updated");
    return el && !/Carregando/.test(el.textContent);
  }, { timeout: 15000 });
  await page.waitForSelector("#executors-body .ex-row", { timeout: 15000 });
  await page.waitForTimeout(600);
  // The cockpit folds everything below the first screen into <details> blocks.
  // Open them so the capture reads the same content the owner sees after
  // tapping (every assertion below stays exactly as it is).
  await page.evaluate(() => {
    document.querySelectorAll("details").forEach((d) => { d.open = true; });
  });
  await page.waitForTimeout(600);
  const m = await measure();
  await page.screenshot({ path: process.env.SHOT, fullPage: true });
  const out = Object.assign({}, m, {
    rows: await page.evaluate(() => document.querySelectorAll("#executors-body .ex-row").length),
    bars: await page.evaluate(() => document.querySelectorAll("#executors-body .mc-bar").length),
    executorsBody: await page.evaluate(() => document.getElementById("executors-body").innerText),
    attention: await page.evaluate(() => document.getElementById("attention-body").innerText),
    doingBody: await page.evaluate(() => document.getElementById("doing-body").innerText),
    plansBody: await page.evaluate(() => document.getElementById("plans-body").innerText),
    wasteBody: await page.evaluate(() => document.getElementById("waste-body").innerText),
    updated: await page.evaluate(() => document.getElementById("last-updated").textContent.trim()),
    text: await page.evaluate(() => document.body.innerText),
  });
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((err) => { console.error(err.message); process.exit(1); });
JS
UI_OUT=$(TOKEN="$TOKEN" PORT="$PORT" PW="$PLAYWRIGHT" CHROMIUM="$CHROMIUM" SHOT="$SHOT" node "$TMP/capture.js") || UI_OUT='{"error": "browser run failed"}'
echo "    $(printf '%s' "$UI_OUT" | head -c 500)…" >&2

check "browser run completed without an error" '! grep -q "\"error\"" <<<"$UI_OUT"'
expect "fits 412 px: no overflow, nothing clipped, one row per executor, three with a quota bar" "$UI_OUT" \
  "[d['overflow'], d['clipped'], d['rows'], d['bars']]" "[false, 0, 8, 3]"
check "each quota row shows % used, burn per hour, dry-out and reset" \
  'grep -q "80%" <<<"$UI_OUT" && grep -q "usado" <<<"$UI_OUT" && grep -qi "ritmo" <<<"$UI_OUT" && grep -qi "seca em" <<<"$UI_OUT" && grep -qi "renova" <<<"$UI_OUT"'
check "shows the Copilot reset in Brasilia time (UTC -> 31/12 21:00)" \
  'grep -q "31/12 21:00" <<<"$UI_OUT"'
check "shows the Antigravity and Codex quotas" \
  'grep -q "Antigravity (omarchy)" <<<"$UI_OUT" && grep -q "Codex (OpenAI)" <<<"$UI_OUT"'
check "shows plans without a meter, not as zero quota" \
  'grep -qi "sem medidor" <<<"$UI_OUT" && grep -q "OpenCode Go" <<<"$UI_OUT" && grep -q "Cursor" <<<"$UI_OUT"'
check "shows the running executor with its duration and last action" \
  'grep -qi "rodando" <<<"$UI_OUT" && grep -q "opencode" <<<"$UI_OUT" && grep -q "writing index.html" <<<"$UI_OUT"'
check "shows the RTX 3090 busy with utilization and processes" \
  'grep -q "RTX 3090" <<<"$UI_OUT" && grep -qi "em uso" <<<"$UI_OUT" && grep -q "utilização 85%" <<<"$UI_OUT"'  # english-ok: asserts the owner's Portuguese UI text
check "shows the plan tree: plan, objective and tasks" \
  'grep -q "Painel do dono" <<<"$UI_OUT" && grep -q "Cotas reais" <<<"$UI_OUT" && grep -q "Ler Copilot" <<<"$UI_OUT"'  # english-ok: asserts the owner's Portuguese UI text
check "shows waste classified by cause" \
  'grep -q "permissão" <<<"$UI_OUT" && grep -q "tempo esgotado" <<<"$UI_OUT" && grep -q "parada silenciosa" <<<"$UI_OUT"'  # english-ok: asserts the owner's Portuguese UI text
check "shows when the data was read" 'grep -q "atualizado" <<<"$UI_OUT"'
check "the page leaks no raw output or key" \
  '! grep -q "NVIDIA-SMI" <<<"$UI_OUT" && ! grep -q "quota_snapshots" <<<"$UI_OUT" && ! grep -q "fake-copilot-login" <<<"$UI_OUT" && ! grep -q "sk-" <<<"$UI_OUT"'
check "screenshot saved and non-empty" '[ -s "$SHOT" ]'
check "screenshot is a PNG image" 'head -c 8 "$SHOT" | od -An -tx1 | grep -q "89 50 4e 47"'
check "server log has no raw provider output" \
  '! grep -q "NVIDIA-SMI" "$TMP/server.log" && ! grep -q "quota_snapshots" "$TMP/server.log" && ! grep -q "fake-copilot-login" "$TMP/server.log"'
echo "screenshot: $SHOT"

echo
echo "=== result: $pass PASS, $fail FAIL ==="
[ "$fail" -eq 0 ]
