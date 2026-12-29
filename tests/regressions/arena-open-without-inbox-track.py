#!/usr/bin/env python3
"""Proof for finding open-without-inbox-track.

What goes wrong for the user (bin/arena_orchestrator.py, open_tournament): a
tournament whose tracks are all `gateway` and/or `local` (no external, no human)
cannot be opened. open writes <arena>/<id>/prompt.txt into the tournament folder,
but that folder is only created for inbox tracks, so the command answers
FileNotFoundError and exit 1. docs/arena.md: `open` "writes prompt.txt" for every
tournament and the validator accepts 1-8 tracks of any kind.

Everything runs offline through the real CLI in a temporary folder.
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "bin" / "arena_orchestrator.py"


def run_cli(tmp: Path, *args: str) -> tuple[int, dict]:
    proc = subprocess.run([sys.executable, "-B", str(CLI), "--arena-dir", str(tmp / "arena"),
                           "--telemetry-dir", str(tmp / "telemetry"), *args],
                          capture_output=True, text=True, timeout=60)
    try:
        return proc.returncode, json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return proc.returncode, {"raw": (proc.stdout + proc.stderr)[-400:]}


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-open-no-inbox-"))
    try:
        (tmp / "repo" / "src").mkdir(parents=True)
        (tmp / "repo" / "src/example.ts").write_text("export const oldName = 1;\n")
        (tmp / "tf").mkdir()
        (tmp / "tf/spec.json").write_text(json.dumps({
            "id": "rename", "task_class": "MECANICO_TRANSFORM",
            "backend_contract": {"files": ["src/example.ts"]},
            "oracle": {"command": "grep -q newName src/example.ts"}}))
        future = "2099-01-01T00:00:00Z"
        cases = {
            "gateway": [{"name": "gateway", "kind": "gateway", "models": ["good-a", "bad-c"], "deadline": future}],
            "local": [{"name": "local", "kind": "local", "command": "cp answer.txt {answer}", "deadline": future}],
        }
        for kind, tracks in cases.items():
            (tmp / "tf" / f"{kind}.json").write_text(json.dumps(
                {"id": kind, "spec": "spec.json", "workdir": "../repo", "tracks": tracks}))
            code, out = run_cli(tmp, "open", str(tmp / "tf" / f"{kind}.json"))
            prompt = tmp / "arena" / kind / "prompt.txt"
            print(f"open {kind}-only tournament: exit {code}, event {out.get('event')}, "
                  f"{out.get('error', out.get('raw'))!r}, prompt.txt written: {prompt.is_file()}")
            if code or out.get("event") != "arena_tournament_opened" or not prompt.is_file():
                print(f"BUG SHOWN: expected open on a {kind}-only tournament to exit 0 with event "
                      f"arena_tournament_opened and prompt.txt written, got exit {code} with "
                      f"{out.get('kind', '')}: {out.get('error', out.get('raw'))!r}: the tournament folder is only "
                      f"created for inbox tracks")
                return 1
        print("OK: a tournament with no inbox track opens")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
