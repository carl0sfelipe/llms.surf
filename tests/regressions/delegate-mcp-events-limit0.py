#!/usr/bin/env python3
"""Proof: lib_mcp.py events with limit=0 returns the entire history via merged[-0:]."""
import sys

sys.dont_write_bytecode = True

import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin"))
import lib_mcp  # noqa: E402

assert Path(lib_mcp.__file__).resolve() == (ROOT / "bin" / "lib_mcp.py").resolve()


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-mcp-limit0-")).resolve()
    try:
        srv = lib_mcp.McpServer(tmp / "logs")
        did = srv.call("track", {"title": "limit check", "agent": "tester"})["id"]
        for i in range(3):
            srv.call("step", {"id": did, "text": f"step number {i}", "kind": "step"})

        try:
            res = srv.call("events", {"id": did, "limit": 0})
        except lib_mcp.ToolError:
            print("OK: limit=0 refused with ToolError")
            return 0
        got_count = len(res["events"])
        if got_count == 0:
            print("OK: limit=0 returned zero events")
            return 0
        print(
            "BUG SHOWN: expected events with limit=0 to return 0 events, "
            f"got {got_count} events (the full history, from merged[-0:] == merged[0:])"
        )
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
