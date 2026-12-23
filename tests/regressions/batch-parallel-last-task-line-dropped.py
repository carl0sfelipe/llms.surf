#!/usr/bin/env python3
"""Proof: bin/parallel-dispatch.sh — the task loop is `while IFS= read -r task` without the
`|| [ -n "$task" ]` guard, so a tasks file whose last line has no trailing newline loses that
task: read returns non-zero on the final line and the loop ends before dispatching it. Nothing
says so — the header counts newline characters ("Tasks: 1"), the counter says [1/1] and the
script exits 0 announcing that all its 1 forks completed.

Scenario: a tasks file with two tasks where the second line has no final newline; a fake
runner counts the dispatches. Expected: two forks. Runs the real parallel-dispatch.sh offline;
everything stays in a temp folder. Exit 1 with one BUG SHOWN line when a task is dropped.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "bin" / "parallel-dispatch.sh"

FAKE_RUNNER = r"""#!/bin/bash
# fake runner: $DISPATCH_RUNNER <model_id> <spec_file> --session ID --fork
printf 'RUN %s\n' "$(cat "$2")" >> "$FAKE_CALLS"
exit 0
"""


def one_run(root: Path, name: str, text: str) -> dict:
    run = root / name
    for d in ("bin", "logs"):
        (run / d).mkdir(parents=True)
    runner = run / "bin" / "runner.sh"
    runner.write_text(FAKE_RUNNER)
    runner.chmod(0o755)
    work = run / "work"
    work.mkdir()
    subprocess.run(["git", "init", "-q", str(work)], check=True, capture_output=True)
    tasks = run / "tasks.txt"
    tasks.write_text(text)
    calls = run / "calls.log"
    calls.write_text("")
    env = {k: v for k, v in os.environ.items() if k not in ("DISPATCH_RUNNER", "LOG_DIR")}
    env.update({
        "DISPATCH_RUNNER": str(runner),
        "LOG_DIR": str(run / "logs"),
        "FAKE_CALLS": str(calls),
        "HOME": str(run),
        "TMPDIR": str(run),
    })
    proc = subprocess.run(["bash", str(SCRIPT), "ses_base", str(tasks), "fake/model"],
                          cwd=work, env=env, capture_output=True, text=True,
                          timeout=25, errors="replace")
    return {
        "rc": proc.returncode,
        "dispatched": [l[4:] for l in calls.read_text().splitlines() if l.startswith("RUN ")],
        "out": proc.stdout,
    }


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="parallel-last-line-"))
    try:
        wanted = ["task one", "task two"]
        control = one_run(tmp, "with-newline", "\n".join(wanted) + "\n")
        dropped = one_run(tmp, "no-newline", "\n".join(wanted))
        if control["dispatched"] == wanted and dropped["dispatched"] == wanted:
            return 0
        done = [l.strip() for l in dropped["out"].splitlines() if "completaram" in l]
        print(f"BUG SHOWN: expected the same {len(wanted)} forks as with a final newline "
              f"({control['dispatched']}), got {dropped['dispatched']} with exit {dropped['rc']} "
              f"and the line '{done[-1].strip('═') if done else ''}'")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
