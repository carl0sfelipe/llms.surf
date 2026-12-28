#!/usr/bin/env bash
# Sessions kept as transcripts (Claude Code format), read here and sent to a panel on another machine.
# Everything here is invented.
set -u
# english-ok-begin: the made-up content is Portuguese, as on the pages it checks
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"; PASS=0; FAIL=0; SRV=""
trap '[ -n "$SRV" ] && kill "$SRV" 2>/dev/null; rm -rf "$TMP"' EXIT
export HOME="$TMP/home" PYTHONDONTWRITEBYTECODE=1 NO_PROXY=localhost,127.0.0.1 no_proxy=localhost,127.0.0.1
export ORACFIT_OPENCODE_DB="$TMP/none.db" ORACFIT_TRANSCRIPTS="~/fila/*/.cc/projects" ORACFIT_MACHINE=oficina; unset ORACFIT_GUI_TOKEN
mkdir -p "$HOME"
ok() { if [ "$2" = "$3" ]; then PASS=$((PASS+1)); echo "  PASS: $1"; else FAIL=$((FAIL+1)); echo "  FAIL: $1 (got: ${2:0:200}; want: $3)"; fi; }

python3 - "$HOME/fila" <<'PY'
import json, os, sys, time
from datetime import datetime, timezone
from pathlib import Path
now = time.time()
iso = lambda ago: datetime.fromtimestamp(now - ago, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.500Z")
def session(project, sid, ago, rows):
    p = Path(sys.argv[1]) / project / ".cc/projects/-work" / f"{sid}.jsonl"; p.parent.mkdir(parents=True, exist_ok=True)
    base = {"sessionId": sid, "cwd": f"/home/bia/fila/{project}", "version": "2.1.0", "isSidechain": False}
    p.write_text("".join(json.dumps({**base, **r}, ensure_ascii=False) + "\n" for r in rows)); os.utime(p, (now - ago,) * 2)
def user(ago, content, **kw): return {"type": "user", "timestamp": iso(ago), "message": {"role": "user", "content": content}, **kw}
def said(ago, *blocks, stop=None, **kw): return {"type": "assistant", "timestamp": iso(ago), "message": {"role": "assistant", "model": "glm-5.4", "stop_reason": stop, "content": list(blocks)}, **kw}
call = lambda i, name, **given: {"type": "tool_use", "id": i, "name": name, "input": given}
back = lambda i, out, bad=False: {"type": "tool_result", "tool_use_id": i, "content": [{"type": "text", "text": out}], "is_error": bad}
session("sorveteria", "aaaaaaaa-0000-4000-8000-000000000001", 60, [
    {"type": "summary", "summary": "x"}, user(900, "<command-name>/init</command-name>"),
    user(890, "REGRAS da fila: não publicar.\nTASK\nMostrar o preço por bola no cardápio. Só no celular."),
    said(880, {"type": "thinking", "thinking": "O preço está em precos.json."}), said(879, call("c1", "Read", file_path="/f/precos.json")), user(870, [back("c1", "bola: 9, api_key=abcdefgh12345678")]),
    said(300, call("c2", "TodoWrite", todos=[{"content": "Ler o preço", "status": "completed"}, {"content": "Mostrar", "status": "in_progress"}])), user(299, [back("c2", "ok")]),
    said(200, call("c3", "Edit", file_path="/f/cardapio.html")), user(190, [back("c3", "não achei o trecho", True)]),
    said(100, {"type": "text", "text": "conversa de um ajudante"}, isSidechain=True), said(90, {"type": "thinking", "thinking": "Vou editar de outro jeito."}), said(60, call("c4", "Bash", command="npm test"))])
session("padaria", "bbbbbbbb-0000-4000-8000-000000000002", 500, [user(900, "Arrumar a vitrine"), said(500, {"type": "text", "text": "Vitrine pronta."}, stop="end_turn")])
session("quitanda", "cccccccc-0000-4000-8000-000000000003", 7000, [user(8000, "Contar caixas"), said(7000, {"type": "text", "text": "Contando"})])
session("feira", "dddddddd-0000-4000-8000-000000000004", 30, [user(40, "Montar a barraca"), said(30, {"type": "text", "text": "API Error: 429 limite da janela"}, isApiErrorMessage=True, stop="stop_sequence")])
broken = Path(sys.argv[1]) / "feira/.cc/projects/-work/eeeeeeee-0000-4000-8000-000000000005.jsonl"; broken.write_text('{"type": "assistant", "message"\nnot json\n[]\n')
PY

look() { python3 -c "
import sys; sys.path.insert(0, '$ROOT/bin')
import lib_sessions as ls
S = {i['folder'].split('/')[-1]: i for i in ls.local_sessions()['items']}
a = S['sorveteria']; t = ls.local_timeline(a['session_id'])
print($1)"; }
echo "── reading ──"
ok "one item per session, a broken file hides nothing" "$(look 'sorted(S)')" "['feira', 'padaria', 'quitanda', 'sorveteria']"
ok "the work is the title, not the rules of the queue" "$(look 'a["title"]')" "Mostrar o preço por bola no cardápio."
ok "it says which model works, not which CLI"          "$(look '(a["executor"], a["model"])')" "('glm', 'glm-5.4')"
ok "running, ended, cut by the limit and gone quiet"   "$(look '[(S[k]["state"], S[k]["stale"]) for k in ("sorveteria", "padaria", "feira", "quitanda")]')" "[('running', False), ('done', False), ('failed', False), ('failed', True)]"
ok "the last thought and the last call"                "$(look '(a["last_thought"]["text"], a["last_call"]["tool"], a["last_call"]["text"], a["last_call"]["status"])')" "('Vou editar de outro jeito.', 'Bash', 'npm test', 'running')"
ok "an output is joined to its call, with the time"    "$(look '[(e["status"], e.get("seconds")) for e in t["events"] if e["kind"] == "call"][:3]')" "[('completed', 9.0), ('completed', 1.0), ('error', 10.0)]"
ok "the plan, and no helper talk"                      "$(look '([p["status"] for p in t["now"]["plan"]], "ajudante" in str(t))')" "(['done', 'doing'], False)"
ok "a key in an output is masked"                      "$(look '"abcdefgh12345678" in str(t)')" False
ok "off when nobody says where they are"               "$(ORACFIT_TRANSCRIPTS= python3 -c "import sys; sys.path.insert(0,'$ROOT/bin'); import lib_sessions as ls; print(len(ls.local_sessions()['items']))")" 0

echo "── a board that lives in two places ──"
ok "each side keeps what the other does not know yet" "$(python3 - "$ROOT" "$TMP/two" <<'PY'
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1] + "/bin")
import lib_board as lb
logs, box = Path(sys.argv[2]) / "logs", Path(sys.argv[2]) / "queue/boards"; box.mkdir(parents=True); logs.mkdir()
clock = iter(f"2027-01-01T10:{m:02d}:00.000000Z" for m in range(60)); lb.now_iso = lambda: next(clock)
n = [0]
def file(at, seen=None, extra=(), drop=(), **over):  # the other side writes its file
    cards = [{"id": i, "num": i, "title": f"Bolo {i}", "status": "queue", "detail": "", "updated_at": at, **over.get("c" + i, {})} for i in "123" if i not in drop] + list(extra)
    n[0] += 1; p = box / "loja.json"; p.write_text(json.dumps({"meta": {"title": "Loja", **({"seen": seen} if seen is not None else {})}, "cards": cards})); os.utime(p, (n[0], n[0]))
    return lb.take_inbox(logs, box)
card = lambda i: lb.load(logs, "loja")["cards"].get(i); marks = lambda: lb.marks(logs, "loja")
assert file("2027-01-01T09:00:00Z", "") == [] and len(lb.load(logs, "loja")["cards"]) == 3 and marks()["changes"] == []
lb.apply(logs, "loja", "update", "1", {"status": "live", "result": "ok"}); lb.apply(logs, "loja", "create", "n-1", {"title": "Torta"}); lb.apply(logs, "loja", "delete", "3")
m = marks(); assert [(c["id"], sorted(c["set"]), c["new"]) for c in m["changes"]] == [("1", ["result", "status"], False), ("n-1", ["status", "title"], True)] and m["deleted"][0]["id"] == "3"
# the other side edits the same card later, without having seen the mark: its text comes in, the mark stays
file("2027-01-01T11:00:00Z", "", c1={"detail": "Com calda"})
assert (card("1")["status"], card("1")["detail"], card("3")) == ("live", "Com calda", None) and len(marks()["changes"]) == 2
# it takes the marks and says so: nothing is left to send, and from here on its word counts again
file("2027-01-01T11:10:00Z", m["until"], [{"id": "n-1", "title": "Torta", "status": "queue", "updated_at": "2027-01-01T11:10:00Z"}], ["3"], c1={"detail": "Com calda", "status": "live", "result": "ok"})
assert marks()["changes"] == [] and marks()["deleted"] == [], marks()
file("2027-01-01T11:20:00Z", m["until"], c1={"status": "review"}); assert card("1")["status"] == "review"
before = (logs / "boards/loja.jsonl").stat().st_size; file("2027-01-01T11:20:00Z", m["until"], c1={"status": "review"}); assert (logs / "boards/loja.jsonl").stat().st_size == before
(box / "loja.json").write_text("{half"); assert len(lb.take_inbox(logs, box)) == 1 and lb.take_inbox(logs, box) == [] and card("1")
print("ok")
PY
)" ok

echo "── sent to a panel on another machine ──"
PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()'); B="http://127.0.0.1:$PORT"
mkdir -p "$TMP/far" "$TMP/root/ledger"; for f in "$ROOT"/*; do [ "$(basename "$f")" = ledger ] || ln -s "$f" "$TMP/root/"; done; : > "$TMP/root/ledger/ledger.jsonl"
T="made-up-token-made-up-token-0001"; printf '%s' "$T" > "$TMP/token"
HOME="$TMP/farhome" ORACFIT_MACHINE=servidor ORACFIT_TRANSCRIPTS= ORACFIT_GUI_TOKEN="$T" python3 "$ROOT/bin/oracfit-todo-server.py" --panel-dir "$ROOT/panel" --logs-dir "$TMP/far/logs" --port "$PORT" \
  --agy-queue "$TMP/far/no-queue" --oracfit-root "$TMP/root" --owner-actions "$TMP/far/actions.jsonl" > "$TMP/server.log" 2>&1 & SRV=$!
for _ in $(seq 50); do curl -s -o /dev/null "$B/login" && break; sleep 0.1; done
far() { curl -s -H "Authorization: Bearer $T" "$B$1"; }
ok "every session is accepted, and the quotas too"     "$(python3 "$ROOT/bin/session-report.py" --panel "$B" --token-file "$TMP/token" --quotas --once 2>&1)" "4 sent, 0 refused"
ok "the panel shows them with the machine's name"      "$(far /api/gui/delegations | python3 -c "import json,sys; print(sorted((i['title'][:12], i['machine'], i['state']) for i in json.load(sys.stdin)['items'] if i['state']=='running'))")" "[('Mostrar o pr', 'oficina', 'running')]"
ok "and opens the thought there"                       "$(far /api/gui/delegations/oc:oficina:aaaaaaaa-0000-4000-8000-000000000001 | grep -c 'Vou editar de outro jeito')" 1
python3 "$ROOT/bin/lib_projects.py" --logs-dir "$TMP/far/logs" <(echo '[{"id":"loja","title":"Loja"}]') >/dev/null
mkdir -p "$TMP/far/no-queue/boards"; printf '{"meta":{"title":"Feira"},"cards":[{"id":"1","title":"Suco","status":"queue"}]}' > "$TMP/far/no-queue/boards/feira.json"
ok "a board waiting in the queue is there from the first page" "$(far /api/gui/boards | grep -c '"feira"')" 1
CS=$(far /api/gui/csrf | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
curl -s -o /dev/null -X POST -H "Authorization: Bearer $T" -H "X-CSRF-Token: $CS" -H 'Content-Type: application/json' -d '{"board":"loja","op":"create","id":"9","set":{"title":"Bolo de milho"}}' "$B/api/gui/board"
python3 "$ROOT/bin/session-report.py" --panel "$B" --token-file "$TMP/token" --marks-to "$TMP/marks" --once >/dev/null 2>&1
ok "what the owner changed there comes back as a file" "$(python3 -c "import json; print([c['title'] for c in json.load(open('$TMP/marks/loja.json'))['changes']])")" "['Bolo de milho']"
mkdir -p "$TMP/fake"; printf '#!/bin/sh\necho "$*" >> "%s/ctl"\n' "$TMP" > "$TMP/fake/systemctl"; chmod +x "$TMP/fake/systemctl"
UNIT="$HOME/.config/systemd/user/llms-surf-sessions.service"; inst() { PATH="$TMP/fake:$PATH" bash "$ROOT/bin/session-report-install.sh" "$@" 2>&1; }
chmod 644 "$TMP/token"; ok "the installer refuses a token others can read" "$(inst install --panel "$B" --token-file "$TMP/token" | grep -c 'chmod 600')$([ -f "$UNIT" ] && echo x)" 1
chmod 600 "$TMP/token"; ok "and a panel that does not answer" "$(inst install --panel http://127.0.0.1:9 --token-file "$TMP/token" | grep -c 'nothing installed')$([ -f "$UNIT" ] && echo x)" 1
inst install --panel "$B" --token-file "$TMP/token" --machine oficina --transcripts "$ORACFIT_TRANSCRIPTS" --marks-to "$TMP/marks" > "$TMP/inst.log"
ok "installs one service, without the token in it"     "$(grep -c 'on:' "$TMP/inst.log") $(grep -c "$T" "$UNIT") $(grep -c 'restart llms-surf-sessions' "$TMP/ctl")" "1 0 1"
if command -v systemd-analyze >/dev/null; then ok "that systemd understands" "$(systemd-analyze verify --user "$UNIT" 2>&1 | grep -c 'llms-surf-sessions')" 0; fi
ok "and takes it away"                                 "$(inst remove | grep -c removed)$([ -e "$UNIT" ] && echo x) $(inst status | grep -c 'not installed')" "1 1"
ok "without the token nothing is accepted"             "$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d '{"machine":"x","quotas":{}}' "$B/api/agent/session")" 401

# english-ok-end
echo "PASS=$PASS FAIL=$FAIL"
[ "$FAIL" = 0 ]
