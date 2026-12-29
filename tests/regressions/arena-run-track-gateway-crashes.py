#!/usr/bin/env python3
"""Proof for finding run-track-gateway-crashes.

What goes wrong for the user (bin/arena_orchestrator.py, cmd_run_track): the CLI
command `run-track ID <gateway track>` always dies with a TypeError traceback.
It calls provider_allowed(args.base_url, args.allowlist) with two arguments where
the function takes one, and TypeError is not an error the CLI reports as JSON.
No gateway track can ever be run from the command line, so its models are never
asked and never judged. The same line ignores the allowlist answer, so the
law-L5 gate (freellmapi must be allowed by a human) is not enforced either.

Everything runs offline in a temporary folder: a tiny fake FreeLLMAPI gateway on
127.0.0.1 answers the real CLI (same idea as tests/test_arena.py).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "bin" / "arena_orchestrator.py"
GOOD = "=== FILE: src/example.ts ===\nexport const newName = 1;\n=== END ==="
BAD = "=== FILE: src/example.ts ===\nexport const oldName = 2;\n=== END ==="


class FakeGateway(BaseHTTPRequestHandler):
    def log_message(self, *_args: object) -> None:
        return

    def _send(self, payload: dict, routed: str = "") -> None:
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        if routed:
            self.send_header("X-Routed-Via", routed)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self._send({"data": [{"id": m, "name": m, "execution_status": "ready"} for m in ("good-a", "bad-c")]})

    def do_POST(self) -> None:
        model = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["model"]
        self._send({"choices": [{"message": {"content": GOOD if model == "good-a" else BAD}}]}, model)


def run_cli(tmp: Path, env: dict, *args: str) -> tuple[int, dict]:
    proc = subprocess.run([sys.executable, "-B", str(CLI), "--arena-dir", str(tmp / "arena"),
                           "--telemetry-dir", str(tmp / "telemetry"), *args],
                          capture_output=True, text=True, timeout=60, env=env)
    try:
        return proc.returncode, json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return proc.returncode, {"raw": " | ".join((proc.stdout + proc.stderr).strip().splitlines()[-3:])[-600:]}


def run_track(tmp: Path, env: dict, allowlist: Path) -> tuple[int, dict]:
    return run_cli(tmp, env, "run-track", "t1", "gateway", "--base-url", env["ARENA_BASE_URL"],
                   "--allowlist", str(allowlist))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-run-track-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGateway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        (tmp / "repo" / "src").mkdir(parents=True)
        (tmp / "repo" / "src/example.ts").write_text("export const oldName = 1;\n")
        (tmp / "tf").mkdir()
        (tmp / "tf/spec.json").write_text(json.dumps({
            "id": "rename", "task_class": "MECANICO_TRANSFORM",
            "backend_contract": {"files": ["src/example.ts"]},
            "oracle": {"command": "grep -q newName src/example.ts"}}))
        future = "2099-01-01T00:00:00Z"
        (tmp / "tf/t1.json").write_text(json.dumps({"id": "t1", "spec": "spec.json", "workdir": "../repo", "tracks": [
            {"name": "gateway", "kind": "gateway", "models": ["good-a", "bad-c"], "deadline": future},
            {"name": "human", "kind": "human", "deadline": future}]}))
        (tmp / "key").write_text("test-key\n")
        env = {**os.environ, "FREELLMAPI_KEY_FILE": str(tmp / "key"),
               "ARENA_BASE_URL": f"http://127.0.0.1:{server.server_address[1]}"}
        denying, allowing = tmp / "deny.json", tmp / "allow.json"
        denying.write_text(json.dumps({"providers": ["opencode"]}))
        allowing.write_text(json.dumps({"providers": ["opencode", "freellmapi"]}))

        code, out = run_cli(tmp, env, "open", str(tmp / "tf/t1.json"))
        if code or out.get("event") != "arena_tournament_opened":
            print(f"open failed: exit {code}: {out}")
            return 2

        code, refused = run_track(tmp, env, denying)
        print(f"run-track, freellmapi not in the allowlist: exit {code}, event {refused.get('event')}, "
              f"answer {refused.get('error', refused.get('raw'))!r}")
        if refused.get("event") != "arena_orchestrator_error" or "allowlist" not in refused.get("error", ""):
            print(f"BUG SHOWN: expected run-track on a gateway track to answer one JSON object (a refusal naming the "
                  f"allowlist when freellmapi is not allowed, a judged track otherwise), got exit {code} with "
                  f"{refused.get('raw', refused)!r}: no gateway track can be run from the CLI")
            return 1

        code, ran = run_track(tmp, env, allowing)
        labels = [(e.get("label"), e.get("oracle_pass")) for e in ran.get("entrants") or []]
        print(f"run-track, freellmapi in the allowlist: exit {code}, event {ran.get('event')}, entrants {labels}")
        closed: dict = {}
        if code == 0:
            code, closed = run_cli(tmp, env, "close", "t1")
            print(f"close: exit {code}, status {closed.get('status')}, winner {closed.get('winner_label')!r}")
        if code or closed.get("status") != "decided" or sorted(labels) != [("A", False), ("B", True)]:
            print(f"BUG SHOWN: expected run-track to judge both gateway models and close to decide a winner, got "
                  f"exit {code}, event {ran.get('event')}, entrants {labels}, close -> {closed.get('status')}")
            return 1
        print("OK: run-track runs a gateway track and enforces the allowlist")
        return 0
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
