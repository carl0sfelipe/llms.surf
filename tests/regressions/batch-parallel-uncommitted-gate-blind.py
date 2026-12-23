#!/usr/bin/env python3
"""Proof: bin/parallel-dispatch.sh — the "uncommitted changes" gate between forks only runs
`git diff --quiet`, which compares the working tree with the INDEX. It says nothing about a new
untracked file (the most common thing an agent fork produces) nor about a change the fork staged
with `git add`. Both pass as "Fork N OK", the next fork starts on top of the uncommitted work,
and the script exits 0.

Scenario: two inline tasks, a fake runner in place of DISPATCH_RUNNER. Run A: fork 1 creates a
new untracked file. Run B: fork 1 edits a tracked file and stages it. In both runs the script
own message says a fork that left uncommitted work requires a commit or stash before the next
fork, so both runs must stop with exit 1 before fork 2 starts.

Runs the real parallel-dispatch.sh offline; everything stays in a temp folder.
Exit 1 with one BUG SHOWN line when a run lets fork 2 start over uncommitted work.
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
printf 'RUN %s\n' "$2" >> "$FAKE_CALLS"
case "$FAKE_ACTION" in
  untracked) echo "new module" > module_new.py ;;
  staged)    echo "changed by fork 1" >> README.md && git add README.md ;;
esac
exit 0
"""


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
                    *args], check=True, capture_output=True)


def one_run(root: Path, action: str) -> dict:
    run = root / action
    for d in ("bin", "logs"):
        (run / d).mkdir(parents=True)
    runner = run / "bin" / "runner.sh"
    runner.write_text(FAKE_RUNNER)
    runner.chmod(0o755)
    work = run / "work"
    work.mkdir()
    git(work, "init", "-q", str(work))
    (work / "README.md").write_text("one line\n")
    git(work, "add", ".")
    git(work, "commit", "-qm", "init")
    tasks = run / "tasks.txt"
    tasks.write_text("task one\ntask two\n")
    calls = run / "calls.log"
    calls.write_text("")

    env = {k: v for k, v in os.environ.items() if k not in ("DISPATCH_RUNNER", "LOG_DIR")}
    env.update({
        "DISPATCH_RUNNER": str(runner),
        "LOG_DIR": str(run / "logs"),
        "FAKE_CALLS": str(calls),
        "FAKE_ACTION": action,
        "HOME": str(run),
        "TMPDIR": str(run),  # the inline-task spec files the script creates stay inside the temp folder
    })
    proc = subprocess.run(["bash", str(SCRIPT), "ses_base", str(tasks), "fake/model"],
                          cwd=work, env=env, capture_output=True, text=True,
                          timeout=25, errors="replace")
    return {
        "rc": proc.returncode,
        "forks": len([l for l in calls.read_text().splitlines() if l.startswith("RUN ")]),
        "status": subprocess.run(["git", "-C", str(work), "status", "--porcelain"],
                                 capture_output=True, text=True).stdout.strip(),
        "out": proc.stdout,
    }


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="parallel-diff-blind-"))
    try:
        results = {a: one_run(tmp, a) for a in ("untracked", "staged")}
        blind = [a for a, r in results.items() if not (r["rc"] == 1 and r["forks"] == 1)]
        if not blind:
            return 0
        parts = []
        for a in blind:
            r = results[a]
            parts.append(f"{a}: fork 1 left [{r['status'] or 'clean'}] yet exit={r['rc']} "
                         f"with {r['forks']} forks started")
        print("BUG SHOWN: expected exit 1 and fork 2 never started in both runs, got " + "; ".join(parts))
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
