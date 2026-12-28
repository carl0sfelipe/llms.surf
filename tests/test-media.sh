#!/bin/bash
# tests/test-media.sh — fronts, the media gallery and the review behind them: the list APIs, the file
# route (allowed folders only, Range), the review ledger, the "waiting for you" counts and the pages.
# No model, no network: a throwaway queue on 127.0.0.1, in the style of tests/test-pacing.sh.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d /tmp/llms-surf-media.XXXXXX)"
SERVER_PID=""
SERVER2_PID=""
cleanup() {
  [ -n "$SERVER_PID" ] && kill "$SERVER_PID" 2>/dev/null
  [ -n "$SERVER2_PID" ] && kill "$SERVER2_PID" 2>/dev/null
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
in_order() {  # in_order <text> <needle>... : succeeds when every needle appears, in this order
  python3 -c "
import sys
text = sys.stdin.read()
pos = [text.index(n) for n in sys.argv[1:]]
sys.exit(0 if pos == sorted(pos) else 1)
" "$@" <<<"$1"
}
code() { curl -s -o /dev/null -w "%{http_code}" "$@"; }
urlenc() { python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$1"; }
file_url() { echo "$B/api/gui/media/file?path=$(urlenc "$1")"; }
type_of() { curl -s -o /dev/null -w "%{content_type}" "${AUTH[@]}" "$(file_url "$1")"; }
media_list() { curl -s "${AUTH[@]}" "$B/api/gui/media"; }
state_of() {  # state_of <file name> -> the states of that file in the list
  media_list | python3 -c "import json,sys; d=json.load(sys.stdin); print([i['state'] for i in d['items'] if i['name'] == sys.argv[1]])" "$1"
}

PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
TOKEN="tok-$(python3 -c 'import secrets; print(secrets.token_hex(12))')"

echo "── fixtures: a queue with plans, media and one paused run ──"
Q="$TMP/queue"; M="$Q/respostas-beelink/midia"; X="$TMP/extra-media"; X2="$TMP/extra-media-2"
LOGS="$TMP/work/.dispatch/logs"
mkdir -p "$Q/tarefas-beelink" "$M" "$X" "$X2" "$LOGS/inbox" "$TMP/home"  # english-ok: the queue's own folder names
mk() { head -c "$2" /dev/urandom > "$1"; touch -d "2026-12-21T$3:00Z" "$1"; }  # mk <file> <bytes> <HH:MM>
mk "$M/001-hero.mp4" 4096 16:00
mk "$M/001-cover.png" 2048 16:01
mk "$M/002-logo.png" 1024 16:02
mk "$M/004-voz.mp3" 512 16:03
mk "$X/009-extra.wav" 256 16:04
mk "$X2/010-second.webm" 128 16:05
mk "$TMP/secret.bin" 64 16:06
printf 'not media\n' > "$M/notas.txt"
ln -s /etc/passwd "$M/evil-link.mp4"          # a link that leaves the folder
ln -s "$TMP/secret.bin" "$M/evil-abs.mp4"     # an absolute link to a file outside
ln -s 001-hero.mp4 "$M/alias.mp4"             # a link that stays inside
# english-ok-begin: the queue's headers, answer keys and the owner's plans are written in Portuguese
printf '# Landing page\nbuild it\n' > "$Q/tarefas-beelink/001-landing.md"
printf '{"status":"SUCCESS","response":"Landing page is up.","duration_seconds":3}\n' > "$Q/respostas-beelink/001-landing.json"
touch -d "2026-12-21T18:00:00Z" "$Q/respostas-beelink/001-landing.json"
printf '# Logo\n' > "$Q/tarefas-beelink/002-logo.md"
printf '# Busy\n' > "$Q/tarefas-beelink/003-busy.md"
printf '# Question\n' > "$Q/tarefas-beelink/004-question.md"
printf '%s\n' '{"status":"SUCCESS","response":"Report done.\nDo you want it published?"}' > "$Q/respostas-beelink/004-question.json"
touch -d "2026-12-21T18:05:00Z" "$Q/respostas-beelink/004-question.json"
printf '# Plain\n' > "$Q/tarefas-beelink/005-plain.md"
printf '%s\n' '{"status":"SUCCESS","response":"All good. Nothing to decide.\n"}' > "$Q/respostas-beelink/005-plain.json"
printf '# Broken\n' > "$Q/tarefas-beelink/006-broken.md"
printf 'pasta does not exist\n' > "$Q/respostas-beelink/006-broken.erro.txt"
touch -d "2026-12-21T18:03:00Z" "$Q/respostas-beelink/006-broken.erro.txt"
printf '{"rodando":[{"nome":"003-busy","inicio":"2026-12-21T18:42:59-0300"}],"fila":["002-logo"]}\n' > "$Q/respostas-beelink/_status.json"
printf '{"t":"2026-12-21T18:43:01-0300","tipo":"comando","texto":"run_command: ls public"}\n{"t":"2026-12-21T18:43:05-0300","tipo":"arquivo","texto":"write_page index.html"}\n' > "$Q/respostas-beelink/003-busy.live.jsonl"
cat > "$Q/objetivos.yml" <<'YML'
planos:
  - id: loja
    titulo: Loja no ar
    meta: Loja vendendo
    objetivos:
      - titulo: Site
        tarefas:
          - titulo: Landing
            delegacoes: [001-landing]
          - titulo: Ocupado
            delegacoes: [003-busy]
          - titulo: Pergunta
            delegacoes: [004-question]
          - titulo: Quebrado
            delegacoes: [006-broken]
  - id: vazio
    titulo: Plano sem fila
    objetivos:
      - titulo: Ainda por definir
YML
# english-ok-end
cat > "$LOGS/events.jsonl" <<'EOF'
{"v":1,"ts":"2099-01-01T00:00:01+00:00","run_id":"r-ask","type":"run_started","mode":"normal","task":"unlock-x","model_id":"tier:cheap"}
{"v":1,"ts":"2099-01-01T00:00:02+00:00","run_id":"r-ask","type":"owner_question","attempt":"1"}
{"v":1,"ts":"2099-01-01T00:00:03+00:00","run_id":"r-ask","type":"run_finished","status":"owner_question"}
{"v":1,"ts":"2099-01-01T00:00:01+00:00","run_id":"r-done","type":"run_started","mode":"normal","task":"unlock-y","model_id":"tier:cheap"}
{"v":1,"ts":"2099-01-01T00:00:02+00:00","run_id":"r-done","type":"owner_question","attempt":"1"}
{"v":1,"ts":"2099-01-01T00:00:03+00:00","run_id":"r-done","type":"run_finished","status":"owner_question"}
{"v":1,"ts":"2099-01-01T00:00:04+00:00","run_id":"r-done","type":"run_started","mode":"normal","task":"unlock-y","model_id":"tier:cheap"}
{"v":1,"ts":"2099-01-01T00:00:05+00:00","run_id":"r-done","type":"run_finished","status":"pass"}
EOF
printf 'pergunta: qual fonte de verdade devo usar?\nse a oficial -> sigo o registry\nse a minha -> sigo o backlog\n' > "$LOGS/inbox/r-ask.question.md"  # english-ok: key the dispatch runtime writes

HOME="$TMP/home" ORACFIT_MEDIA_DIRS="$X:$X2:$TMP/absent-media" \
  python3 "$ROOT/bin/oracfit-panel-server.py" --panel-dir "$ROOT/panel" --logs-dir "$LOGS" \
  --port "$PORT" --bind 127.0.0.1 --auth-token "$TOKEN" --agy-queue "$Q" >"$TMP/server.log" 2>&1 &
SERVER_PID=$!
B="http://127.0.0.1:$PORT"
for _ in $(seq 1 50); do curl -s -o /dev/null "$B/login" && break; sleep 0.1; done
AUTH=(-H "Authorization: Bearer $TOKEN")
HERO="$M/001-hero.mp4"

echo "── every route asks for the token ──"
check "media list needs the token"       '[ "$(code "$B/api/gui/media")" = 401 ]'
check "fronts need the token"            '[ "$(code "$B/api/gui/fronts")" = 401 ]'
check "media file needs the token"       '[ "$(code "$(file_url "$HERO")")" = 401 ]'
check "HEAD media file needs the token"  '[ "$(curl -s -o /dev/null -I -w "%{http_code}" "$(file_url "$HERO")")" = 401 ]'
check "review needs the token"           '[ "$(code -X POST -H "Content-Type: application/json" "$B/api/gui/media/review" -d "{\"path\":\"$HERO\",\"decision\":\"approve\"}")" = 401 ]'

echo "── media list ──"
LIST=$(media_list)
expect "video, image and audio from the queue and from every extra folder, newest first" "$LIST" \
  "[i['name'] for i in d['items']]" '["010-second.webm", "009-extra.wav", "004-voz.mp3", "002-logo.png", "001-cover.png", "001-hero.mp4"]'
expect "nothing else is listed: no other type, no link that leaves, no second name for one file" "$LIST" \
  "[d['total'], d['truncated'], d['skipped']]" "[6, false, 0]"
expect "kind and content type come from the extension" "$LIST" \
  "[[i['name'], i['kind'], i['mime']] for i in d['items'][-2:]]" '[["001-cover.png", "image", "image/png"], ["001-hero.mp4", "video", "video/mp4"]]'
expect "sha256 is the file's own" "$LIST" \
  "[i['sha256'] for i in d['items'] if i['name'] == '001-hero.mp4']" "[\"$(sha256sum "$HERO" | cut -d' ' -f1)\"]"
expect "a file belongs to the tasks with the same number on the same machine" "$LIST" \
  "[[i['name'], [t['name'] for t in i['tasks']], i['machine']] for i in d['items']]" \
  '[["010-second.webm", [], null], ["009-extra.wav", [], null], ["004-voz.mp3", ["004-question"], "beelink"], ["002-logo.png", ["002-logo"], "beelink"], ["001-cover.png", ["001-landing"], "beelink"], ["001-hero.mp4", ["001-landing"], "beelink"]]'
expect "a file reaches a front through its task" "$LIST" \
  "[[i['name'], [f['id'] for f in i['fronts']]] for i in d['items']]" \
  '[["010-second.webm", []], ["009-extra.wav", []], ["004-voz.mp3", ["loja"]], ["002-logo.png", []], ["001-cover.png", ["loja"]], ["001-hero.mp4", ["loja"]]]'
expect "every folder is declared, the absent one too" "$LIST" \
  "[[r['kind'], r.get('machine'), r['present']] for r in d['roots']]" \
  '[["queue", "beelink", true], ["extra", null, true], ["extra", null, true], ["extra", null, false]]'
expect "a new file is pending" "$LIST" "d['counts']" '{"pending": 6, "approved": 0, "rejected": 0, "archived": 0}'

echo "── file route ──"
check "whole file with the right type" \
  'curl -s -D "$TMP/headers.txt" -o "$TMP/hero.bin" "${AUTH[@]}" "$(file_url "$HERO")" && cmp -s "$TMP/hero.bin" "$HERO" && tr -d "\r" < "$TMP/headers.txt" | grep -qi "^content-type: video/mp4$" && tr -d "\r" < "$TMP/headers.txt" | grep -qi "^accept-ranges: bytes$" && tr -d "\r" < "$TMP/headers.txt" | grep -qi "^x-content-type-options: nosniff$"'
check "image, audio and extra-folder types" \
  '[ "$(type_of "$M/001-cover.png")" = image/png ] && [ "$(type_of "$M/004-voz.mp3")" = audio/mpeg ] && [ "$(type_of "$X/009-extra.wav")" = audio/wav ] && [ "$(type_of "$X2/010-second.webm")" = video/webm ]'
check "range answers 206 with exactly that slice" \
  'curl -s -D "$TMP/headers.txt" -o "$TMP/part.bin" "${AUTH[@]}" -H "Range: bytes=10-19" "$(file_url "$HERO")" && grep -qi "^HTTP/.* 206" "$TMP/headers.txt" && tr -d "\r" < "$TMP/headers.txt" | grep -qi "^content-range: bytes 10-19/4096$" && cmp -s "$TMP/part.bin" <(dd if="$HERO" bs=1 skip=10 count=10 status=none)'
check "open-ended range" \
  'curl -s -D "$TMP/headers.txt" -o "$TMP/part.bin" "${AUTH[@]}" -H "Range: bytes=4090-" "$(file_url "$HERO")" && tr -d "\r" < "$TMP/headers.txt" | grep -qi "^content-range: bytes 4090-4095/4096$" && cmp -s "$TMP/part.bin" <(tail -c 6 "$HERO")'
check "suffix range" \
  'curl -s -o "$TMP/part.bin" "${AUTH[@]}" -H "Range: bytes=-4" "$(file_url "$HERO")" && cmp -s "$TMP/part.bin" <(tail -c 4 "$HERO")'
check "a range past the end is 416" \
  '[ "$(code "${AUTH[@]}" -H "Range: bytes=9999-" "$(file_url "$HERO")")" = 416 ]'
check "several ranges are ignored: the whole file, 200" \
  '[ "$(code "${AUTH[@]}" -H "Range: bytes=0-1,5-9" "$(file_url "$HERO")")" = 200 ]'
check "HEAD answers the size without a body" \
  'H=$(curl -s -I "${AUTH[@]}" "$(file_url "$HERO")" | tr -d "\r"); echo "$H" | grep -qi "^content-length: 4096$" && echo "$H" | grep -qi "^content-type: video/mp4$"'
check "a link that stays inside the folder is served" \
  'curl -s -o "$TMP/alias.bin" "${AUTH[@]}" "$(file_url "$M/alias.mp4")" && cmp -s "$TMP/alias.bin" "$HERO"'
check "a file outside the folders is refused" \
  '[ "$(code "${AUTH[@]}" "$(file_url /etc/passwd)")" = 403 ]'
check "dot-dot is refused" \
  '[ "$(code "${AUTH[@]}" "$(file_url "$M/../../../etc/passwd")")" = 403 ]'
check "encoded dot-dot is refused" \
  '[ "$(code "${AUTH[@]}" "$B/api/gui/media/file?path=$(urlenc "$M")/%2E%2E/%2E%2E/%2E%2E/etc/passwd")" = 403 ]'
check "a link that leaves the folder is refused" \
  '[ "$(code "${AUTH[@]}" "$(file_url "$M/evil-link.mp4")")" = 403 ]'
check "an absolute link to a file outside is refused" \
  '[ "$(code "${AUTH[@]}" "$(file_url "$M/evil-abs.mp4")")" = 403 ]'
check "a file next to the folders is refused" \
  '[ "$(code "${AUTH[@]}" "$(file_url "$TMP/secret.bin")")" = 403 ]'
check "a non-media file inside the folder is not served" \
  '[ "$(code "${AUTH[@]}" "$(file_url "$M/notas.txt")")" = 404 ]'
check "a missing file inside the folder is 404" \
  '[ "$(code "${AUTH[@]}" "$(file_url "$M/030-nope.mp4")")" = 404 ]'
check "no path is 400" \
  '[ "$(code "${AUTH[@]}" "$B/api/gui/media/file")" = 400 ]'

echo "── review ──"
CSRF=$(curl -s "${AUTH[@]}" "$B/api/gui/csrf" | python3 -c "import json,sys; print(json.load(sys.stdin)['token'])")
review() {  # review [extra curl args...] -> "<body> <http code>"
  curl -s -w " %{http_code}" -X POST "${AUTH[@]}" -H "Content-Type: application/json" "$@" "$B/api/gui/media/review"
}
BODY="{\"path\":\"$HERO\",\"decision\":\"approve\",\"note\":\"bom gancho\"}"
check "review without csrf is refused"              'review -d "$BODY" | grep -q " 403$"'
check "review with a wrong csrf token is refused"   'review -H "X-CSRF-Token: nope" -d "$BODY" | grep -q " 403$"'
check "review from another site is refused"         'review -H "X-CSRF-Token: $CSRF" -H "Origin: https://evil.example" -d "$BODY" | grep -q " 403$"'
check "review of a path outside the folders is refused" 'review -H "X-CSRF-Token: $CSRF" -d "{\"path\":\"/etc/passwd\",\"decision\":\"approve\"}" | grep -q " 400$"'
check "an unknown decision is refused"              'review -H "X-CSRF-Token: $CSRF" -d "{\"path\":\"$HERO\",\"decision\":\"maybe\"}" | grep -q " 400$"'
check "a note that is not text is refused"          'review -H "X-CSRF-Token: $CSRF" -d "{\"path\":\"$HERO\",\"decision\":\"approve\",\"note\":5}" | grep -q " 400$"'
R=$(review -H "X-CSRF-Token: $CSRF" -d "$BODY")
expect "approve answers with the new state" "${R% *}" \
  "[d['item']['state'], d['counts']]" '["approved", {"pending": 5, "approved": 1, "rejected": 0, "archived": 0}]'
expect "the ledger keeps one line: time, file, sha256, decision, note" "$(tail -n 1 "$LOGS/media-reviews.jsonl")" \
  "[sorted(d), d['path'], d['sha256'], d['decision'], d['note']]" \
  "[[\"decision\", \"note\", \"path\", \"sha256\", \"ts\", \"v\"], \"$HERO\", \"$(sha256sum "$HERO" | cut -d' ' -f1)\", \"approve\", \"bom gancho\"]"
check "the time is an ISO UTC stamp" \
  'grep -q "\"ts\": \"[0-9]\{4\}-[0-9]\{2\}-[0-9]\{2\}T[0-9:]\{8\}Z\"" "$LOGS/media-reviews.jsonl"'
check "the list shows the decision"                 "[ \"\$(state_of 001-hero.mp4)\" = \"['approved']\" ]"
cp -p "$HERO" "$M/001-hero-v2.mp4"
expect "the same content under another name shares the state" "$(media_list)" \
  "[[i['name'], i['state']] for i in d['items'] if i['name'].startswith('001-hero')]" \
  '[["001-hero.mp4", "approved"], ["001-hero-v2.mp4", "approved"]]'
python3 - "$HERO" <<'REWRITE'
import sys
with open(sys.argv[1], "r+b") as f:  # same size, one byte changed: only the content tells them apart
    f.seek(0)
    f.write(b"\x00\x01")
REWRITE
touch -d "2026-12-21T16:00:00Z" "$HERO"
expect "a changed file is pending again, its copy keeps the decision" "$(media_list)" \
  "[[i['name'], i['state']] for i in d['items'] if i['name'].startswith('001-hero')]" \
  '[["001-hero.mp4", "pending"], ["001-hero-v2.mp4", "approved"]]'
rm "$M/001-hero-v2.mp4"
Q_BEFORE=$(cd "$Q" && find . -type f -exec sha1sum {} + | sort)
review -H "X-CSRF-Token: $CSRF" -d "{\"path\":\"$HERO\",\"decision\":\"reject\"}" >/dev/null
check "the last decision wins: rejected"            "[ \"\$(state_of 001-hero.mp4)\" = \"['rejected']\" ]"
review -H "X-CSRF-Token: $CSRF" -d "{\"path\":\"$HERO\",\"decision\":\"approve\"}" >/dev/null
check "the last decision wins: approved again"      "[ \"\$(state_of 001-hero.mp4)\" = \"['approved']\" ]"
expect "counts follow" "$(media_list)" "d['counts']" '{"pending": 5, "approved": 1, "rejected": 0, "archived": 0}'
check "every decision is in the ledger"             '[ "$(grep -c "\"decision\"" "$LOGS/media-reviews.jsonl")" = 3 ]'
check "a review never writes the queue"             '[ "$Q_BEFORE" = "$(cd "$Q" && find . -type f -exec sha1sum {} + | sort)" ]'

echo "── fronts ──"
FRONTS=$(curl -s "${AUTH[@]}" "$B/api/gui/fronts")
loja_is() { expect "$1" "$FRONTS" "[($2) for f in d['fronts'] if f['id'] == 'loja'][0]" "$3"; }
expect "one card per plan, in the order of the file, then the card for tasks without a plan" "$FRONTS" \
  "[[f['id'], f['title'], f['no_front']] for f in d['fronts']]" \
  '[["loja", "Loja no ar", false], ["vazio", "Plano sem fila", false], ["__nofront__", "", true]]'  # english-ok: the owner's plan titles are Portuguese on purpose
expect "the objectives file is declared" "$FRONTS" \
  "[d['objectives']['present'], d['objectives']['path'].endswith('objetivos.yml')]" "[true, true]"
loja_is "a running task shows under its front with its last live event" \
  "[[r['name'], r['live']] for r in f['running']]" '[["003-busy", "write_page index.html"]]'
loja_is "queued and failed tasks show under their front" \
  "[[t['name'] for t in f['queued']], [t['name'] for t in f['failed']]]" '[[], ["006-broken"]]'
loja_is "latest has the answers and the media of the front, newest first" \
  "[[l['type'], l['name']] for l in f['latest']]" \
  '[["answer", "004-question"], ["answer", "006-broken"], ["answer", "001-landing"], ["media", "004-voz.mp3"], ["media", "001-cover.png"], ["media", "001-hero.mp4"]]'
loja_is "an answer links to the task, a media row to the gallery" \
  "sorted(set((l['type'], l['href'].split('?')[0]) for l in f['latest']))" '[["answer", "task.html"], ["media", "media.html"]]'
expect "tasks no plan names go to the card without a front" "$FRONTS" \
  "[[[t['name'] for t in f['running']], [t['name'] for t in f['queued']], [t['name'] for t in f['failed']], f['tasks_total']] for f in d['fronts'] if f['no_front']]" \
  '[[[], ["002-logo"], [], 2]]'
expect "their media goes there too" "$FRONTS" \
  "[[l['name'] for l in f['latest'] if l['type'] == 'media'] for f in d['fronts'] if f['no_front']]" '[["002-logo.png"]]'
loja_is "progress of the plan comes from the objectives" \
  "[f['progress'], f['stalled'], f['goal']]" '[{"done": 2, "total": 4, "pct": 50}, ["Quebrado"], "Loja vendendo"]'
expect "a plan without queue tasks is still a card" "$FRONTS" \
  "[[f['title'], f['tasks_total'], f['latest']] for f in d['fronts'] if f['id'] == 'vazio']" '[["Plano sem fila", 0, []]]'  # english-ok: the owner's plan title is Portuguese on purpose
expect "waiting per front: media without a decision + tasks that asked" "$FRONTS" \
  "[[f['waiting']['media'], f['waiting']['reply'], f['waiting']['total']] for f in d['fronts']]" '[[2, 1, 3], [0, 0, 0], [1, 0, 1]]'

echo "── waiting for you ──"
expect "counts media without a decision and tasks that asked a question" "$FRONTS" \
  "[d['waiting']['media'], d['waiting']['reply'], d['waiting']['total'], d['waiting']['media_href']]" '[5, 2, 7, "media.html?filter=pending"]'
expect "each one comes with its link" "$FRONTS" \
  "[[r['source'], r['id'], r['href'], r['text']] for r in d['waiting']['replies']]" \
  '[["oracfit", "r-ask", "index.html", "qual fonte de verdade devo usar?"], ["agy-ponte", "agy:beelink:004-question", "task.html?id=agy%3Abeelink%3A004-question", "Do you want it published?"]]'
expect "a run the owner already answered is not waiting, nor is an answer without a question" "$FRONTS" \
  "[r['id'] for r in d['waiting']['replies']]" '["r-ask", "agy:beelink:004-question"]'
expect "the home page carries the same count" "$(curl -s "${AUTH[@]}" "$B/api/gui/home")" \
  "[d['waiting']['ok'], d['waiting']['media'], d['waiting']['reply'], d['waiting']['total']]" '[true, 5, 2, 7]'

echo "── pages and menu ──"
check "gallery page is served and talks to the media routes" \
  'P=$(curl -s "${AUTH[@]}" "$B/media.html"); grep -q "api/gui/media/review" <<<"$P" && grep -q "api/gui/media" <<<"$P" && grep -q "Aguardando" <<<"$P" && grep -q "Aprovados" <<<"$P" && grep -q "Recusados" <<<"$P"'
check "video plays inline and fits the width" \
  'P=$(curl -s "${AUTH[@]}" "$B/media.html"); C=$(curl -s "${AUTH[@]}" "$B/gui.css"); grep -q "playsinline" <<<"$P" && grep -q "\.md-player video" <<<"$C" && grep -q "max-width: 100%" <<<"$C"'
check "fronts page is served and reads the fronts route" \
  'P=$(curl -s "${AUTH[@]}" "$B/fronts.html"); grep -q "api/gui/fronts" <<<"$P" && grep -q "Sem frente" <<<"$P" && grep -q "id=\"waiting-box\"" <<<"$P"'
check "the home page has the waiting block on top, before the other alerts" \
  'in_order "$(curl -s "${AUTH[@]}" "$B/home.html")" "<main" "id=\"waiting-box\"" "id=\"needs-carlos\""'
check "menu: Votar, Galeria and Frentes come before Objetivos, and the waiting block is shared" \
  'J=$(curl -s "${AUTH[@]}" "$B/gui.js"); in_order "$J" "id: \"vote\"" "id: \"media\"" "id: \"fronts\"" "id: \"objectives\"" && grep -q "\"Frentes\"" <<<"$J" && grep -q "\"Galeria\"" <<<"$J" && grep -q "function renderWaiting" <<<"$J"'
check "the english gate knows the two new interface files" \
  'grep -q "\"panel/fronts.html\"" "$ROOT/bin/check-english.py" && grep -q "\"panel/media.html\"" "$ROOT/bin/check-english.py"'

if [ -x /usr/bin/chromium ] && [ -d "$HOME/.hermes/hermes-agent/node_modules/playwright" ]; then
  echo "── on a 412 px phone (headless Chromium) ──"
  UI_OUT=$(TOKEN="$TOKEN" PORT="$PORT" PW="$HOME/.hermes/hermes-agent/node_modules/playwright" node -e '
  const { chromium } = require(process.env.PW);
  (async () => {
    const browser = await chromium.launch({ executablePath: "/usr/bin/chromium", args: ["--no-sandbox"] });
    const base = "http://127.0.0.1:" + process.env.PORT;
    const ctx = await browser.newContext({ viewport: { width: 412, height: 915 }, extraHTTPHeaders: { Authorization: "Bearer " + process.env.TOKEN } });
    const page = await ctx.newPage();
    const out = {};
    const measure = () => page.evaluate(() => {
      const vw = window.innerWidth;
      let clipped = 0, small = 0, wide = 0;
      for (const el of document.querySelectorAll("body *")) {
        const r = el.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) continue;
        const st = getComputedStyle(el);
        if (st.display === "none" || st.visibility === "hidden") continue;
        if (r.right > vw + 1) clipped++;
      }
      for (const el of document.querySelectorAll(".md-actions .btn, .wt-item, .md-filter button, .fr-run")) {
        const r = el.getBoundingClientRect();
        if (r.height > 0 && r.height < 44) small++;
      }
      for (const el of document.querySelectorAll(".md-player video, .md-player img, .md-player audio")) {
        if (el.getBoundingClientRect().width > vw) wide++;
      }
      return { overflow: document.documentElement.scrollWidth > vw, clipped, small, wide };
    });
    await page.goto(base + "/media.html?filter=pending", { waitUntil: "domcontentloaded" });
    await page.waitForSelector(".md-card", { timeout: 10000 });
    await page.waitForTimeout(500);
    out.media = await measure();
    out.media.cards = await page.evaluate(() => document.querySelectorAll(".md-card").length);
    await page.click(".md-card .md-actions .btn.approve");
    await page.waitForFunction(() => /Aprovad/.test(document.querySelector(".md-card .md-result").textContent), { timeout: 10000 });
    out.approved = await page.evaluate(() => document.querySelector(".md-card .md-state").textContent.trim());
    await page.click(".md-filter button[data-filter=approved]");
    await page.waitForFunction(() => document.querySelectorAll(".md-card").length > 0 &&
      [...document.querySelectorAll(".md-card .md-state")].every((el) => /aprovad/i.test(el.textContent)), { timeout: 10000 });
    out.approvedFilter = await page.evaluate(() => document.querySelectorAll(".md-card").length);
    await page.goto(base + "/fronts.html", { waitUntil: "domcontentloaded" });
    await page.waitForSelector(".fr-card", { timeout: 10000 });
    await page.waitForTimeout(400);
    out.fronts = await measure();
    out.fronts.cards = await page.evaluate(() => document.querySelectorAll(".fr-card").length);
    out.fronts.waiting = await page.evaluate(() => document.querySelector("#waiting-box .wt-title").textContent.trim());
    await page.goto(base + "/home.html", { waitUntil: "domcontentloaded" });
    await page.waitForSelector("#waiting-box .wt-item", { timeout: 15000 });
    out.home = await page.evaluate(() => [document.querySelector("#waiting-box .wt-num").textContent.trim(),
      document.querySelector("#waiting-box .wt-label").textContent.trim()]);
    await browser.close();
    console.log(JSON.stringify(out));
  })().catch((err) => { console.error(err.message); process.exit(1); });
  ') || UI_OUT='{"error": "browser run failed"}'
  echo "    $UI_OUT" >&2
  expect "gallery fits a 412 px screen: no overflow, nothing clipped, no small button, media never wider" "$UI_OUT" \
    "[d['media']['overflow'], d['media']['clipped'], d['media']['small'], d['media']['wide']]" "[false, 0, 0, 0]"
  expect "gallery lists the pending files first" "$UI_OUT" "d['media']['cards']" "5"
  expect "approve from the phone changes the card" "$UI_OUT" "d['approved']" '"aprovado"'
  expect "the Aprovados filter shows only approved files" "$UI_OUT" "d['approvedFilter']" "2"
  expect "fronts fit a 412 px screen" "$UI_OUT" \
    "[d['fronts']['overflow'], d['fronts']['clipped'], d['fronts']['small'], d['fronts']['cards']]" "[false, 0, 0, 3]"
  expect "fronts open with the waiting block and its count" "$UI_OUT" "d['fronts']['waiting']" '"Espera por você (6)"'  # english-ok: pt-BR UI text asserted on purpose
  expect "the home page shows what waits, with its count" "$UI_OUT" "d['home']" '["4", "arquivos aguardando sua revisão"]'  # english-ok: pt-BR UI text asserted on purpose
else
  echo "  (headless Chromium or playwright not found: the 412 px checks were skipped)"
fi

echo "── without a queue and without plans ──"
PORT2=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
B2="http://127.0.0.1:$PORT2"
mkdir -p "$TMP/empty-logs"
HOME="$TMP/home" env -u ORACFIT_AGY_QUEUE ORACFIT_MEDIA_DIRS="$X" \
  python3 "$ROOT/bin/oracfit-panel-server.py" --panel-dir "$ROOT/panel" --logs-dir "$TMP/empty-logs" \
  --port "$PORT2" --bind 127.0.0.1 --auth-token "$TOKEN" >"$TMP/server2.log" 2>&1 &
SERVER2_PID=$!
for _ in $(seq 1 50); do curl -s -o /dev/null "$B2/login" && break; sleep 0.1; done
EMPTY=$(curl -s "${AUTH[@]}" "$B2/api/gui/fronts")
expect "no plans is said, not hidden" "$EMPTY" "[d['objectives']['present'], d['fronts'], d['no_front']]" '[false, [], false]'
expect "media still lists the extra folder, with no task and no front" "$(curl -s "${AUTH[@]}" "$B2/api/gui/media")" \
  "[[i['name'], i['tasks'], i['fronts'], i['state']] for i in d['items']]" '[["009-extra.wav", [], [], "pending"]]'
expect "nothing waits for the owner there but that file" "$EMPTY" \
  "[d['waiting']['media'], d['waiting']['reply'], d['waiting']['total']]" '[1, 0, 1]'

echo
echo "=== result: $pass PASS, $fail FAIL ==="
[ "$fail" -eq 0 ]
