#!/usr/bin/env python3
"""Finding: the watchdog of bin/dispatch.sh leaves behind processes the model started in the
background (a dev server, a watcher, a build) when it stops a run.

kill_run_tree() takes one `ps` snapshot of the descendants of the wrapper PID, then kills the
wrapper's process group and the PIDs in that snapshot. The model runs in a process group of its
own (adapters/opencode/runner.sh does `set -m` before launching it) and that group is never
killed. A process the model started with `&` is re-parented to init as soon as the tool call
returns, so it is in neither the tree nor the wrapper's group — and it survives the watchdog.

Real chain, offline: bin/dispatch.sh -> bin/run-with-fallback.sh -> adapters/opencode/runner.sh
-> a fake opencode whose "tool call" starts a background process and returns. Exits 1 with BUG
SHOWN while the defect exists, 0 when the watchdog also kills the process group of every process
it collected (the model's group included).
"""
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
DISPATCH = ROOT / "bin" / "dispatch.sh"
TASK = "tree"


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-tree-"))
    server_pid = None
    try:
        bin_dir, work, home = tmp / "bin", tmp / "work", tmp / "home"
        for path in (bin_dir, work, home, tmp / "tmp"):
            path.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=work, check=True)
        (tmp / "spec.md").write_text("# Task\n")
        server_file = tmp / "server.pid"
        fake = bin_dir / "opencode"
        # The "tool call" starts a background server and returns; the model then keeps working.
        fake.write_text('#!/bin/bash\nbash -c \'sleep 300 & echo $! > "$SERVER_PID_FILE"\'\nexec sleep 120\n')
        fake.chmod(0o755)
        (tmp / "registry.json").write_text('{"models":[{"id":"fake/model","provider":"fake",'
                                           '"cli_hints":{"opencode":"fake/model"},"fallback":[]}]}')
        env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "LANG": "C.UTF-8",
            "TMPDIR": str(tmp / "tmp"), "OPENCODE_BIN": str(fake), "SERVER_PID_FILE": str(server_file),
            "DISPATCH_RUNNER": str(ROOT / "adapters/opencode/runner.sh"),
            "DISPATCH_RUNNER_NAME": "opencode", "DISPATCH_RESUME": "1",
            "CAPABILITIES_FILE": str(ROOT / "adapters/opencode/capabilities.env"),
            "MODEL_REGISTRY": str(tmp / "registry.json"),
            "LOG_DIR": str(tmp / "logs"), "PID_DIR": str(tmp / "pids"), "LEDGER_DIR": str(tmp / "ledger"),
            "ORACFIT_WORKDIR": str(work),
            "ORACFIT_USAGE_DIR": str(tmp / "usage"), "ORACFIT_USO_DIR": str(tmp / "uso"),
            "ORACFIT_USAGE_OBS": str(tmp / "observations.jsonl"), "ORACFIT_NTFY_TOPIC": "",
            # only the absolute cap fires, at the first watchdog check (~10 s)
            "DISPATCH_TIMEOUT": "8", "DISPATCH_SILENT_LIMIT": "900",
        }
        dispatch = subprocess.run(["bash", str(DISPATCH), "fake/model", str(tmp / "spec.md"), TASK],
                                  cwd=work, env=env, capture_output=True, text=True, timeout=60)
        log = tmp / "logs" / f"dispatch-{TASK}.log"
        pid_file = tmp / "pids" / f"dispatch-{TASK}.pid"
        if dispatch.returncode != 0 or not log.exists():
            print("HARNESS: the run did not start", dispatch.stdout, dispatch.stderr)
            return 2
        deadline = time.time() + 45
        while time.time() < deadline and "WATCHDOG" not in log.read_text():
            time.sleep(0.5)
        if "WATCHDOG" not in log.read_text():
            print("HARNESS: the watchdog did not act")
            return 2
        time.sleep(2)
        run_pid = int(pid_file.read_text())
        if alive(run_pid) or not server_file.exists():
            print("HARNESS: the run is still alive or the server never started")
            return 2
        deadline = time.time() + 40
        while time.time() < deadline and subprocess.run(
                ["pgrep", "-f", r"ledger-finalize\.sh %s$" % TASK], capture_output=True).returncode == 0:
            time.sleep(0.2)
        server_pid = int(server_file.read_text().strip())
        leftover = alive(server_pid)
        if not leftover:
            return 0
        print(f"BUG SHOWN: expected the background process the model started (pid {server_pid}) to be dead after "
              f"the watchdog stopped the run, got it alive (parent pid {parent_of(server_pid)})")
        return 1
    finally:
        if server_pid and alive(server_pid):
            try:
                os.kill(server_pid, signal.SIGKILL)  # started by this proof
            except OSError:
                pass
        shutil.rmtree(tmp, ignore_errors=True)


def parent_of(pid):
    try:
        fields = pathlib.Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return fields[1]
    except (OSError, IndexError):
        return "?"


if __name__ == "__main__":
    sys.exit(main())
