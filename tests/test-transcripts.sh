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
ok "without the token nothing is accepted"             "$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d '{"machine":"x","quotas":{}}' "$B/api/agent/session")" 401

# english-ok-end
echo "PASS=$PASS FAIL=$FAIL"
[ "$FAIL" = 0 ]
