#!/usr/bin/env python3
"""Proof: a cycle in closed fallback lanes spins work_on forever and hangs the fleet."""
from __future__ import annotations

import importlib.util
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "bin" / "dispatch-fleet.py"


def run_child() -> int:
    spec = importlib.util.spec_from_file_location("dispatch_fleet_under_test", SCRIPT)
    df = importlib.util.module_from_spec(spec)
    sys.modules["dispatch_fleet_under_test"] = df
    spec.loader.exec_module(df)

    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        work = t / "work"
        work.mkdir()
        (work / "a.txt").write_text("base\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=work, check=True, timeout=15)
        df.git(work, "add", "-A")
        df.git(work, "commit", "-qm", "base")

        item = {
            "name": "it", "lane": "a", "attempts": 3,
            "work": work, "dir": t, "spec_path": work / "a.txt",
        }
        # All three lanes are out of quota; b and c point to each other in a cycle that
        # never returns to item["lane"] ("a").
        lanes = {"a": {"fallback": "b"}, "b": {"fallback": "c"}, "c": {"fallback": "b"}}
        closed = {"a", "b", "c"}
        print("ENTERING_WORK_ON", file=sys.stderr, flush=True)
        result = df.work_on(item, lanes, closed, {})
        print("RETURNED", result.get("why"), flush=True)
    return 0


def main() -> int:
    if "--child" in sys.argv:
        return run_child()

    proc = subprocess.Popen(
        [sys.executable, "-B", str(Path(__file__).resolve()), "--child"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        start_new_session=True, env=dict(os.environ),
    )
    try:
        out, err = proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        # Kill only the process group of the child we just started.
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        print("BUG SHOWN: expected work_on to stop when the closed-lane fallback chain cycles "
              "and report no plan left, got work_on still spinning forever after 5 seconds")
        return 1

    if "ENTERING_WORK_ON" in err:
        # It entered work_on and terminated instead of spinning forever.
        return 0
    detail = " ".join((out + " " + err).split())[:150]
    print(f"BUG SHOWN: expected work_on to be reached and terminate, got early failure: {detail}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
