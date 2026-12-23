#!/usr/bin/env python3
# english-ok-begin: data files of the panel keep Portuguese keys
"""Proof: POST /api/gui/votes returns HTTP 500 'could not record the vote' after the vote was already
appended to votos.jsonl (lib_votes.record_vote appends first, then export_votes can fail).

The user is told the vote was not saved, yet GET /api/gui/votes shows voted=true, pending=0 and reveals
origem; retrying once (the screen's own 'Tentar salvar de novo' button) appends a second duplicate vote.

Runs bin/oracfit-panel-server.py on a free local port with every data folder in a temp dir.
Exits 1 printing one 'BUG SHOWN: expected ..., got ...' line when the bug reproduces, 0 when fixed.
"""
import http.client as http_client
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
# The server calls lib_votes.record_vote from bin/lib_votes.py; both run from the real files.
VOTES_LIB = ROOT / "bin" / "lib_votes.py"


def http_json(url: str, method: str = "GET", token: str = "", csrf: str = "", body=None):
    headers = {}
    if token:
        headers["Authorization"] = "Bearer " + token
    if csrf:
        headers["X-CSRF-Token"] = csrf
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = {"raw": raw[:200]}
        return exc.code, parsed


def main() -> int:
    assert VOTES_LIB.is_file() and SERVER.is_file()
    with tempfile.TemporaryDirectory(prefix="vote-500-") as tmp_s:
        tmp = Path(tmp_s)
        vdir = tmp / "votes"
        mdir = vdir / "media"
        mdir.mkdir(parents=True)
        for name in ("a.mp3", "b.mp3"):
            (mdir / name).write_bytes(b"ID3\x03\x00" + b"\x00" * 256)
        rounds = [{
            "id": "r1", "pergunta": "Qual voz?",
            "opcoes": [
                {"id": "A", "label": "Voz A", "arquivo": str(mdir / "a.mp3"), "origem": {"modelo": "mA"}},
                {"id": "B", "label": "Voz B", "arquivo": str(mdir / "b.mp3"), "origem": {"modelo": "mB"}},
            ],
        }]
        (vdir / "rodadas.json").write_text(json.dumps(rounds), encoding="utf-8")
        # Force export regeneration to fail AFTER the append (cannot replace a directory with a file).
        (vdir / "votos-export.jsonl").mkdir()

        logs = tmp / "work" / ".dispatch" / "logs"
        logs.mkdir(parents=True)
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
            "ORACFIT_VOTES_DIR": str(vdir),
            "ORACFIT_MEDIA_DIRS": "",
            "ORACFIT_SOUNDS_DIR": str(tmp / "sounds"),
        })
        env.pop("ORACFIT_AGY_QUEUE", None)
        env.pop("ORACFIT_VOTES_HOOK", None)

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
            csrf = ""
            for _ in range(100):
                try:
                    c, d = http_json(base + "/api/gui/csrf", token=token)
                    if c == 200 and d.get("token"):
                        csrf = d["token"]
                        break
                except (urllib.error.URLError, OSError, http_client.HTTPException):
                    pass
                time.sleep(0.05)
            if not csrf:
                print("server did not come up", file=sys.stderr)
                return 2

            vote = {"round": "r1", "choice": "A", "scores": {"A": 8, "B": 5}, "comment": "boa"}
            c1, b1 = http_json(base + "/api/gui/votes", method="POST", token=token, csrf=csrf, body=vote)
            if c1 == 200 and b1.get("ok"):
                # Fixed behavior variant: server reports success and vote is stored once.
                lines = (vdir / "votos.jsonl").read_text(encoding="utf-8").splitlines()
                return 0 if len(lines) == 1 else 1

            # Server reported failure: one retry, as the vote screen offers on save failure.
            c2, b2 = http_json(base + "/api/gui/votes", method="POST", token=token, csrf=csrf, body=vote)
            vfile = vdir / "votos.jsonl"
            lines = vfile.read_text(encoding="utf-8").splitlines() if vfile.exists() else []
            _cg, payload = http_json(base + "/api/gui/votes", token=token)
            rnd = payload["rounds"][0] if payload.get("rounds") else {}
            voted = rnd.get("voted")

            if len(lines) == 0 and not voted and c2 != 200:
                return 0  # refused cleanly: nothing stored, round still pending

            print(
                f"BUG SHOWN: expected votes refused with HTTP {c1} (ok={b1.get('ok')}) not to be stored, "
                f"got {len(lines)} line(s) in votos.jsonl after one retry and round voted={voted} "
                f"(pending={payload.get('pending')})"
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
