#!/usr/bin/env bash
# The panel divided by project, the general board and the sessions of an AI Memory server.
# Everything here is invented (tests/panel-demo.py, tests/memory-demo.py).
set -u
# english-ok-begin: the made-up content is Portuguese, as on the pages it checks
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"; PASS=0; FAIL=0; SRV=""; MEM=""
trap '[ -n "$SRV" ] && kill "$SRV" 2>/dev/null; [ -n "$MEM" ] && kill "$MEM" 2>/dev/null; rm -rf "$TMP"' EXIT
export HOME="$TMP/home" PYTHONDONTWRITEBYTECODE=1 NO_PROXY=localhost,127.0.0.1 no_proxy=localhost,127.0.0.1
mkdir -p "$HOME" "$TMP/demo" "$TMP/root/ledger"
python3 "$ROOT/tests/panel-demo.py" "$TMP/demo" > "$TMP/env" || exit 1
set -a; . "$TMP/env"; set +a
for f in "$ROOT"/*; do [ "$(basename "$f")" = ledger ] || ln -s "$f" "$TMP/root/"; done; : > "$TMP/root/ledger/ledger.jsonl"
: > "$TMP/actions.jsonl"; echo "demo-token" > "$TMP/token"
port() { python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()'; }
MP=$(port); PORT=$(port); B="http://127.0.0.1:$PORT"; M="http://127.0.0.1:$MP"
python3 "$ROOT/tests/memory-demo.py" "$MP" "$TMP/token" > "$TMP/mem.log" 2>&1 & MEM=$!
ORACFIT_AGY_ACTIONS=1 ORACFIT_MEMORY_URL="$M" ORACFIT_MEMORY_TOKEN_FILE="$TMP/token" ORACFIT_HOME_MACHINES="ana:notebook bia:oficina" \
  python3 "$ROOT/bin/oracfit-todo-server.py" --panel-dir "$ROOT/panel" --logs-dir "$LOGS" --port "$PORT" \
  --agy-queue "$QUEUE" --oracfit-root "$TMP/root" --owner-actions "$TMP/actions.jsonl" > "$TMP/server.log" 2>&1 & SRV=$!
for _ in $(seq 50); do curl -s -o /dev/null "$B/api/gui/csrf" && break; sleep 0.1; done
CSRF=$(curl -s "$B/api/gui/csrf" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
post() { curl -s -X POST -H "Content-Type: application/json" -H "X-CSRF-Token: $CSRF" -d "$2" "$B$1"; }
ok() { if [ "$2" = "$3" ]; then PASS=$((PASS+1)); echo "  PASS: $1"; else FAIL=$((FAIL+1)); echo "  FAIL: $1 (got: ${2:0:160}; want: $3)"; fi; }
is() {
  if curl -s "$B$2" | python3 -c "
import json,sys
d=json.load(sys.stdin)
item=lambda i: next((x for x in d['items'] if x['id']==i), {})
card=lambda i: next((x for x in d['cards'] if x['id']==i), {})
proj=lambda i: next((x for x in d['projects'] if x['id']==i), {})
sys.exit(0 if ($3) else 1)" 2>"$TMP/err"; then PASS=$((PASS+1)); echo "  PASS: $1"; else FAIL=$((FAIL+1)); echo "  FAIL: $1 $(tail -1 "$TMP/err")"; fi
}
DEL=/api/gui/delegations; ALL="/api/gui/board?id=all"; PRJ=/api/gui/projects; OPEN=/api/gui/open
SES=mem:0198f0a2-aaaa-7e5f-8a9b-000000000001
# the sweep of the memory runs behind the pages: the first read starts it
for _ in $(seq 60); do curl -s "$B$DEL" | grep -q "$SES" && break; sleep 0.3; done

echo "── the sessions the memory recorded ──"
is "a session of any agent shows up as a dispatch"    $DEL "(item('$SES')['executor'],item('$SES')['machine'],item('$SES')['state'])==('Claude Code','notebook','running')"
is "with the request as its title, without hook text"  $DEL "item('$SES')['title']=='Fazer a lista de pães do dia abrir no celular.'"
is "a session of two months ago stays in the memory"  $DEL "not any('000000000004' in i['id'] for i in d['items'])"
is "opening it shows what it said and called"         "$DEL/$SES" "'pão de queijo' in d['item']['now']['last_text']['text'] and d['item']['now']['last_call']['tool']=='Bash'"
ok "a key in a tool output never reaches the page"    "$(curl -s "$B$DEL/$SES" | grep -c 'sk-demo')" 0
ok "nor does the token"                               "$(curl -s "$B$DEL" "$B$PRJ" "$B$DEL/$SES" | grep -c 'demo-token')" 0
N0=$(curl -s "$M/calls" | tr -dc 0-9); for _ in 1 2 3 4 5; do curl -s -o /dev/null "$B$DEL"; curl -s -o /dev/null "$B$PRJ"; done; N1=$(curl -s "$M/calls" | tr -dc 0-9)
ok "ten page loads do not make ten sweeps"            "$([ $((N1-N0)) -le 12 ] && echo few || echo $((N1-N0)))" few

echo "── each thing in its project ──"
is "a folder name puts the session in the project"    $DEL "(item('$SES')['project'],item('mem:0198f0a2-cccc-7e5f-8a9b-000000000003')['project'])==('padaria','')"
is "a dispatch goes with its card"                    $DEL "item('oc:oficina:ses_busca')['project']=='sorveteria'"
is "a board nobody claimed is a project by itself"    $PRJ "proj('sorveteria')['implied'] and not proj('padaria')['implied']"
is "the project counts what runs and what waits"      $PRJ "len(proj('padaria')['running'])==1 and proj('sorveteria')['waiting']>0 and proj('padaria')['cards_done']==1"
is "what waits for the owner says its project"        $OPEN "[t['project'] for t in d['things'] if 'card:sorveteria/9' in t['keys']]==['sorveteria']"
is "what belongs to none is listed, not hidden"       $PRJ "[f['folder'] for f in d['loose']['folders']]==['/tmp/x'] and 'tmp' in [m['name'] for m in d['loose']['memory']]"
post $PRJ '{"id":"ideias","set":{"title":"Ideias soltas","memory":["tmp"]}}' >/dev/null
is "naming a memory moves what it had, at once"       $DEL "item('mem:0198f0a2-cccc-7e5f-8a9b-000000000003')['project']=='ideias'"
is "a new project gets its own empty Kanban"          "/api/gui/board?id=ideias" "(d['meta']['title'],d['cards'])==('Ideias soltas',[]) and 'Codex' in d['meta']['agents']"
ok "a board has one owner"                            "$(post $PRJ '{"id":"ideias","set":{"boards":["padaria"]}}' | grep -c 'already belongs')" 1
ok "a project cannot be called all"                   "$(post $PRJ '{"id":"all","set":{"title":"x"}}' | grep -c 'invalid project id')" 1
ok "writing needs the page's own token"               "$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d '{"id":"x","set":{"title":"x"}}' "$B$PRJ")" 403

echo '[{"id":"ideias","title":"Outro nome","folders":["ideias"]},{"id":"horta","title":"Horta"}]' > "$TMP/list.json"
ok "a list brought in does not undo the owner"        "$(python3 "$ROOT/bin/lib_projects.py" --logs-dir "$LOGS" "$TMP/list.json")" "1 project(s) added, 3 in all"
is "and fills what was missing"                       $PRJ "(proj('ideias')['title'],proj('ideias')['folders'],proj('horta')['boards'])==('Ideias soltas',['ideias'],['horta'])"

echo "── one board of every project ──"
is "every card is there, with its project"            "$ALL" "{c['project'] for c in d['cards']}=={'padaria','sorveteria'} and len(d['cards'])==17"
is "a board with columns of its own fits in"          "$ALL" "(card('padaria/2')['status'],card('padaria/2')['stage_label'],card('padaria/3')['status'])==('queue','No forno','live')"
is "a dependency still points at the same card"       "$ALL" "card('padaria/2')['depends']==['padaria/1']"
is "the dispatch is on the card here too"             "$ALL" "[x['id'] for x in card('sorveteria/17')['dispatches']]==['oc:oficina:ses_busca']"
ok "no board may take the name of the general one"    "$(post /api/gui/board '{"board":"all","op":"create","id":"1","set":{"title":"x"}}' | grep -c 'invalid board id')" 1
is "the boards list says nothing of it"               /api/gui/boards "sorted(b['id'] for b in d['boards'])==['horta','ideias','padaria','sorveteria'] and len(d['projects'])==4"

ok "a card to test only takes a safe link"             "$(post /api/gui/board '{"board":"padaria","op":"update","id":"4","set":{"play":"javascript:alert(1)"}}' | grep -c 'invalid play')" 1

echo "── the memory goes away ──"
kill "$MEM"; wait "$MEM" 2>/dev/null; MEM=""
is "the pages keep what was read"                     $DEL "item('$SES')['title'].startswith('Fazer a lista')"

echo "── a panel far from the plans it shows ──"
ok "reported quotas: the freshest wins, the silent one says so, nothing invented" "$(python3 - "$ROOT" "$TMP/far" <<'PY'
import json, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, sys.argv[1] + "/bin")
import lib_quota_relay as qr
now = datetime(2027, 3, 1, 12, tzinfo=timezone.utc); logs = Path(sys.argv[2])
iso = lambda m: (now - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")
sub = lambda used, m: {"id": "codex", "source": "codex-sessions", "updated_at": iso(m), "windows": [{"window_id": "weekly", "used": used}]}
empty = {"subscriptions": [], "balances": [], "sources": [], "unmetered": [{"id": "codex"}, {"id": "go"}]}
assert qr.merge(empty, [], now) == empty
qr.save(logs, "casa", {"subscriptions": [sub(40, 30), {"id": 7}, "x"], "balances": [{"id": "deepseek", "ok": True, "total": "3", "checked_at": iso(1)}]}, now)
qr.save(logs, "escola", {"subscriptions": [sub(55, 2)], "balances": []}, now)
got = qr.merge(empty, qr.reports(logs), now)
assert [(s["machine"], s["windows"][0]["used"], s.get("stale")) for s in got["subscriptions"]] == [("escola", 55, None)]
assert [u["id"] for u in got["unmetered"]] == ["go"] and got["balances"][0]["machine"] == "casa"
late = qr.merge(empty, qr.reports(logs), now + timedelta(hours=1))
assert late["subscriptions"][0]["stale"] and "parou de mandar" in late["subscriptions"][0]["stale_reason"]
here = {**empty, "subscriptions": [sub(60, 1)], "sources": [{"name": "codex-sessions", "subscription": "codex"}]}
assert qr.merge(here, qr.reports(logs), now)["subscriptions"][0]["windows"][0]["used"] == 60
for bad in ("../x", "", "A b"):
    try: qr.save(logs, bad, {}, now); raise SystemExit("took " + bad)
    except ValueError: pass
print("ok")
PY
)" ok

( cd "$TMP" && git init -q -b main src && cd src && git config user.email t@t && git config user.name t
  echo a > "old name é.md"; git add -A; GIT_COMMITTER_DATE="2026-01-02T03:04:05Z" git commit -qm 1
  git clone -q "$TMP/src" "$TMP/copy"
  echo b > new.md; git add -A; GIT_COMMITTER_DATE="2026-02-02T03:04:05Z" git commit -qm 2 ) 2>/dev/null
hour() { date -u -r "$TMP/copy/$1" +%Y-%m-%d; }
python3 "$ROOT/bin/queue-pull.py" "$TMP/copy"
ok "a copied queue keeps the hour of each file"      "$(hour "old name é.md") $(hour new.md)" "2026-01-02 2026-02-02"
( cd "$TMP/src" && echo c > new.md && git add -A && GIT_COMMITTER_DATE="2026-03-02T03:04:05Z" git commit -qm 3 ); python3 "$ROOT/bin/queue-pull.py" "$TMP/copy"
ok "and follows what changed"                         "$(hour "old name é.md") $(hour new.md) $(cat "$TMP/copy/new.md")" "2026-01-02 2026-03-02 c"
mv "$TMP/src" "$TMP/gone"; python3 "$ROOT/bin/queue-pull.py" "$TMP/copy" 2>/dev/null
ok "with the queue out of reach the copy stays"       "$? $(cat "$TMP/copy/new.md")" "1 c"

if [ -n "${CHROMIUM:-}" ] && node -e "require('${PLAYWRIGHT:-playwright}')" 2>/dev/null; then
  echo "── on the phone ──"
  cat > "$TMP/phone.js" <<'JS'
const { chromium } = require(process.env.PLAYWRIGHT || "playwright");
(async () => {
  const B = process.argv[2], b = await chromium.launch({ executablePath: process.env.CHROMIUM, args: ["--no-sandbox", "--headless=shell"] });
  const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true }), errs = [];
  const say = (n, v) => console.log(`${v ? "PASS" : "FAIL"} ${n}`);
  const p = await ctx.newPage(); p.on("pageerror", (e) => errs.push(e.message));
  const go = async (u, sel) => { await p.goto(B + "/" + u); await p.waitForSelector(sel); };
  await go("board.html", "#board .bd-card");
  say("the Kanban opens on every project", await p.evaluate(() => document.getElementById("bd-pick").value === "all" && document.querySelectorAll(".bd-proj").length === 17));
  await go("board.html?id=all&card=padaria%2F1", "#bd-dlg[open]");
  await p.locator("#bd-dlg select").last().selectOption("live");
  await p.waitForFunction(async () => (await (await fetch("/api/gui/board?id=padaria")).json()).cards.find((c) => c.id === "1").status === "served", null, { timeout: 5000 }).then(() => say("a change there lands on the project's own board", true), () => say("a change there lands on the project's own board", false));
  await go("board.html?id=all", "#bd-new:not([hidden])");
  await p.click("#bd-new"); await p.selectOption("#e-board", "padaria"); await p.fill("#bd-dlg input[id=e-title], #bd-dlg textarea[id=e-title]", "Pão de fermentação longa");
  await p.click("#bd-dlg .go");
  await p.waitForFunction(async () => (await (await fetch("/api/gui/board?id=padaria")).json()).cards.some((c) => c.title === "Pão de fermentação longa"), null, { timeout: 5000 }).then(() => say("a new card goes to the chosen project", true), () => say("a new card goes to the chosen project", false));
  await go("board.html?id=all&card=padaria%2F4", "#bd-dlg[open]");
  await p.click("#m-bad"); const asks = await p.textContent("#m-err");
  await p.fill("#m-txt", "O botão some"); await p.click("#m-bad");
  await p.waitForFunction(async () => { const c = (await (await fetch("/api/gui/board?id=padaria")).json()).cards.find((x) => x.id === "4"); return c.result === "problem" && c.report === "O botão some" && c.status === "queue"; }, null, { timeout: 5000 }).then(() => say("a test that went wrong asks what happened and is kept", !!asks), () => say("a test that went wrong asks what happened and is kept", false));
  await go("dispatches.html?project=padaria", "#runs .pj-pick, .pj-pick");
  await p.waitForSelector("#runs a, #runs article");
  say("Despachos shows one project", await p.evaluate(() => document.querySelector(".pj-pick").value === "padaria" && document.body.innerText.includes("lista de pães") && !document.getElementById("runs").innerText.includes("Busca por sabor")));
  await go("pending.html", ".pj-pick");
  say("the choice holds on the next page", await p.evaluate(() => document.querySelector(".pj-pick").value === "padaria"));
  await go("projects.html", ".pj");
  await p.click("#loose-fold summary"); await p.locator("[data-put=memory]").first().selectOption("padaria");
  await p.waitForFunction(async () => (await (await fetch("/api/gui/projects")).json()).projects.find((x) => x.id === "padaria").memory.length === 1, null, { timeout: 5000 }).then(() => say("a loose name is given to a project in one tap", true), () => say("a loose name is given to a project in one tap", false));
  for (const u of ["projects.html", "board.html?id=all", "home.html"]) { await go(u, "main"); await p.waitForTimeout(700); say(`${u} fits the phone`, await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth)); }
  await go("home.html", "#projects-box .pj-row"); say("Agora lists the projects", await p.evaluate(() => document.querySelectorAll("#projects-box .pj-row").length === 5));
  say("no script error" + (errs.length ? ": " + errs[0] : ""), !errs.length);
  await b.close();
})().catch((e) => { console.log("FAIL phone: " + e.message.split("\n")[0]); process.exit(0); });
JS
  while IFS= read -r line; do case "$line" in PASS*) PASS=$((PASS+1)); echo "  $line";; FAIL*) FAIL=$((FAIL+1)); echo "  $line";; esac; done < <(timeout 60 node "$TMP/phone.js" "$B")
else echo "  SKIP: no Chromium here, the phone part did not run"; fi

# english-ok-end
echo "PASS=$PASS FAIL=$FAIL"
[ "$FAIL" = 0 ]
