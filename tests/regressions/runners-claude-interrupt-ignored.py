#!/usr/bin/env python3
"""A request to interrupt a claude-code run, sent by the human from the panel, is ignored: the model keeps
working until it finishes on its own.

The panel answers an interrupt request by touching the file in ORACFIT_INTERRUPT_FILE, and
bin/dispatch-mode.sh exports that file for every attempt, expecting the runner to end the call with exit
5 ("interrupted by the human", not a model failure) and to resume the run with the human's message on the
next attempt. adapters/opencode/runner.sh and adapters/stub/runner.sh watch that file;
adapters/claude-code/runner.sh never looks at it: the CLI runs in the foreground and the request waits
for it. The panel says the interrupt was accepted, nothing stops, and the paid plan keeps being spent
on work the human just asked to abandon.

Runs the real adapters/claude-code/runner.sh with a fake claude that works for a while, and touches the
interrupt file while it works. Exits 1 with BUG SHOWN while the defect exists, 0 when the runner ends
at once with exit 5 and the CLI is not left running.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
RUNNER = ROOT / "adapters" / "claude-code" / "runner.sh"
CLI_SECONDS = 20  # how long the fake claude works when nobody stops it


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-claude-interrupt-"))
    cli_pid, pid_file = None, tmp / "cli.pid"
    try:
        bin_dir, home, work = tmp / "bin", tmp / "home", tmp / "work"
        for path in (bin_dir, home, work):
            path.mkdir(parents=True, exist_ok=True)
        fake = bin_dir / "claude"
        fake.write_text(f"""#!/bin/bash
echo $$ > "$CLI_PID_FILE"
echo "working on the task"
sleep {CLI_SECONDS}
echo "done"
""")
        fake.chmod(0o755)
        (tmp / "spec.md").write_text("# Task\n")
        (tmp / "registry.json").write_text(json.dumps({"models": [{"id": "claude-sonnet-5", "cli_hints": {"claude": "sonnet"}}]}))
        env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "LANG": "C.UTF-8",
            "TMPDIR": str(tmp / "tmp"), "CLAUDE_BIN": str(fake), "MODEL_REGISTRY": str(tmp / "registry.json"),
            "CLI_PID_FILE": str(tmp / "cli.pid"), "ORACFIT_INTERRUPT_FILE": str(tmp / "inbox" / "run-1.interrupt"),
        }
        (tmp / "inbox").mkdir()
        (tmp / "tmp").mkdir()
        started = time.time()
        runner = subprocess.Popen(["bash", str(RUNNER), "claude-sonnet-5", str(tmp / "spec.md")],
                                  cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.time() + 15
            while time.time() < deadline and not pid_file.exists():
                time.sleep(0.1)
            if pid_file.exists():
                cli_pid = int(pid_file.read_text())
            time.sleep(2)
            pathlib.Path(env["ORACFIT_INTERRUPT_FILE"]).touch()  # what the panel does for an interrupt request
            try:
                stdout, stderr = runner.communicate(timeout=CLI_SECONDS + 5)  # the fake ends by itself at CLI_SECONDS
            except subprocess.TimeoutExpired:
                runner.kill()
                stdout, stderr = runner.communicate()
        finally:
            if cli_pid and alive(cli_pid):
                os.kill(cli_pid, 9)  # started by this proof
        took = time.time() - started
        if runner.returncode == 5 and not alive(cli_pid):
            print("OK: an interrupt request ends the run at once with exit 5 and stops the CLI")
            return 0
        left = "alive" if alive(cli_pid) else "stopped"
        print(f"BUG SHOWN: expected exit 5 soon after the request and the CLI stopped, got exit {runner.returncode} "
              f"after {took:.0f} s with the CLI {left}: {stderr.strip()[-200:]}")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
