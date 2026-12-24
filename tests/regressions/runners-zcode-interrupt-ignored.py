#!/usr/bin/env python3
"""A request to interrupt a zcode run, sent by the human from the panel, is ignored: the model keeps working
until it finishes on its own, and the owner's zcode config stays rewritten until then.

The panel answers an interrupt request by touching the file in ORACFIT_INTERRUPT_FILE, and
bin/dispatch-mode.sh exports that file for every attempt, expecting the runner to end the call with exit 5
("interrupted by the human", not a model failure) and to resume the run with the human's message on the
next attempt. adapters/opencode/runner.sh and adapters/stub/runner.sh watch that file;
adapters/zcode/runner.sh never looks at it: the CLI runs in the foreground and the request waits for it.
While it runs, the runner holds the owner's ~/.zcode/cli/config.json rewritten to the dispatch model
(strategy restore), so the owner's own zcode also runs on that model until the CLI ends.

Runs the real adapters/zcode/runner.sh with a fake zcode that works for a while, and touches the interrupt
file while it works. Exits 1 with BUG SHOWN while the defect exists, 0 when the runner ends at once with
exit 5, the CLI is not left running and the owner's config is back.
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
RUNNER = ROOT / "adapters" / "zcode" / "runner.sh"
HINT = "builtin:zai/glm-fixture"
OWNER_CONFIG = {"model": {"main": HINT},
                "provider": {"builtin:zai": {"kind": "anthropic", "options": {"apiKey": "fixture-key"}}}}
CLI_SECONDS = 20  # how long the fake zcode works when nobody stops it


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-zcode-interrupt-"))
    cli_pid, pid_file = None, tmp / "cli.pid"
    try:
        bin_dir, home, work, inbox, tmpdir = tmp / "bin", tmp / "home", tmp / "work", tmp / "inbox", tmp / "tmp"
        for path in (bin_dir, home / ".zcode" / "cli", work, inbox, tmpdir):
            path.mkdir(parents=True, exist_ok=True)
        config = home / ".zcode" / "cli" / "config.json"
        config.write_text(json.dumps(OWNER_CONFIG))
        fake = bin_dir / "zcode"
        fake.write_text(f"""#!/bin/bash
echo $$ > "$CLI_PID_FILE"
echo "working on the task"
sleep {CLI_SECONDS}
echo "done"
exit 0
""")
        fake.chmod(0o755)
        (tmp / "spec.md").write_text("# Task\n")
        (tmp / "registry.json").write_text(json.dumps({"models": [{"id": "glm-fixture", "cli_hints": {"zcode": HINT}}]}))
        env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "LANG": "C.UTF-8",
            "TMPDIR": str(tmpdir), "ZCODE_BIN": str(fake), "ZCODE_CLI_CONFIG": str(config),
            "MODEL_REGISTRY": str(tmp / "registry.json"), "DISPATCH_RUNNER_FORMAT_JSON": "1",
            "CLI_PID_FILE": str(tmp / "cli.pid"), "ORACFIT_INTERRUPT_FILE": str(inbox / "run-1.interrupt"),
        }
        started = time.time()
        runner = subprocess.Popen(["bash", str(RUNNER), "glm-fixture", str(tmp / "spec.md")],
                                  cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.time() + 15
            while time.time() < deadline and not pid_file.exists():
                time.sleep(0.1)
            if pid_file.exists():
                cli_pid = int(pid_file.read_text())
            time.sleep(2)
            (inbox / "run-1.interrupt").touch()  # what the panel does for an interrupt request
            try:
                stdout, stderr = runner.communicate(timeout=CLI_SECONDS + 5)  # the fake ends by itself at CLI_SECONDS
            except subprocess.TimeoutExpired:
                runner.kill()
                stdout, stderr = runner.communicate()
        finally:
            if cli_pid and alive(cli_pid):
                os.kill(cli_pid, 9)  # started by this proof
        took = time.time() - started
        restored = config.read_text() == json.dumps(OWNER_CONFIG)
        if runner.returncode == 5 and not alive(cli_pid) and restored:
            print("OK: an interrupt request ends the run at once with exit 5, stops the CLI and gives the owner the config back")
            return 0
        print(f"BUG SHOWN: expected exit 5 soon after the request with the CLI stopped and the owner's config back, "
              f"got exit {runner.returncode} after {took:.0f} s with the CLI "
              f"{'alive' if alive(cli_pid) else 'stopped'} and the config "
              f"{'restored' if restored else 'changed'}: {stderr.strip()[-200:]}")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
