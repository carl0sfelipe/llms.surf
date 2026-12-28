#!/usr/bin/env bash
# test-one-panel.sh — what is done on one page shows on all the others.
#
# Every page reads through its own endpoint. This test starts a panel on made-up data
# (tests/panel-demo.py), does one thing through the endpoint of one page and reads the endpoints of
# the others. Usage: bash tests/test-one-panel.sh
set -u
# english-ok-begin: names of the screens and the made-up Portuguese content of tests/panel-demo.py
ROOT=$(cd "$(dirname "$0")/.." && pwd)
TMP=$(mktemp -d); PASS=0; FAIL=0; SRV=""
cleanup() { [ -n "$SRV" ] && kill "$SRV" 2>/dev/null; rm -rf "$TMP"; }
trap cleanup EXIT
export PYTHONDONTWRITEBYTECODE=1 HOME="$TMP/home" NO_PROXY=127.0.0.1 no_proxy=127.0.0.1
mkdir -p "$HOME" "$TMP/demo" "$TMP/root/ledger"
python3 "$ROOT/tests/panel-demo.py" "$TMP/demo" > "$TMP/env" || exit 1
set -a; . "$TMP/env"; set +a
# the code of this checkout with an empty ledger: the repository's own old runs are not part of the story
for f in "$ROOT"/*; do [ "$(basename "$f")" = ledger ] || ln -s "$f" "$TMP/root/"; done; : > "$TMP/root/ledger/ledger.jsonl"
: > "$TMP/actions.jsonl"
PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
B="http://127.0.0.1:$PORT"
ORACFIT_AGY_ACTIONS=1 python3 "$ROOT/bin/oracfit-todo-server.py" --panel-dir "$ROOT/panel" --logs-dir "$LOGS" --port "$PORT" \
  --agy-queue "$QUEUE" --oracfit-root "$TMP/root" --owner-actions "$TMP/actions.jsonl" > "$TMP/server.log" 2>&1 &
SRV=$!
for _ in $(seq 50); do curl -s -o /dev/null "$B/api/gui/csrf" && break; sleep 0.1; done
CSRF=$(curl -s "$B/api/gui/csrf" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')

post() { curl -s -X POST -H "Content-Type: application/json" -H "X-CSRF-Token: $CSRF" -d "$2" "$B$1"; }
# is <name> <endpoint> <python expression over d>: passes when the expression is true
is() {
  if curl -s "$B$2" | python3 -c "
import json,sys
d=json.load(sys.stdin)
item=lambda i: next((x for x in d['items'] if x['id']==i), {})
card=lambda i: next((x for x in d['cards'] if x['id']==i), {})
open_=[k for t in d.get('things',[]) for k in t['keys']]
sys.exit(0 if ($3) else 1)" 2>"$TMP/err"; then PASS=$((PASS+1)); echo "  PASS: $1"; else FAIL=$((FAIL+1)); echo "  FAIL: $1 $(tail -1 "$TMP/err")"; fi
}
DEL=/api/gui/delegations; BOARD="/api/gui/board?id=sorveteria"; OPEN=/api/gui/open; HOME_=/api/gui/home; STEPS=/api/gui/steps

echo "── one list: every agent, wherever it runs ──"
is "the queue, the loose session and the reserve are in the same list" $DEL "{'agy:omarchy:012-cardapio-celular','oc:oficina:ses_busca','ready:omarchy:020-programa-pontos'} <= {i['id'] for i in d['items']}"
is "a queue that went silent is told"          $DEL "[q['machine'] for q in d['queues'] if q['silent']]==['oficina']"
is "a loose session shows its last thought and call" "$DEL/oc:oficina:ses_busca" "'maracujá' in d['item']['now']['last_thought']['text'] and d['item']['now']['last_call']['tool']=='edit'"
is "and what it already did"                   "$DEL/oc:oficina:ses_busca" "[p['status'] for p in d['item']['now']['plan']][:3]==['done','done','doing'] and d['item']['now']['files']"
is "a queue task shows its thought and call too" "$DEL/agy:omarchy:012-cardapio-celular" "'vírgula' in d['item']['now']['last_thought']['text'] and 'npm test' in d['item']['now']['last_call']['text']"

echo "── card and dispatch point at each other ──"
is "the card knows its dispatch"               "$BOARD" "[x['id'] for x in card('17')['dispatches']]==['oc:oficina:ses_busca']"
is "the dispatch knows its card"               $DEL "item('oc:oficina:ses_busca')['card']['id']=='17'"
is "a card is in Fazendo only while its dispatch lives" "$BOARD" "sorted(c['id'] for c in d['cards'] if c['status']=='doing')==['12','17']"
is "an old mark with nobody on it goes back to the queue and says so" "$BOARD" "(card('16')['status'],card('16')['alert'])==('queue','idle')"
is "a dispatch that ended well moves the card to Revisar" "$BOARD" "card('11')['status']=='review'"
is "a dispatch that failed sends it back with the reason" "$BOARD" "(card('10')['status'],card('10')['alert'])==('queue','failed')"
is "an agent without quota says when it is back" "$BOARD" "d['agent_states']['Codex']['kind']=='paused' and d['agent_states']['Codex']['until']"

echo "── decide on the board → the counts everywhere ──"
W0=$(curl -s "$B$HOME_" | python3 -c 'import json,sys; print(json.load(sys.stdin)["waiting"]["total"])')
is "the open decision is in Espera por você"   $OPEN "'card:sorveteria/9' in open_"
post /api/gui/board '{"board":"sorveteria","op":"update","id":"9","set":{"status":"queue","decision":"por bairro","decided_at":"2026-01-01T00:00:00Z"}}' >/dev/null
is "decided: gone from Espera por você"        $OPEN "'card:sorveteria/9' not in open_"
is "decided: one less on Agora"                $HOME_ "d['waiting']['total']==$W0-1"
is "decided: one less on Passo a passo"        $STEPS "d['waiting']==$W0-1"

echo "── hand a card to an agent → dispatches and board ──"
OUT=$(post /api/gui/board/dispatch '{"board":"sorveteria","id":"9","machine":"omarchy","executor":"go","folder":"~/Projects/sorveteria","text":"Fazer a tabela de entrega.","park":true}')
NEW=$(echo "$OUT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("id",""))')
is "parked: it is in the list, not started"    $DEL "item('$NEW')['state']=='ready' and item('$NEW')['card']['id']=='9'"
is "parked: the card shows it"                 "$BOARD" "[x['state'] for x in card('9')['dispatches']]==['ready']"
post $DEL/action "{\"id\":\"$NEW\",\"action\":\"start\"}" >/dev/null
is "started: now it waits in the queue, still tied to the card" "$BOARD" "[x['state'] for x in card('9')['dispatches']]==['queued']"

echo "── let it go on one page → gone from all, and back ──"
V='dispatch:agy:oficina:006-video-papai-noel'
is "before: a question waits"                  $HOME_ "any(r['id']=='agy:oficina:006-video-papai-noel' for r in d['waiting']['replies'])"
post /api/gui/archive "{\"op\":\"archive\",\"keys\":[\"$V\"]}" >/dev/null
is "gone from Agora"                           $HOME_ "not any(r['id']=='agy:oficina:006-video-papai-noel' for r in d['waiting']['replies'])"
is "gone from Frentes"                         /api/gui/fronts "all(r['id']!='agy:oficina:006-video-papai-noel' for f in d['fronts'] for r in f['waiting'].get('replies',[]))"
is "marked in Despachos"                       $DEL "item('agy:oficina:006-video-papai-noel')['archived'] is True"
is "listed to bring back, by its title"        $OPEN "d['archived'][0]['key']=='$V' and 'Papai Noel' in d['archived'][0]['title']"
post /api/gui/archive "{\"op\":\"restore\",\"keys\":[\"$V\"]}" >/dev/null
is "undone: back on Agora"                     $HOME_ "any(r['id']=='agy:oficina:006-video-papai-noel' for r in d['waiting']['replies'])"

echo "── Christmas in one tap ──"
is "the season's things are picked, nothing else" $OPEN "[s['id'] for s in d['seasons']]==['christmas'] and {t['title'] for t in d['things'] if t['season']}>={'Campanha de Natal','Cupom de Natal','Panfleto de Natal','8 Taça de Natal no cardápio'} and not any('Site novo' in t['title'] for t in d['things'] if t['season'])"
KEYS=$(curl -s "$B$OPEN" | python3 -c "import json,sys; print(json.dumps([k for t in json.load(sys.stdin)['things'] if t['season']=='christmas' for k in t['keys']]))")
post /api/gui/archive "{\"op\":\"archive\",\"keys\":$KEYS}" >/dev/null
is "no season left to clean"                   $OPEN "d['seasons']==[]"
is "the front is closed on Frentes"            /api/gui/fronts "[f['id'] for f in d['fronts'] if f.get('archived')]==['natal']"
is "and on Objetivos"                          /api/gui/objectives "[p['id'] for p in d['plans'] if p.get('archived')]==['natal']"
is "its media does not wait in the Galeria"    /api/gui/media "{i['name']:i['state'] for i in d['items']}['006-papai-noel-1.png']=='archived' and d['counts']['pending']==2"
is "the card left the decisions"               /api/gui/boards "{b['id']:b['decide'] for b in d['boards']}['sorveteria']==1"
is "the queued coupon will not run"            $DEL "item('agy:oficina:007-cupom-natal')=={} or item('agy:oficina:007-cupom-natal')['state']!='queued'"
[ -f "$QUEUE/tarefas-oficina/007-cupom-natal.md" ] && { FAIL=$((FAIL+1)); echo "  FAIL: the coupon file is still in the queue"; } || { PASS=$((PASS+1)); echo "  PASS: its file left the queue folder"; }
post /api/gui/archive "{\"op\":\"restore\",\"keys\":$KEYS}" >/dev/null
is "undone: the coupon is back in the queue"   $DEL "item('agy:oficina:007-cupom-natal')['state']=='queued'"
is "undone: the front is open again"           /api/gui/fronts "not any(f.get('archived') for f in d['fronts'])"

echo "── work that moves again comes back by itself ──"
post /api/gui/archive '{"op":"archive","keys":["dispatch:agy:omarchy:012-cardapio-celular"]}' >/dev/null
is "a running dispatch is never hidden"        $DEL "item('agy:omarchy:012-cardapio-celular')['archived'] is False"
post /api/gui/archive '{"op":"archive","keys":["card:sorveteria/14"]}' >/dev/null
is "a card let go is off the board"            "$BOARD" "card('14')['archived'] is True"
sleep 1.1; post /api/gui/board '{"board":"sorveteria","op":"update","id":"14","set":{"note":"voltou"}}' >/dev/null
is "changed afterwards: it is back"            "$BOARD" "card('14')['archived'] is False"

echo "── votes, media, the owner's steps ──"
post /api/gui/archive '{"op":"archive","keys":["vote:logo-novo"]}' >/dev/null
is "a round let go is off Votar and Agora"     $HOME_ "d['waiting']['votes']==0"
is "Votar knows it"                            /api/gui/votes "d['rounds'][0]['archived'] is True and d['pending']==0"
M=$(curl -s "$B/api/gui/media" | python3 -c "import json,sys; print(next(i['path'] for i in json.load(sys.stdin)['items'] if 'morango' in i['name']))")
post /api/gui/media/review "{\"path\":\"$M\",\"decision\":\"approve\",\"note\":\"\"}" >/dev/null
is "media approved in the Galeria is off Espera por você" $OPEN "'media:$M' not in open_"

echo "── safety ──"
C=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d '{"op":"archive","keys":["front:natal"]}' "$B/api/gui/archive")
[ "$C" = 403 ] && { PASS=$((PASS+1)); echo "  PASS: archive without the page's token is refused"; } || { FAIL=$((FAIL+1)); echo "  FAIL: archive without token answered $C"; }
C=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' -d '{"op":"archive","keys":["../../etc"]}' "$B/api/gui/archive")
[ "$C" = 400 ] && { PASS=$((PASS+1)); echo "  PASS: an unknown kind of key is refused"; } || { FAIL=$((FAIL+1)); echo "  FAIL: bad key answered $C"; }

CHROMIUM="${CHROMIUM:-/usr/bin/chromium}"; PLAYWRIGHT="${PLAYWRIGHT:-/home/beelink/.hermes/hermes-agent/node_modules/playwright}"
if [ -x "$CHROMIUM" ] && [ -d "$PLAYWRIGHT" ]; then
echo "── two pages open at the same time, on a phone ──"
CHROMIUM="$CHROMIUM" PLAYWRIGHT="$PLAYWRIGHT" B="$B" node -e '
const { chromium } = require(process.env.PLAYWRIGHT);
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM, args: ["--no-sandbox", "--headless=shell", "--disable-gpu"] });
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  const say = (name, ok, why) => console.log(`  ${ok ? "PASS" : "FAIL"}: ${name}${ok ? "" : " " + (why || "")}`);
  const open = async (url) => { const p = await ctx.newPage(); p.errors = []; p.on("pageerror", (e) => p.errors.push(e.message)); await p.goto(process.env.B + "/" + url); return p; };
  const step = async (name, fn) => { try { say(name, (await fn()) !== false); } catch (e) { say(name, false, String(e.message).split("\n")[0]); } };
  const T = { timeout: 6000 };
  const [pending, board, list] = [await open("pending.html"), await open("board.html?id=sorveteria"), await open("dispatches.html?filter=failed")];
  await board.waitForSelector(".bd-card", T);
  await step("let go on Espera por você: the open Despachos page drops it by itself", async () => {
    await list.waitForSelector(".dp-item >> text=Cálculo da entrega", T);
    await pending.locator(".pd-item", { hasText: "Cálculo da entrega" }).locator("[data-letgo]").click(T);
    await list.waitForSelector(".dp-item >> text=Cálculo da entrega", { state: "detached", timeout: 6000 });
  });
  await step("and Desfazer brings it back there", async () => {
    await pending.locator("#panel-toast button").click(T);
    await list.waitForSelector(".dp-item >> text=Cálculo da entrega", T);
  });
  await step("decide on the board: it leaves the open Espera por você page", async () => {
    await pending.waitForSelector(".pd-item >> text=Aceitar encomenda", T);
    await board.locator("[data-id=\"14\"] .open-dec").click(T);
    await board.locator("#d-txt").fill("Aceitar, com dois dias de antecedência."); await board.locator("#d-ok").click(T);
    await pending.waitForSelector(".pd-item >> text=Aceitar encomenda", { state: "detached", timeout: 6000 });
  });
  await step("the decided card moved to Na fila", async () => { await board.waitForSelector("[data-k=queue] [data-id=\"14\"]", { state: "attached", timeout: 6000 }); });
  await step("dropping a card on Fazendo asks who will do it, and does not fake work", async () => {
    const wide = await (await browser.newContext({ viewport: { width: 1500, height: 900 } })).newPage(); await wide.goto(process.env.B + "/board.html?id=sorveteria");
    const drag = async (id, column) => {
      await wide.waitForSelector(`[data-id="${id}"] .bd-grip`, T); await wide.locator(`[data-id="${id}"]`).scrollIntoViewIfNeeded();
      const from = await wide.locator(`[data-id="${id}"] .bd-grip`).boundingBox(), to = await wide.locator(`[data-k="${column}"] .bd-list`).boundingBox();
      await wide.mouse.move(from.x + 15, from.y + 15); await wide.mouse.down(); await wide.mouse.move(to.x + 60, to.y + 90, { steps: 12 }); await wide.waitForTimeout(150); await wide.mouse.up();
    };
    await drag("15", "review"); await wide.waitForSelector("[data-k=review] [data-id=\"15\"]", T);
    await board.waitForSelector("[data-k=review] [data-id=\"15\"]", { state: "attached", timeout: 8000 });  // the phone sees the drag made on the computer
    await drag("13", "doing"); await wide.waitForSelector("#h-exe", T);
    return (await wide.locator("[data-k=doing] [data-id=\"13\"]").count()) === 0;
  });
  await step("changing the agent stays after a reload", async () => {
    await board.goto(process.env.B + "/board.html?id=sorveteria"); await board.locator("[data-id=\"20\"] select").selectOption("Kimi K3.2", T); await board.waitForTimeout(700); await board.reload();
    await board.waitForSelector("[data-id=\"20\"] select", { state: "attached", timeout: 6000 });
    return (await board.locator("[data-id=\"20\"] select").inputValue()) === "Kimi K3.2";
  });
  await step("a dispatch opened by its card shows thought, call and plan", async () => {
    const p = await open("task.html?id=oc:oficina:ses_busca"); await p.waitForSelector("text=Último pensamento", T); await p.waitForSelector("text=Última chamada", T);
    return (await p.locator(".tb-plan li").count()) === 4 && (await p.locator("a[href*=\"card=17\"]").count()) === 1;
  });
  for (const url of ["home.html", "projects.html", "board.html", "dispatches.html", "pending.html", "fronts.html", "objectives.html", "media.html", "vote.html", "passos.html", "subscriptions.html", "task.html?id=agy:omarchy:012-cardapio-celular"]) {
    await step(`${url} fits the phone and throws nothing`, async () => {
      const p = await open(url); await p.waitForTimeout(700);
      const wide = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      const low = await p.evaluate(() => [...document.querySelectorAll("main button, main select, .bottom-nav a")].filter((e) => { const r = e.getBoundingClientRect(); return r.width && r.height && r.height < 41.5; }).length);
      if (p.errors.length || wide > 0 || low) throw new Error(`errors=${p.errors[0] || 0} wide=${wide} low=${low}`);
      await p.close();
    });
  }
  await browser.close();
})();' > "$TMP/ui" 2>&1
cat "$TMP/ui"; PASS=$((PASS + $(grep -c '^  PASS' "$TMP/ui"))); FAIL=$((FAIL + $(grep -c '^  FAIL' "$TMP/ui"))); grep -q '^  PASS' "$TMP/ui" || FAIL=$((FAIL+1))
fi

echo; echo "PASS=$PASS FAIL=$FAIL"
[ "$FAIL" = 0 ]
