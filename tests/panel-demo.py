#!/usr/bin/env python3
"""tests/panel-demo.py <empty dir> — a made-up project for the panel: used by the tests and to look at the pages.

Everything here is invented (an ice cream shop). It writes a queue checkout, the panel's logs, a board,
an OpenCode database with one live and one finished session, media, a vote round, owner's to-dos and two
plans whose quota tells a story: one spending too fast, one out until its reset with a heavy week.
Start a panel on it with the variables printed at the end.
"""
# english-ok-begin: made-up content the owner reads on screen, and the queue's own file and key names
from __future__ import annotations

import base64
import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

NOW = datetime.now(timezone.utc)
ROOT = Path(sys.argv[1]).resolve()
Q, LOGS = ROOT / "fila", ROOT / "work" / ".dispatch" / "logs"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def ago(minutes: float) -> str:
    return (NOW - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def ms(minutes: float) -> int:
    return int((NOW - timedelta(minutes=minutes)).timestamp() * 1000)


def write(path: Path, text) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


# ── the queue: two machines, tasks in every state ───────────────────────────
def task(machine: str, name: str, body: str, executor: str = "go", state: str = "done", answer: str = "", minutes: float = 60, live: list | None = None, card: str = "") -> None:
    suffix = "" if machine == "omarchy" else f"-{machine}"
    head = f"pasta: ~/Projects/sorveteria\nexecutor: {executor}\n# {body.splitlines()[0]}\n" + (f"\nCartão: {card}\n" if card else "")
    write(Q / f"tarefas{suffix}" / f"{name}.md", head + "\n" + "\n".join(body.splitlines()[1:]) + "\n")
    answers = Q / f"respostas{suffix}"
    if live:
        write(answers / f"{name}.live.jsonl", "".join(json.dumps({"t": ago(m), "tipo": k, "texto": t, **({"ferramenta": tool} if tool else {})}, ensure_ascii=False) + "\n" for m, k, t, tool in live))
    if state == "done":
        write(answers / f"{name}.json", {"ponte_segundos": 312.0, "ponte_fim": int((NOW - timedelta(minutes=minutes)).timestamp()), "ponte_executor": executor, "response": answer})
        write(answers / f"{name}.md", answer + "\n")
    elif state == "failed":
        write(answers / f"{name}.erro.txt", answer + "\n")


task("omarchy", "012-cardapio-celular", "Cardápio que abre no celular\nMontar a página do cardápio com fotos e preço.", state="running", card="sorveteria/12",
     live=[(9, "inicio", "pasta ~/Projects/sorveteria, 14 ferramentas", ""), (8, "plano", "✓ Ler o cardápio atual | ▶ Montar a página | ○ Testar no celular", ""),
           (7, "comando", "ls src/paginas", "run_command"), (7, "resultado", "inicio.html\nsobre.html", "run_command"),
           (5, "arquivo", "src/paginas/cardapio.html", "write_file"), (4, "comando", "npm test", "run_command"), (4, "resultado", "12 passaram, 1 falhou: preço sem vírgula", "run_command"),
           (2, "pensamento", "O teste do preço falhou porque o formato é americano. Vou usar a vírgula e rodar de novo.", ""), (1, "comando", "npm test -- preco", "run_command")])
task("omarchy", "011-fotos-sabores", "Fotos dos sabores em tamanho certo\nReduzir as fotos para abrir rápido.", state="done", minutes=95, card="sorveteria/11",
     answer="As 18 fotos ficaram com menos de 200 KB cada.\n\nTAREFA CONCLUIDA")
task("omarchy", "010-entrega-bairro", "Cálculo da entrega por bairro\nTabela de bairros e taxa.", state="failed", minutes=180, card="sorveteria/10",
     answer="a tarefa parou: a tabela de bairros não está na pasta")
task("omarchy", "013-aviso-loja-fechada", "Aviso de loja fechada\nMostrar quando a loja está fechada.", state="queued", card="sorveteria/13")
task("oficina", "007-cupom-natal", "Cupom de Natal\nCupom que valia até 24/12.", state="queued")
task("oficina", "006-video-papai-noel", "Vídeo do Papai Noel na sorveteria\nVídeo curto para as redes.", state="done", minutes=8 * 1440,
     answer="O vídeo ficou pronto em duas versões.\n\nQual das duas versões do Papai Noel vai para as redes?")
task("oficina", "005-panfleto-natal", "Panfleto de Natal\nPanfleto para imprimir.", state="failed", minutes=9 * 1440, answer="a impressora de teste não respondeu")
task("oficina", "004-nota-fiscal", "Nota fiscal automática\nEmitir a nota depois do pagamento.", state="done", minutes=26 * 60,
     answer="Funciona no ambiente de teste.\n\nPosso usar a conta da loja no ambiente de verdade?")
write(Q / "prontas" / "020-programa-pontos.md", "pasta: ~/Projects/sorveteria\nexecutor: go\n# Programa de pontos\n\nCartão: sorveteria/20\n\nA cada 10 sorvetes, um grátis.\n")
write(Q / "respostas" / "_status.json", {"rodando": [{"nome": "012-cardapio-celular", "inicio": ago(9)}], "fila": ["013-aviso-loja-fechada"], "feitas": ["011-fotos-sabores"], "erros": ["010-entrega-bairro"], "atualizado_em": ago(1)})
write(Q / "respostas-oficina" / "_status.json", {"rodando": [], "fila": ["007-cupom-natal"], "feitas": [], "erros": [], "atualizado_em": ago(4 * 1440)})
for name, minutes in (("006-papai-noel-1.png", 8 * 1440), ("006-papai-noel-2.png", 8 * 1440), ("011-sabores-morango.png", 95), ("011-sabores-limao.png", 95)):
    folder = Q / ("respostas-oficina" if name.startswith("006") else "respostas") / "midia"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(PNG + name.encode())
write(Q / "objetivos.yml", """planos:
  - id: site-novo
    titulo: "Site novo da sorveteria"
    meta: "Vender pelo celular até o verão acabar"
    objetivos:
      - titulo: "Cardápio e entrega"
        tarefas:
          - titulo: "Cardápio no celular"
            delegacoes:
              - 012-cardapio-celular
          - titulo: "Fotos dos sabores"
            delegacoes:
              - 011-fotos-sabores
          - titulo: "Entrega por bairro"
            delegacoes:
              - 010-entrega-bairro
  - id: natal
    titulo: "Campanha de Natal"
    meta: "Vender a taça de Natal"
    prazo: "24/12"
    objetivos:
      - titulo: "Divulgar"
        tarefas:
          - titulo: "Vídeo do Papai Noel"
            delegacoes:
              - 006-video-papai-noel
          - titulo: "Panfleto"
            delegacoes:
              - 005-panfleto-natal
          - titulo: "Cupom"
            delegacoes:
              - 007-cupom-natal
""")
subprocess.run(["git", "init", "-q", "-b", "main", str(Q)], check=True)
subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(ROOT / "fila.git")], check=True)
for args in (["config", "user.email", "demo@example.com"], ["config", "user.name", "demo"], ["add", "-A"], ["commit", "-qm", "demo"],
             ["remote", "add", "origin", str(ROOT / "fila.git")], ["push", "-q", "-u", "origin", "main"]):
    subprocess.run(["git", "-C", str(Q), *args], check=True)

# ── the board ────────────────────────────────────────────────────────────────
AGENTS = {"DeepSeek V4.1 Flash": {"color": "#5b83ff", "executor": "go"}, "Kimi K3.2": {"color": "#26c6a8"}, "GLM 5.4": {"color": "#a86bff", "executor": "glm"},
          "Codex": {"color": "#8fa3a6", "quota": "codex"}, "Claude": {"color": "#d97757"}}


def card(cid: str, title: str, status: str, stage: str, doer: str, order: int, **kw) -> dict:
    return {"id": cid, "num": cid, "title": title, "status": status, "stage": stage, "doer": doer, "order": order, "updated_at": ago(300), **kw}


write(ROOT / "quadro.json", {"meta": {"title": "Sorveteria", "about": "Tudo aqui é inventado, para ver o painel funcionando.", "agents": AGENTS, "live_stage": "shipped",
      "stages": [["site", "Site novo"], ["shop", "Loja"], ["later", "Depois"], ["shipped", "Já no ar"]], "supports": ["Claude revisa", "GLM 5.4 testa"]},
      "cards": [
          card("9", "Escolher como cobrar a entrega", "decide", "site", "Claude", 100, note="Falta a sua decisão", detail="A entrega pode ser grátis acima de um valor ou cobrada por bairro.",
               recommendation="Cobrar por bairro.\n- Por quê: os bairros longe custam mais, e grátis para todos come o lucro.\n- O que muda: a taxa aparece antes de pagar."),
          card("14", "Aceitar encomenda de bolo gelado?", "decide", "shop", "", 200, detail="Precisa de dois dias de antecedência."),
          card("10", "Cálculo da entrega por bairro", "queue", "site", "DeepSeek V4.1 Flash", 100, depends=["9"], support="Claude revisa"),
          card("13", "Aviso de loja fechada", "queue", "site", "DeepSeek V4.1 Flash", 200),
          card("15", "Jogo da casquinha na página de espera", "queue", "later", "Kimi K3.2", 300, depends=["12"]),
          card("16", "Site abrir em um segundo", "doing", "site", "Codex", 400, detail="Marca antiga: nenhum robô está nele."),
          card("20", "Programa de pontos", "queue", "later", "DeepSeek V4.1 Flash", 500),
          card("12", "Cardápio que abre no celular", "queue", "site", "DeepSeek V4.1 Flash", 600, depends=["11"], support="GLM 5.4 testa"),
          card("11", "Fotos dos sabores em tamanho certo", "queue", "site", "GLM 5.4", 700),
          card("17", "Busca por sabor", "queue", "site", "GLM 5.4", 800, depends=["12"]),
          card("8", "Taça de Natal no cardápio", "decide", "shop", "Claude", 900, detail="Entra só em dezembro."),
          card("1", "Página inicial", "live", "shipped", "", 100), card("2", "Endereço e horário", "live", "shipped", "", 200)]})
LOGS.mkdir(parents=True, exist_ok=True)
REPO = Path(__file__).resolve().parent.parent
subprocess.run([sys.executable, str(REPO / "bin" / "board-import.py"), "--board", "sorveteria", "--logs-dir", str(LOGS), str(ROOT / "quadro.json")], check=True, stdout=subprocess.DEVNULL)
# a second project, with columns of its own, and the registry that says what belongs to each
write(ROOT / "quadro2.json", {"meta": {"title": "Padaria da esquina", "agents": {"Kimi K3.2": {"color": "#26c6a8"}}, "columns": [["queue", "Fila"], ["oven", "No forno"], ["served", "Servido"]]},
      "cards": [card("1", "Lista de pães do dia", "queue", "", "Kimi K3.2", 100), card("2", "Encomenda pelo celular", "oven", "", "Kimi K3.2", 200, depends=["1"]),
                card("4", "Encomendar pelo celular de verdade", "queue", "", "", 250, play="https://padaria.example/teste", blocks="abertura"), card("3", "Aviso de fornada", "served", "", "", 300)]})
subprocess.run([sys.executable, str(REPO / "bin" / "board-import.py"), "--board", "padaria", "--logs-dir", str(LOGS), str(ROOT / "quadro2.json")], check=True, stdout=subprocess.DEVNULL)
write(LOGS / "projects.jsonl", json.dumps({"v": 1, "ts": ago(500), "op": "set", "id": "padaria", "set": {"title": "Padaria da esquina", "color": "#ffb400", "order": 2, "boards": ["padaria"], "folders": ["padaria*"]}}) + "\n")

# ── an OpenCode database: one agent at work now, one that finished ───────────
DB = ROOT / "opencode.db"
con = sqlite3.connect(DB)
con.executescript("""
CREATE TABLE session (id text PRIMARY KEY, project_id text NOT NULL, parent_id text, slug text NOT NULL, directory text NOT NULL, title text NOT NULL, version text NOT NULL,
  summary_additions integer, summary_deletions integer, summary_files integer, cost real DEFAULT 0 NOT NULL, tokens_input integer DEFAULT 0 NOT NULL, tokens_output integer DEFAULT 0 NOT NULL,
  tokens_reasoning integer DEFAULT 0 NOT NULL, tokens_cache_read integer DEFAULT 0 NOT NULL, tokens_cache_write integer DEFAULT 0 NOT NULL, agent text, model text, time_created integer NOT NULL, time_updated integer NOT NULL);
CREATE TABLE message (id text PRIMARY KEY, session_id text NOT NULL, time_created integer NOT NULL, time_updated integer NOT NULL, data text NOT NULL);
CREATE TABLE part (id text PRIMARY KEY, message_id text NOT NULL, session_id text NOT NULL, time_created integer NOT NULL, time_updated integer NOT NULL, data text NOT NULL);
CREATE TABLE todo (session_id text NOT NULL, content text NOT NULL, status text NOT NULL, priority text NOT NULL, position integer NOT NULL, time_created integer NOT NULL, time_updated integer NOT NULL);
""")


def session(sid: str, title: str, model: str, start: float, prompt: str, parts: list, finished: bool, todo: list) -> None:
    last = min(m for m, _ in parts)
    con.execute("INSERT INTO session (id,project_id,slug,directory,title,version,tokens_input,tokens_output,agent,model,time_created,time_updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (sid, "p", sid, "/srv/sorveteria", title, "1.19.6", 48210, 3920, "build", json.dumps({"id": model, "providerID": "opencode-go"}), ms(start), ms(last)))
    con.execute("INSERT INTO message VALUES (?,?,?,?,?)", (sid + "-u", sid, ms(start), ms(start), json.dumps({"role": "user", "time": {"created": ms(start)}})))
    con.execute("INSERT INTO part VALUES (?,?,?,?,?,?)", (sid + "-u0", sid + "-u", sid, ms(start), ms(start), json.dumps({"type": "text", "text": prompt})))
    con.execute("INSERT INTO message VALUES (?,?,?,?,?)", (sid + "-a", sid, ms(start) + 1, ms(last), json.dumps(
        {"role": "assistant", "modelID": model, "providerID": "opencode-go", "time": {"created": ms(start) + 1, **({"completed": ms(last)} if finished else {})}, **({"finish": "stop"} if finished else {})})))
    for i, (minutes, part) in enumerate(parts):
        con.execute("INSERT INTO part VALUES (?,?,?,?,?,?)", (f"{sid}-a{i:03d}", sid + "-a", sid, ms(minutes), ms(minutes), json.dumps(part, ensure_ascii=False)))
    for i, (text, status) in enumerate(todo):
        con.execute("INSERT INTO todo VALUES (?,?,?,?,?,?,?)", (sid, text, status, "medium", i, ms(start), ms(last)))


def tool(name: str, given: dict, output: str = "", status: str = "completed") -> dict:
    return {"type": "tool", "tool": name, "callID": "c", "state": {"status": status, "input": given, **({"output": output} if output else {})}}


session("ses_busca", "Busca por sabor", "deepseek-v4.1-flash", 14, "Fazer a busca por sabor no cardápio.\nCartão: sorveteria/17", [
    (13, {"type": "reasoning", "text": "Primeiro preciso ver como os sabores estão guardados."}), (13, tool("read", {"filePath": "/srv/sorveteria/dados/sabores.json"}, "[{\"nome\":\"morango\"}]")),
    (11, {"type": "text", "text": "Os sabores estão num arquivo só, então a busca pode rodar no próprio celular."}), (9, tool("edit", {"filePath": "/srv/sorveteria/src/busca.js"}, "ok")),
    (6, tool("bash", {"command": "npm test", "description": "testes"}, "14 passaram")), (3, {"type": "reasoning", "text": "Falta achar “maracujá” quando a pessoa escreve sem acento. Vou tirar os acentos dos dois lados antes de comparar."}),
    (1, tool("edit", {"filePath": "/srv/sorveteria/src/busca.js"}, status="running"))], False,
    [("Ver como os sabores estão guardados", "completed"), ("Escrever a busca", "completed"), ("Achar sem acento", "in_progress"), ("Testar no celular", "pending")])
session("ses_horario", "Horário de verão no rodapé", "kimi-k3.2-flash", 400, "Mostrar o horário de verão no rodapé.", [
    (398, tool("edit", {"filePath": "/srv/sorveteria/src/rodape.js"}, "ok")), (396, {"type": "text", "text": "Pronto: o rodapé mostra o horário de verão até o carnaval."})], True, [])
con.commit()
con.close()

# ── votes, the owner's to-dos and the plans' quota ──────────────────────────
VOTES = ROOT / "votos"
(VOTES / "media").mkdir(parents=True, exist_ok=True)
for n in ("a", "b"):
    (VOTES / "media" / f"logo-{n}.png").write_bytes(PNG + n.encode())
write(VOTES / "rodadas.json", [{"id": "logo-novo", "pergunta": "Qual logo combina mais com a sorveteria?", "opcoes": [
    {"id": n, "label": f"Logo {n.upper()}", "arquivo": str(VOTES / "media" / f"logo-{n}.png")} for n in ("a", "b")]}])


def plan(pid: str, label: str, short: float, hours: float, week: float, days: float, extra: int = 0) -> dict:
    at = lambda h: (NOW + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    return {"id": pid, "label": label, "provider": pid, "tier": "TIER_2_WORK", "policy": "PACE_TO_RESET", "unit": "pct", "reserve_pct": 0.05, "agent_cutoff_pct": 0.95, "windows": [
        {"window_id": "short_5h", "label": "Janela 5h", "limit": 100, "used": short, "reset_at": at(hours)},
        {"window_id": "weekly", "label": "Semanal", "limit": 100, "used": week, "reset_at": at(days * 24), "extra_resets": extra}]}


write(ROOT / "planos.json", {"schema_version": "1.0", "updated_at": ago(0), "subscriptions": [
    plan("glm", "GLM Coding Plan (Z.ai)", 71, 3.67, 60, 4, 1), plan("codex", "Codex (OpenAI)", 100, 1, 45, 6)]})
print(f"ORACFIT_OPENCODE_DB={DB}\nORACFIT_VOTES_DIR={VOTES}\nORACFIT_SUBSCRIPTIONS={ROOT / 'planos.json'}\nORACFIT_MACHINE=oficina\nLOGS={LOGS}\nQUEUE={Q}")
# english-ok-end
