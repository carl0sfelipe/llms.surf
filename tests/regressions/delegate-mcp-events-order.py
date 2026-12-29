#!/usr/bin/env python3
"""Proof: lib_mcp.py events tool breaks oldest-first order for same-second steps and thinking."""
import sys

sys.dont_write_bytecode = True

import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin"))
import lib_delegations as dl  # noqa: E402
import lib_mcp  # noqa: E402

assert Path(lib_mcp.__file__).resolve() == (ROOT / "bin" / "lib_mcp.py").resolve()


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-mcp-order-")).resolve()
    try:
        logs = tmp / "logs"
        srv = lib_mcp.McpServer(logs)
        wanted = ["thought one", "action one", "thought two"]
        did = None
        # Real API calls record timestamps at 1-second resolution; pick an item whose three
        # consecutive calls all landed inside the same second (no timestamps modified).
        for attempt in range(200):
            did = srv.call("track", {"title": f"order check {attempt}", "agent": "tester"})["id"]
            srv.call("step", {"id": did, "text": "thought one", "kind": "thinking"})
            srv.call("step", {"id": did, "text": "action one", "kind": "step"})
            srv.call("step", {"id": did, "text": "thought two", "kind": "thinking"})
            item = dl.get(logs, did)
            tss = [e["ts"] for e in item["thinking"] + item["steps"] if e["text"] in wanted]
            if len(tss) == 3 and len(set(tss)) == 1:
                break
            did = None
        if did is None:
            print("BUG SHOWN: expected three consecutive calls to share a second timestamp, got 200 non-matching attempts")
            return 1

        events = srv.call("events", {"id": did})["events"]
        got = [e["text"] for e in events if e["text"] in wanted]
        if got == wanted:
            print("OK: events returned in chronological (oldest-first) order")
            return 0
        print(
            f"BUG SHOWN: expected events oldest first {wanted} (all in the same ts second), got {got}"
        )
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
