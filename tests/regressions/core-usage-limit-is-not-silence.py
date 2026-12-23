"""A plan whose window is spent must end the call at once with exit 4.

OpenCode writes "usage limit reached" to its log and keeps retrying without a word: before the fix the
runner waited until the silence watchdog killed it, and the item was tried again on the same empty plan.
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
with tempfile.TemporaryDirectory() as tmp:
    fake = pathlib.Path(tmp) / "opencode"
    fake.write_text("""#!/bin/bash
[ "$1" = run ] || { echo "opencode-go-key/kimi-k3.2-flash"; exit 0; }
echo 'level=ERROR message="stream error" providerID=opencode-go-key modelID=kimi-k3.2-flash error="OpenCode Go usage limit reached (5-hour, resets in 1h 36m)."' >&2
exec sleep 40
""")
    fake.chmod(0o755)
    spec = pathlib.Path(tmp) / "spec.md"
    spec.write_text("# nothing\n")
    registry = pathlib.Path(tmp) / "registry.json"
    registry.write_text(json.dumps({"models": [{"id": "fake", "cli_hints": {"opencode": "opencode-go-key/kimi-k3.2-flash"}}]}))
    env = dict(os.environ, MODEL_REGISTRY=str(registry), PATH=f"{tmp}:{os.environ['PATH']}", OPENCODE_BIN=str(fake), DISPATCH_NO_REPORT="1", HOME=tmp)
    start = time.time()
    proc = subprocess.run(["bash", str(ROOT / "adapters/opencode/runner.sh"), "fake", str(spec)],
                          capture_output=True, text=True, env=env, timeout=80, cwd=tmp)
    took = time.time() - start
if proc.returncode == 4 and took < 20:
    print("OK: a spent plan ends the call at once")
    sys.exit(0)
print(f"BUG SHOWN: expected exit 4 at once, got exit {proc.returncode} after {took:.0f} s: {proc.stderr[-300:]}")
sys.exit(1)
