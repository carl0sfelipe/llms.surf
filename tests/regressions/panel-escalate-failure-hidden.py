#!/usr/bin/env python3
# english-ok-begin: data files of the panel keep Portuguese keys
"""Proof: failure_runs in bin/oracfit-panel-server.py hides real escalate failures behind older passes.

dispatch-escalate.sh writes rows to escalate-ledger.jsonl with no 'ts' key (e.g. result='blocked').
normalize_dispatch maps them to ts=None -> failure_runs uses ts=''. Its check for a more recent pass
does `(r.get('ts') or '') > ts`, which is True for ANY pass that has a timestamp — even a pass from days
BEFORE this failure. So the unresolved failure disappears and /api/gui/steps reports 'Nenhuma falha esperando'.

Runs bin/oracfit-panel-server.py on a free local port with every data folder in a temp dir.
Exits 1 printing one 'BUG SHOWN: expected ..., got ...' line when the bug reproduces, 0 when fixed.
"""
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "bin" / "oracfit-panel-server.py"


def get_json(url: str, token: str):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token}, method="GET")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8") or "{}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="esc-hidden-") as tmp_s:
        tmp = Path(tmp_s)
        logs = tmp / "work" / ".dispatch" / "logs"
        logs.mkdir(parents=True)
        root = tmp / "root"
        (root / "ledger").mkdir(parents=True)
        # Older pass for the same task, before the escalate failure below.
        (root / "ledger" / "ledger.jsonl").write_text(json.dumps({
            "task_name": "task-alpha", "model": {"id": "m1"},
            "started_at": "2026-12-01T10:00:00Z", "oracle_status": "passou", "runner_exit": "0",
        }) + "\n", encoding="utf-8")
        (root / "model-registry.json").write_text(
            json.dumps({"models": [{"id": "m1", "id_status": "OK"}]}), encoding="utf-8")
        q = tmp / "queue"
        (q / "tarefas").mkdir(parents=True)
        (tmp / "home").mkdir()

        token = "tok-" + os.urandom(12).hex()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]

        env = dict(os.environ)
        env.update({
            "HOME": str(tmp / "home"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "ORACFIT_MEDIA_DIRS": "",
        })
        env.pop("ORACFIT_AGY_QUEUE", None)
        env.pop("ORACFIT_VOTES_DIR", None)

        proc = subprocess.Popen([
            sys.executable, "-B", str(SERVER),
            "--panel-dir", str(ROOT / "panel"), "--logs-dir", str(logs),
            "--oracfit-root", str(root),
            "--owner-actions", str(tmp / "owner.jsonl"),
            "--agy-queue", str(q), "--port", str(port), "--bind", "127.0.0.1",
            "--auth-token", token,
        ], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        base = f"http://127.0.0.1:{port}"
        try:
            up = False
            for _ in range(100):
                try:
                    c, _ = get_json(base + "/api/gui/csrf", token)
                    if c == 200:
                        up = True
                        break
                except (urllib.error.URLError, OSError, http.client.HTTPException):
                    pass
                time.sleep(0.05)
            if not up:
                print("server did not come up", file=sys.stderr)
                return 2

            # Exact row written by dispatch-escalate.sh on blocked (it has no 'ts' key).
            (logs / "escalate-ledger.jsonl").write_text(json.dumps({
                "task_name": "task-alpha", "mode": 2, "result": "blocked",
                "tiers_used": 3, "total_s": 120, "last_error": "oracle failed",
            }) + "\n", encoding="utf-8")

            _c, steps_doc = get_json(base + "/api/gui/steps", token)
            falhas = next(s for s in steps_doc["steps"] if s["id"] == "falhas")

            item = falhas.get("item") or {}
            if falhas.get("state") != "feito" and item.get("task") == "task-alpha":
                return 0

            print(
                "BUG SHOWN: expected unresolved escalate failure of task-alpha to appear in the falhas "
                "step despite an older pass, got "
                f"state={falhas.get('state')} title={falhas.get('title')!r} item={falhas.get('item')}"
            )
            return 1
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


if __name__ == "__main__":
    sys.exit(main())
# english-ok-end
