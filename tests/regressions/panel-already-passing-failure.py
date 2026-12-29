#!/usr/bin/env python3
# english-ok-begin: data files of the panel keep Portuguese keys
"""Proof: bin/oracfit-panel-server.py treats escalate result='already-passing' as a failed dispatch.

bin/dispatch-escalate.sh (lines 287-291): when the oracle already passes before dispatching, it prints
'oráculo já passa ANTES do dispatch — nada a fazer', writes {"task_name":...,"result":"already-passing",
"tiers_used":0} to escalate-ledger.jsonl and exits 0.
normalize_dispatch() sets '"ok": e.get("result") == "success"' -> False, so failure_runs() turns it into
an active failure in GET /api/gui/steps ('Uma tarefa falhou', 'O robô tentou e não conseguiu terminar.'),
asking the owner to retry/discard a task whose oracle already passes.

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
    with tempfile.TemporaryDirectory(prefix="esc-already-") as tmp_s:
        tmp = Path(tmp_s)
        logs = tmp / "work" / ".dispatch" / "logs"
        logs.mkdir(parents=True)
        root = tmp / "root"
        (root / "ledger").mkdir(parents=True)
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

            # Exact row written by dispatch-escalate.sh when run_oracle passes before dispatch.
            (logs / "escalate-ledger.jsonl").write_text(json.dumps({
                "task_name": "task-beta", "mode": 1, "result": "already-passing", "tiers_used": 0,
            }) + "\n", encoding="utf-8")

            _c, steps_doc = get_json(base + "/api/gui/steps", token)
            _cd, disp_doc = get_json(base + "/api/gui/dispatches", token)
            falhas = next(s for s in steps_doc["steps"] if s["id"] == "falhas")
            run = next((r for r in disp_doc.get("runs", []) if r.get("task") == "task-beta"), None)

            if run is not None and run.get("ok") is True and falhas.get("item") is None \
                    and falhas.get("state") == "feito":
                return 0

            why = (falhas.get("item") or {}).get("why_failed")
            print(
                "BUG SHOWN: expected already-passing escalate run (exit 0, oracle passes) to have "
                f"ok=True and no falhas item, got run ok={run.get('ok') if run else None} and falhas "
                f"state={falhas.get('state')} for task={(falhas.get('item') or {}).get('task')} "
                f"(why_failed={why!r})"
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
