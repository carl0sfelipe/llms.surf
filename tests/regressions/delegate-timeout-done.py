#!/usr/bin/env python3
"""Proof: llms-delegate.py reports a run that exceeded --timeout as done (exit 0)."""
import sys

sys.dont_write_bytecode = True

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin"))
import lib_delegations as dl  # noqa: E402

TARGET = ROOT / "bin" / "llms-delegate.py"


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-ld-timeout-done-")).resolve()
    try:
        workdir = tmp / "w"
        logs = tmp / "logs"
        workdir.mkdir()
        logs.mkdir()
        spec = tmp / "spec.md"
        spec.write_text("# task\n", encoding="utf-8")
        engine = tmp / "engine.sh"
        engine.write_text("#!/bin/sh\nsleep 2\necho engine-finished-late\nexit 0\n", encoding="utf-8")
        engine.chmod(0o755)

        env = {
            **os.environ,
            "PYTHONDONTWRITEBYTECODE": "1",
            "ENGINE_CMD": str(engine),
            "DISPATCH_USAGE_FEEDBACK": "0",
            "ORACFIT_USAGE_DIR": str(tmp / "usage"),
            "ORACFIT_USO_DIR": str(tmp / "uso"),
            "LOG_DIR": str(tmp / "envlogs"),
            "ORACFIT_SECRETS_FILE": str(tmp / "no-secrets.env"),
            "ORACFIT_NTFY_TOPIC": "",
        }
        proc = subprocess.run(
            [sys.executable, "-B", str(TARGET),
             "--engine", "dsh", "--title", "timeout proof", "--spec", str(spec),
             "--workdir", str(workdir), "--logs-dir", str(logs),
             "--timeout", "1", "--oracle", "true"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        lines = proc.stdout.strip().splitlines()
        did = lines[-1] if lines else ""
        item = dl.get(logs, did) if did else None
        if item is None:
            print(f"BUG SHOWN: expected a recorded delegation item, got none (stdout={proc.stdout!r}, stderr={proc.stderr[-200:]!r})")
            return 1
        steps = [s["text"] for s in item["steps"]]
        timed_out = any("stopped after 1 s" in s for s in steps)
        if item["state"] == "failed" and proc.returncode != 0 and timed_out:
            print("OK: timed-out delegation recorded as failed with nonzero exit")
            return 0
        print(
            "BUG SHOWN: expected a run that exceeded --timeout 1 to fail, got "
            f"state={item['state']} exit={proc.returncode} with timeout step recorded={timed_out} and oracle=passed"
        )
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
