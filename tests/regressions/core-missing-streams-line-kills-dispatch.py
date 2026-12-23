#!/usr/bin/env python3
"""Finding: bin/dispatch.sh dies right after launching the model when the capabilities file has
no STREAMS_OUTPUT= line, leaving the run without watchdog, without finalizer and without a lock
release.

Lines 148-153 read the declaration with
    STREAMS=$(grep -E '^STREAMS_OUTPUT=' "$CAPABILITIES_FILE" | tail -1 | cut -d= -f2 | tr -d '[:space:]')
under `set -euo pipefail`. The comment above promises that a missing line means
"not streaming", and line 152 even defaults the empty value to 0 — but grep exits 1 when nothing
matches, pipefail propagates it, and errexit kills dispatch.sh at line 151. By then the runner
is already running in the background (line 123) and the lock, PID and meta files are written
(127-128): the watchdog (164) and bin/ledger-finalize.sh (215) are never started.

Real bin/dispatch.sh -> bin/run-with-fallback.sh -> adapters/opencode/runner.sh with a fake
opencode, offline. Exits 1 with BUG SHOWN while the defect exists, 0 when a missing
STREAMS_OUTPUT line is treated as "does not stream" and the run is capped and recorded.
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
TASK = "nocap"


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-streams-"))
    try:
        bin_dir, work, home = tmp / "bin", tmp / "work", tmp / "home"
        for path in (bin_dir, work, home, tmp / "tmp"):
            path.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=work, check=True)
        (tmp / "spec.md").write_text("# Task\n")
        # a capabilities file that declares the run capability but not STREAMS_OUTPUT
        (tmp / "capabilities.env").write_text("DISPATCH=1\n")
        # the model works for 13 s: longer than the 5 s cap below
        fake = bin_dir / "opencode"
        fake.write_text('#!/bin/bash\nsleep 13\necho \'{"type":"step_finish"}\'\nexit 0\n')
        fake.chmod(0o755)
        (tmp / "registry.json").write_text('{"models":[{"id":"fake/model","provider":"fake",'
                                           '"cli_hints":{"opencode":"fake/model"},"fallback":[]}]}')
        env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "LANG": "C.UTF-8",
            "TMPDIR": str(tmp / "tmp"), "OPENCODE_BIN": str(fake),
            "DISPATCH_RUNNER": str(ROOT / "adapters/opencode/runner.sh"),
            "DISPATCH_RUNNER_NAME": "opencode", "DISPATCH_RESUME": "1",
            "CAPABILITIES_FILE": str(tmp / "capabilities.env"),
            "MODEL_REGISTRY": str(tmp / "registry.json"),
            "LOG_DIR": str(tmp / "logs"), "PID_DIR": str(tmp / "pids"), "LEDGER_DIR": str(tmp / "ledger"),
            "ORACFIT_WORKDIR": str(work),
            "ORACFIT_USAGE_DIR": str(tmp / "usage"), "ORACFIT_USO_DIR": str(tmp / "uso"),
            "ORACFIT_USAGE_OBS": str(tmp / "observations.jsonl"), "ORACFIT_NTFY_TOPIC": "",
            "DISPATCH_TIMEOUT": "5", "DISPATCH_SILENT_LIMIT": "10",
        }
        pid_file = tmp / "pids" / f"dispatch-{TASK}.pid"
        dispatch = subprocess.run(["bash", str(DISPATCH), "fake/model", str(tmp / "spec.md"), TASK],
                                  cwd=work, env=env, capture_output=True, text=True, timeout=60)
        pid = int(pid_file.read_text())
        ledger = tmp / "ledger" / "ledger.jsonl"
        # the cap fires at the first watchdog check (~10 s); a finalizer writes the row a few seconds later
        deadline = time.time() + 22
        while time.time() < deadline and not (ledger.exists() and ledger.read_text().strip()):
            time.sleep(0.3)
        if ledger.exists() and ledger.read_text().strip():
            deadline = time.time() + 40
            while time.time() < deadline and subprocess.run(
                    ["pgrep", "-f", r"ledger-finalize\.sh %s$" % TASK], capture_output=True).returncode == 0:
                time.sleep(0.2)
        rows = ledger.read_text().splitlines() if ledger.exists() else []
        # stop whatever the missing watchdog left running (this proof started it)
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass
        subprocess.run(["pkill", "-9", "-f", str(fake)], capture_output=True)
        log = (tmp / "logs" / f"dispatch-{TASK}.log").read_text()
        if dispatch.returncode == 0 and rows:
            return 0
        left = sorted(p.name for p in (tmp / "pids").iterdir())
        print("BUG SHOWN: expected dispatch.sh to exit 0 after launching and the run to be capped and recorded "
              "(one ledger row), got dispatch.sh exit %d with no message, %d ledger rows, "
              "WATCHDOG in log: %s, files left in PID_DIR: %s"
              % (dispatch.returncode, len(rows), "WATCHDOG" in log, left))
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
