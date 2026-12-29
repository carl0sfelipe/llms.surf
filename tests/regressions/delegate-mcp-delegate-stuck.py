#!/usr/bin/env python3
"""Proof: lib_mcp.py delegate leaves a permanent queued item when dispatch_fn raises."""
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
    tmp = Path(tempfile.mkdtemp(prefix="proof-mcp-delegate-")).resolve()
    try:
        logs = tmp / "logs"
        spec_dir = tmp / "specs"

        def raising_dispatch(adapter, mode, spec_path, task, model):
            # Like the panel's _launch_dispatch: subprocess.run(cwd=workdir) raises OSError
            # (only TimeoutExpired is caught there); an OSError escapes the dispatch function.
            raise FileNotFoundError(2, "No such file or directory", str(tmp / "gone-workdir"))

        srv = lib_mcp.McpServer(logs, dispatch_fn=raising_dispatch, spec_dir=spec_dir)
        resp = srv.handle({
            "jsonrpc": "2.0", "id": 7, "method": "tools/call",
            "params": {"name": "delegate", "arguments": {
                "title": "MCP dispatched task", "adapter": "stub", "spec": "# Task\n## Oracle\ntrue\n",
            }},
        })
        store_items = [it for it in dl.build(logs)["items"] if it.get("source") == "mcp"]
        stuck = [(it["id"], it["state"]) for it in store_items if it["state"] == "queued"]
        if not stuck:
            states = [it["state"] for it in store_items]
            print(f"OK: no orphaned queued item left behind after dispatch exception (states={states})")
            return 0
        print(
            "BUG SHOWN: expected a failed delegate dispatch to mark its to-do item failed (or leave none), "
            f"got items stuck in state queued forever: {stuck}, while handle() returned {resp}"
        )
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
