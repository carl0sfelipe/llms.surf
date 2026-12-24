#!/usr/bin/env python3
"""Proof for finding local-timeout-leaves-runner.

What goes wrong for the user (bin/arena_orchestrator.py, run_local_track): when
the command of a `local` track exceeds its `timeout`, only the `bash -c` wrapper
is killed. The runner it started (a llama.cpp process holding the GPU, a server
on a fixed port) stays alive after `run-track` has exited and reported
local_command_timeout, and a second run of the track meets the leftover process.

The proof runs the real `run-track` command offline in a temporary folder with a
local command that starts a long-lived child and waits for it.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "bin" / "arena_orchestrator.py"
TRACK_TIMEOUT_S = 2


def alive(pid: int) -> bool:
    """Running, not a zombie waiting to be reaped."""
    try:
        with open(f"/proc/{pid}/stat") as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def children(note: Path) -> list[int]:
    if not note.exists():
        return []
    return [int(line) for line in note.read_text().split() if line.isdigit()]


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-local-orphan-"))
    note = tmp / "children.txt"
    try:
        (tmp / "repo" / "src").mkdir(parents=True)
        (tmp / "repo" / "src/example.ts").write_text("export const oldName = 1;\n")
        (tmp / "tf").mkdir()
        (tmp / "tf/spec.json").write_text(json.dumps({
            "id": "rename", "task_class": "MECANICO_TRANSFORM",
            "backend_contract": {"files": ["src/example.ts"]},
            "oracle": {"command": "grep -q newName src/example.ts"}}))
        runner = f"sleep 600 & echo $! >> '{note}'; wait"
        future = "2099-01-01T00:00:00Z"
        (tmp / "tf/t1.json").write_text(json.dumps({"id": "t1", "spec": "spec.json", "workdir": "../repo", "tracks": [
            {"name": "local", "kind": "local", "command": runner, "timeout": TRACK_TIMEOUT_S, "deadline": future},
            {"name": "human", "kind": "human", "deadline": future}]}))
        cli = [sys.executable, "-B", str(CLI), "--arena-dir", str(tmp / "arena"),
               "--telemetry-dir", str(tmp / "telemetry")]
        opened = subprocess.run(cli + ["open", str(tmp / "tf/t1.json")], capture_output=True, text=True, timeout=60)
        if opened.returncode:
            print(f"open failed: {opened.stdout[-300:]}")
            return 2
        before = time.time()
        proc = subprocess.run(cli + ["run-track", "t1", "local"], capture_output=True, text=True, timeout=60)
        took = time.time() - before
        try:
            note_text = next(tr["note"] for tr in json.loads(proc.stdout.strip().splitlines()[-1])["tracks"]
                             if tr["name"] == "local")
        except (ValueError, KeyError, StopIteration, IndexError):
            note_text = proc.stdout[-200:] + proc.stderr[-200:]
        pids = children(note)
        left = [pid for pid in pids if alive(pid)]
        print(f"run-track exited with {proc.returncode} after {took:.1f} s (track timeout {TRACK_TIMEOUT_S} s), "
              f"note {note_text!r}; runner children started: {len(pids)}, still running after the command "
              f"exited: {len(left)}")

        if not pids:
            print("INCONCLUSIVE: the local command never started its child")
            return 2
        if left:
            print(f"BUG SHOWN: expected no runner process left behind after run-track reported the track timeout, "
                  f"got {len(left)} child started by the local command (pid {', '.join(map(str, left))}) still "
                  f"running after the command exited")
            return 1
        print("OK: the local track timeout leaves no process behind")
        return 0
    finally:
        for pid in children(note):
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
