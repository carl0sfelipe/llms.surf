#!/usr/bin/env python3
# english-ok-begin: data files of the panel keep Portuguese keys
"""Proof: one odd (valid JSON, wrong type) field in the queue's _silence.json crashes delegations.

lib_delegations.read_agy_queue does `silence = ...get("tasks") or {}` and later `silence.get(name)`
without checking isinstance(silence, dict). When _silence.json has {"tasks": ["x"]} (or any truthy
non-dict), AttributeError escapes build():
- GET /api/gui/delegations has no try/except -> handler thread dies, connection closed with no reply
- GET /api/gui/fronts catches -> HTTP 500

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
# The server calls lib_delegations.build from bin/lib_delegations.py.
DELEGATIONS_LIB = ROOT / "bin" / "lib_delegations.py"


def get_json(url: str, token: str):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = {"raw": raw[:160]}
        return exc.code, parsed
    except (http.client.HTTPException, OSError) as exc:
        return 0, {"transport_error": f"{type(exc).__name__}: {exc}"}


def main() -> int:
    assert DELEGATIONS_LIB.is_file() and SERVER.is_file()
    with tempfile.TemporaryDirectory(prefix="silence-crash-") as tmp_s:
        tmp = Path(tmp_s)
        logs = tmp / "work" / ".dispatch" / "logs"
        logs.mkdir(parents=True)
        q = tmp / "queue"
        (q / "tarefas").mkdir(parents=True)
        (q / "respostas").mkdir(parents=True)
        (q / "tarefas" / "001-test.md").write_text("# Task one\ndo stuff\n", encoding="utf-8")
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
            "ORACFIT_VOTES_DIR": str(tmp / "votes"),
            "ORACFIT_SOUNDS_DIR": str(tmp / "sounds"),
        })
        env.pop("ORACFIT_AGY_QUEUE", None)

        proc = subprocess.Popen([
            sys.executable, "-B", str(SERVER),
            "--panel-dir", str(ROOT / "panel"), "--logs-dir", str(logs),
            "--oracfit-root", str(tmp / "root"),
            "--owner-actions", str(tmp / "owner.jsonl"),
            "--agy-queue", str(q), "--port", str(port), "--bind", "127.0.0.1",
            "--auth-token", token,
        ], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        base = f"http://127.0.0.1:{port}"
        try:
            ready = False
            for _ in range(100):
                c, _ = get_json(base + "/api/gui/delegations", token)
                if c == 200:
                    ready = True
                    break
                time.sleep(0.05)
            if not ready:
                print("server did not come up", file=sys.stderr)
                return 2

            c0, b0 = get_json(base + "/api/gui/delegations", token)
            before_tasks = [i.get("task") for i in b0.get("items", [])]
            if c0 != 200 or "001-test" not in before_tasks:
                print(f"baseline failed: {c0} {before_tasks}", file=sys.stderr)
                return 2

            # Odd but valid JSON from an external queue-side file: 'tasks' is a non-empty list.
            (q / "respostas" / "_silence.json").write_text(
                json.dumps({"tasks": ["unexpected-shape"]}), encoding="utf-8")

            cd, bd = get_json(base + "/api/gui/delegations", token)
            cf, bf = get_json(base + "/api/gui/fronts", token)

            del_tasks = [i.get("task") for i in bd.get("items", [])] if cd == 200 else []
            front_total = sum(f.get("tasks_total", 0) for f in bf.get("fronts", [])) if cf == 200 else -1

            if cd == 200 and "001-test" in del_tasks and cf == 200 and front_total == 1:
                return 0

            got_del = f"HTTP {cd}" if cd else bd.get("transport_error", "connection error")
            print(
                "BUG SHOWN: expected both /api/gui/delegations and /api/gui/fronts to keep returning "
                f"HTTP 200 with task 001-test listed despite odd _silence.json, got delegations={got_del} "
                f"(task missing={('001-test' not in del_tasks)}) and fronts=HTTP {cf} ({bf.get('error', '')})"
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
