#!/usr/bin/env python3
"""Finding: bin/ledger-finalize.sh removes the repo lock unconditionally, even when the lock
already belongs to the next run.

bin/dispatch.sh writes its PID into the per-repo lock file and starts one finalizer in the
background. The finalizer polls every 3 s, so when run A ends and run B is dispatched in the
same repo a moment later, B passes the "is the lock PID alive" check and overwrites the lock
with its own PID. A's finalizer then wakes up, finishes, and runs
`[ -n "${DISPATCH_LOCK_FILE:-}" ] && rm -f "$DISPATCH_LOCK_FILE"` — deleting B's lock while B
is still running. A third dispatch in the same repo is then accepted next to B.

Real chain, offline: bin/dispatch.sh -> bin/run-with-fallback.sh -> adapters/opencode/runner.sh
-> fake opencode. Exits 1 with BUG SHOWN while the defect exists, 0 when the finalizer only
removes a lock that still names its own run.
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


def finalizer_alive(task):
    done = subprocess.run(["pgrep", "-f", r"ledger-finalize\.sh %s$" % task],
                          capture_output=True, text=True)
    return done.returncode == 0


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-lock-"))
    try:
        bin_dir, work, home = tmp / "bin", tmp / "work", tmp / "home"
        for path in (bin_dir, work, home, tmp / "tmp"):
            path.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=work, check=True)
        (tmp / "spec.md").write_text("# Task\n")
        # The fake model: the "short" plan ends after 2 s, the "long" plan keeps running.
        fake = bin_dir / "opencode"
        fake.write_text('#!/bin/bash\nmodel=""; while [ $# -gt 1 ]; do [ "$1" = "--model" ] && model="$2"; shift; done\n'
                        'case "${model##*/}" in short) sleep 2 ;; *) sleep 25 ;; esac\nexit 0\n')
        fake.chmod(0o755)
        (tmp / "registry.json").write_text("""{"models": [
  {"id": "fake/short", "provider": "fake", "cli_hints": {"opencode": "fake/short"}, "fallback": []},
  {"id": "fake/long", "provider": "fake", "cli_hints": {"opencode": "fake/long"}, "fallback": []}]}""")
        env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "LANG": "C.UTF-8",
            "TMPDIR": str(tmp / "tmp"), "OPENCODE_BIN": str(fake),
            "DISPATCH_RUNNER": str(ROOT / "adapters/opencode/runner.sh"),
            "DISPATCH_RUNNER_NAME": "opencode", "DISPATCH_RESUME": "1",
            "CAPABILITIES_FILE": str(ROOT / "adapters/opencode/capabilities.env"),
            "MODEL_REGISTRY": str(tmp / "registry.json"),
            "LOG_DIR": str(tmp / "logs"), "PID_DIR": str(tmp / "pids"), "LEDGER_DIR": str(tmp / "ledger"),
            "ORACFIT_WORKDIR": str(work),
            "ORACFIT_USAGE_DIR": str(tmp / "usage"), "ORACFIT_USO_DIR": str(tmp / "uso"),
            "ORACFIT_USAGE_OBS": str(tmp / "observations.jsonl"), "ORACFIT_NTFY_TOPIC": "",
            "DISPATCH_SILENT_LIMIT": "900", "DISPATCH_TIMEOUT": "1800",
        }
        pids = tmp / "pids"

        def dispatch(model, task):
            done = subprocess.run(["bash", str(DISPATCH), model, str(tmp / "spec.md"), task],
                                  cwd=work, env=env, capture_output=True, text=True, timeout=60)
            pid_file = pids / f"dispatch-{task}.pid"
            return done.returncode, int(pid_file.read_text()) if pid_file.exists() else None

        def stop(task):
            pid_file = pids / f"dispatch-{task}.pid"
            if pid_file.exists():
                try:
                    os.killpg(int(pid_file.read_text()), signal.SIGKILL)
                except OSError:
                    pass
            # the fake model runs in a process group of its own (runner.sh does set -m)
            subprocess.run(["pkill", "-9", "-f", str(fake)], capture_output=True)

        started = []
        try:
            rc_a, pid_a = dispatch("fake/short", "runa")
            if rc_a != 0 or pid_a is None:
                print("HARNESS: run A did not start", rc_a)
                return 2
            # the operator's next dispatch fires as soon as the previous run's process is gone
            deadline = time.time() + 30
            while alive(pid_a) and time.time() < deadline:
                time.sleep(0.02)
            if alive(pid_a):
                print("HARNESS: run A never ended")
                return 2
            rc_b, pid_b = dispatch("fake/long", "runb")
            if rc_b != 0 or pid_b is None:
                print("HARNESS: run B was not accepted", rc_b)
                return 2
            started += ["runb"]
            deadline = time.time() + 30
            while finalizer_alive("runa") and time.time() < deadline:
                time.sleep(0.1)
            if finalizer_alive("runa"):
                print("HARNESS: the finalizer of run A never finished")
                return 2
            if not alive(pid_b):
                print("HARNESS: run B ended too early")
                return 2
            locks = list(pids.glob("dispatch-repo-*.lock"))
            owner = locks[0].read_text().strip() if locks else None
            if owner == str(pid_b):
                return 0
            rc_c, pid_c = dispatch("fake/long", "runc")
            if pid_c is not None:
                started.append("runc")
            print(f"BUG SHOWN: expected the repo lock to name run B ({pid_b}) while B runs and a third dispatch "
                  f"to be refused (exit 3), got lock={owner or 'deleted'} and the third dispatch exited {rc_c} "
                  "next to the running B")
            return 1
        finally:
            for task in started:
                stop(task)
            deadline = time.time() + 40
            while time.time() < deadline and any(finalizer_alive(t) for t in started):
                time.sleep(0.2)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
