#!/usr/bin/env python3
"""tests/memory-demo.py <port> <token file> — a made-up AI Memory server: the few read-only routes bin/lib_memory.py uses.

Invented content only. It counts its calls at /calls so a test can see that pages do not call it.
"""
# english-ok-begin: made-up content the owner reads on screen
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

TOKEN = Path(sys.argv[2]).read_text().strip()
NOW = datetime.now(timezone.utc)
CALLS = {"n": 0}


def ago(minutes: float) -> str:
    return (NOW - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.120Z")


def obs(minutes: float, kind: str, title: str, body: str = "") -> dict:
    return {"kind": kind, "title": title, "body": body, "created_at": ago(minutes)}


SESSIONS = {
    "0198f0a2-aaaa-7e5f-8a9b-000000000001": {"project": "padaria-site", "cwd": "/home/ana/trabalho/padaria-site", "agent_kind": "claude-code", "start": 40, "end": None, "obs": [
        obs(40, "session-start", "session"), obs(39, "user-prompt", "User prompt", "<contexto>coisas do gancho</contexto>\nFazer a lista de pães do dia abrir no celular."),
        obs(30, "pre-tool-use", "tool file: Edit", "tool_family: file\ntool_name: Edit\ntool_call_id: c1"), obs(30, "post-tool-use", "tool file: Edit", "tool_family: file\ntool_name: Edit\ntool_call_id: c1\noutcome: success\n---\nsrc/paes.html mudou, chave sk-demo000000000000000000000000"),
        obs(12, "stop", "stop", "A lista já abre no celular. Falta a foto do pão de queijo."), obs(3, "pre-tool-use", "tool non-file: Bash", "tool_family: non-file\ntool_name: Bash")]},
    "0198f0a2-bbbb-7e5f-8a9b-000000000002": {"project": "sorveteria", "cwd": "/home/bia/sorveteria", "agent_kind": "codex", "start": 300, "end": 250, "obs": [
        obs(300, "user-prompt", "User prompt", "Revisar o preço dos sabores."), obs(251, "stop", "stop", "Revisado: nenhum preço mudou."), obs(250, "session-end", "end")]},
    "0198f0a2-cccc-7e5f-8a9b-000000000003": {"project": "tmp", "cwd": "/tmp/x", "agent_kind": "claude-code", "start": 700, "end": None, "obs": [
        obs(700, "user-prompt", "User prompt", "Testar uma ideia solta.")]},
    "0198f0a2-dddd-7e5f-8a9b-000000000004": {"project": "antigo", "cwd": "/home/ana/antigo", "agent_kind": "codex", "start": 90000, "end": 89000, "obs": [obs(90000, "user-prompt", "User prompt", "Coisa de dois meses atrás.")]},
}
PROJECTS = ["padaria-site", "sorveteria", "tmp", "antigo", "scratchpad"]
# english-ok-end


def summary(sid: str) -> dict:
    s = SESSIONS[sid]
    return {"session_id": sid, "cwd": s["cwd"], "agent_kind": s["agent_kind"], "started_at": ago(s["start"]), "ended_at": ago(s["end"]) if s["end"] else None,
            "observation_count": len(s["obs"]), "actor_user": None, "consolidation": None}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def answer(self, status: int, doc) -> None:
        data = json.dumps(doc).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        url, q = urlparse(self.path), {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        if url.path == "/calls":
            self.answer(200, CALLS)
            return
        CALLS["n"] += 1
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self.answer(401, {"error": "unauthorized"})
            return
        parts = [unquote(p) for p in url.path.split("/")[1:]]
        if parts == ["api", "v1", "projects"]:
            self.answer(200, [{"workspace_id": "w", "workspace_name": "default", "project_id": n, "project_name": n, "page_count": 3, "last_updated": ago(60 * (i + 1))} for i, n in enumerate(PROJECTS)])
        elif len(parts) == 7 and parts[6] == "sessions" and parts[5] in PROJECTS:
            mine = [summary(sid) for sid, s in SESSIONS.items() if s["project"] == parts[5]]
            self.answer(200, {"sessions": [m for m in mine if q.get("include_open") == "true" or m["ended_at"]][:int(q.get("limit", 20))]})
        elif len(parts) == 9 and parts[8] == "observations" and parts[7] in SESSIONS:
            rows = [o for o in SESSIONS[parts[7]]["obs"] if o["kind"] in q.get("kinds", o["kind"]).split(",")]
            rows = rows[::-1] if q.get("order") == "desc" else rows
            self.answer(200, {"session": summary(parts[7]), "observations": rows[:int(q.get("limit", 50))], "total": len(rows), "order": q.get("order", "asc")})
        else:
            self.answer(404, {"error": "not found"})


ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
