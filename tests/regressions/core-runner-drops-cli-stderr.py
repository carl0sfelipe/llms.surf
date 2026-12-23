#!/usr/bin/env python3
"""Finding: adapters/opencode/runner.sh throws away the CLI's stderr, so a failed run (exit 1)
leaves no trace of why it failed.

The CLI's stderr goes to a tempfile (`2> "$ERR_F"`) that is only searched for rate-limit and
balance lines; `trap limpar EXIT` deletes it when the runner exits. On any other failure
(model not found, 401, unknown flag, network down) the runner prints nothing and exits 1: the
dispatch log holds no reason, the ledger row holds `runner_exit=1` and an empty `log_tail`,
and the cause cannot be recovered. The runner's own comment records this symptom as the reason
an earlier incident was hard to find ("runner_exit=1 in about 1 s, no visible stderr").

Runs the real adapters/opencode/runner.sh against a fake opencode that fails on stderr.
Exits 1 with BUG SHOWN while the defect exists, 0 when the CLI's error reaches the runner's
output (and so the dispatch log) on a non-zero exit.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
RUNNER = ROOT / "adapters" / "opencode" / "runner.sh"
MESSAGE = "Error: provider fake rejected the request: 401 Unauthorized modelID=model"


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-stderr-"))
    try:
        bin_dir, home = tmp / "bin", tmp / "home"
        bin_dir.mkdir()
        home.mkdir()
        (tmp / "tmp").mkdir()
        fake = bin_dir / "opencode"
        fake.write_text(f'#!/bin/bash\necho "{MESSAGE}" >&2\nexit 1\n')
        fake.chmod(0o755)
        (tmp / "spec.md").write_text("# Task\n")
        (tmp / "registry.json").write_text(json.dumps({"models": [
            {"id": "fake/model", "provider": "fake", "cli_hints": {"opencode": "fake/model"}, "fallback": []}]}))
        env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "LANG": "C.UTF-8",
            "TMPDIR": str(tmp / "tmp"), "OPENCODE_BIN": str(fake),
            "MODEL_REGISTRY": str(tmp / "registry.json"), "DISPATCH_NO_REPORT": "1",
        }
        done = subprocess.run(["bash", str(RUNNER), "fake/model", str(tmp / "spec.md")],
                              cwd=tmp, env=env, capture_output=True, text=True, timeout=60)
        output = done.stdout + done.stderr
        if done.returncode == 1 and "401 Unauthorized" in output:
            return 0
        print(f"BUG SHOWN: expected the runner to exit 1 and pass on the CLI's error line ('{MESSAGE}'), "
              f"got exit {done.returncode} and this output: {output.strip()!r}")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
