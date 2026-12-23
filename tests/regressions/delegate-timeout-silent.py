#!/usr/bin/env python3
"""Proof: llms-delegate.py never applies --timeout while the engine prints no output."""
import sys

sys.dont_write_bytecode = True

import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin"))
import lib_delegations as dl  # noqa: E402

TARGET = ROOT / "bin" / "llms-delegate.py"


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-ld-timeout-silent-")).resolve()
    proc = None
    try:
        workdir = tmp / "w"
        logs = tmp / "logs"
        workdir.mkdir()
        logs.mkdir()
        spec = tmp / "spec.md"
        spec.write_text("# silent task\n", encoding="utf-8")
        silent = tmp / "silent_engine.py"
        silent.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")

        env = {
            **os.environ,
            "PYTHONDONTWRITEBYTECODE": "1",
            "ENGINE_CMD": f"{sys.executable} -B {silent}",
            "DISPATCH_USAGE_FEEDBACK": "0",
            "ORACFIT_USAGE_DIR": str(tmp / "usage"),
            "ORACFIT_USO_DIR": str(tmp / "uso"),
            "LOG_DIR": str(tmp / "envlogs"),
            "ORACFIT_SECRETS_FILE": str(tmp / "no-secrets.env"),
            "ORACFIT_NTFY_TOPIC": "",
        }
        proc = subprocess.Popen(
            [sys.executable, "-B", str(TARGET),
             "--engine", "dsh", "--title", "silent timeout proof", "--spec", str(spec),
             "--workdir", str(workdir), "--logs-dir", str(logs), "--timeout", "1"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, start_new_session=True,
        )
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.1)
        time.sleep(0.2)  # allow set_state after process teardown to be appended
        items = dl.build(logs)["items"]
        states = [it["state"] for it in items]
        rc = proc.poll()
        if rc is not None and states == ["failed"]:
            print("OK: silent engine stopped and delegation marked failed")
            return 0
        if rc is None:
            print(
                "BUG SHOWN: expected llms-delegate --timeout 1 to stop a silent engine within 1 s, "
                f"got delegate (rc=None, still running) after 5.0 s and panel state={states} stuck running"
            )
        else:
            print(
                "BUG SHOWN: expected silent run exceeding --timeout 1 to be marked failed, "
                f"got delegate exit={rc} and panel state={states}"
            )
        return 1
    finally:
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
