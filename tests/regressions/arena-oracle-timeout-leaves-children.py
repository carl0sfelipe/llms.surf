#!/usr/bin/env python3
"""Proof for finding oracle-timeout-leaves-children.

What goes wrong for the user (bin/arena_battle.py, run_oracle): when the spec
oracle exceeds its timeout, only the `bash -c` wrapper is killed. Everything the
oracle started (a test runner, a dev server, a build) stays alive after the
battle or the judge command has exited, holding the port, the build folder or
the temporary copy it was run in. Every contestant and every oracle-strength
probe can leave one more such process behind.

The proof runs the real `judge` command offline in a temporary folder with a
script as oracle: it fails fast while the work is not done (so the strength
probes pass) and, once an answer is applied, starts a long-lived child and waits.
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
CLI = ROOT / "bin" / "arena_battle.py"
GOOD = "=== FILE: src/example.ts ===\nexport const newName = 1;\n=== END ==="
BAD = "=== FILE: src/example.ts ===\nexport const oldName = 2;\n=== END ==="
ORACLE_TIMEOUT_S = 2

ORACLE = """#!/bin/bash
grep -q newName src/example.ts || { echo "oracle: src/example.ts was not renamed"; exit 1; }
sleep 600 &
echo $! >> "$ORACLE_CHILDREN"
wait
"""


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
    tmp = Path(tempfile.mkdtemp(prefix="proof-oracle-orphan-"))
    note = tmp / "children.txt"
    try:
        (tmp / "repo" / "src").mkdir(parents=True)
        (tmp / "repo" / "src/example.ts").write_text("export const oldName = 1;\n")
        oracle = tmp / "oracle.sh"
        oracle.write_text(ORACLE)
        (tmp / "spec.json").write_text(json.dumps({
            "id": "rename", "task_class": "MECANICO_TRANSFORM",
            "backend_contract": {"files": ["src/example.ts"]},
            "oracle": {"command": f"bash {oracle}"}}))
        (tmp / "good.txt").write_text(GOOD)
        (tmp / "bad.txt").write_text(BAD)
        env = {**os.environ, "ORACLE_CHILDREN": str(note)}
        before = time.time()
        proc = subprocess.run([sys.executable, "-B", str(CLI), "--arena-dir", str(tmp / "arena"),
                               "--telemetry-dir", str(tmp / "telemetry"), "judge", "--spec", str(tmp / "spec.json"),
                               "--workdir", str(tmp / "repo"), "--answer", f"m1={tmp / 'good.txt'}",
                               "--answer", f"m2={tmp / 'bad.txt'}", "--oracle-timeout", str(ORACLE_TIMEOUT_S),
                               "--battle-id", "x1"], capture_output=True, text=True, timeout=60, env=env)
        took = time.time() - before
        pids = children(note)
        left = [pid for pid in pids if alive(pid)]
        print(f"judge exited with {proc.returncode} after {took:.1f} s (oracle timeout {ORACLE_TIMEOUT_S} s); "
              f"oracle children started: {len(pids)}, still running after the command exited: {len(left)}")

        if not pids:
            print(f"INCONCLUSIVE: the oracle never reached its hanging part: {proc.stdout[-300:]} {proc.stderr[-300:]}")
            return 2
        if left:
            print(f"BUG SHOWN: expected no oracle process left behind after the judge command exited, got "
                  f"{len(left)} child started by the oracle (pid {', '.join(map(str, left))}) still running after "
                  f"its {ORACLE_TIMEOUT_S} s timeout")
            return 1
        print("OK: the oracle timeout leaves no process behind")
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
