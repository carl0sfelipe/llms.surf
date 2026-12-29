#!/usr/bin/env python3
"""A successful zcode run comes back as exit 3, 2 or 4 when the model's own answer says "authentication",
holds "429" in a token count, or mentions "quota".

adapters/zcode/runner.sh greps the whole output of the CLI for those words on every run, successful or
not. With --json that output is the agent's work, so the answer of a task about a login is read as a
configuration error. The callers trust the exit code: bin/dispatch-mode.sh stops every attempt on exit 3
and prints "fix the configuration", and bin/run-with-fallback.sh moves to the next model on 2, 3 or 4 and
runs the same work again.

Runs the real adapters/zcode/runner.sh against a fake zcode in a temporary HOME. Exits 1 with BUG SHOWN
while the defect exists, 0 when a successful run exits 0 and a line the CLI itself prints keeps its code.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
RUNNER = ROOT / "adapters" / "zcode" / "runner.sh"
HINT = "builtin:zai/glm-fixture"
OWNER_CONFIG = {"model": {"main": HINT},
                "provider": {"builtin:zai": {"kind": "anthropic", "options": {"apiKey": "fixture-key"}}}}
# (case, what the fake zcode prints, exit of the fake zcode, exit the runner must give)
CASES = [
    ("a successful run whose answer mentions 'authentication'",
     '{"type":"text","text":"I moved the authentication check into its own middleware."}', 0, 0),
    ("a successful run whose token count holds 429",
     '{"type":"text","text":"done"}\n{"type":"step_finish","tokens":{"input":120,"output":4290}}', 0, 0),
    ("a successful run whose answer mentions 'quota'",
     '{"type":"text","text":"The quota is now enforced per tenant."}', 0, 0),
    ("a run where the CLI itself prints 'Model provider is missing an API key'",
     "Model provider is missing an API key", 0, 3),
    ("a failed run that prints 'token expired'", '{"type":"text","text":"token expired"}', 1, 3),
]


def run_case(tmp, printed, fake_exit):
    bin_dir, home, work, out = tmp / "bin", tmp / "home", tmp / "work", tmp / "fake-output.txt"
    for path in (bin_dir, home / ".zcode" / "cli", work, tmp / "tmp"):
        path.mkdir(parents=True, exist_ok=True)
    config = home / ".zcode" / "cli" / "config.json"
    config.write_text(json.dumps(OWNER_CONFIG))
    fake = bin_dir / "zcode"
    fake.write_text('#!/bin/bash\ncat "$FAKE_OUTPUT"\nexit "$FAKE_EXIT"\n')
    fake.chmod(0o755)
    out.write_text(printed + "\n")
    (tmp / "spec.md").write_text("# Task\n")
    (tmp / "registry.json").write_text(json.dumps({"models": [{"id": "glm-fixture", "cli_hints": {"zcode": HINT}}]}))
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "LANG": "C.UTF-8",
        "TMPDIR": str(tmp / "tmp"), "ZCODE_BIN": str(fake), "ZCODE_CLI_CONFIG": str(config),
        "MODEL_REGISTRY": str(tmp / "registry.json"), "DISPATCH_RUNNER_FORMAT_JSON": "1",
        "FAKE_OUTPUT": str(out), "FAKE_EXIT": str(fake_exit),
    }
    done = subprocess.run(["bash", str(RUNNER), "glm-fixture", str(tmp / "spec.md")],
                          cwd=work, env=env, capture_output=True, text=True, timeout=60)
    restored = config.read_text() == json.dumps(OWNER_CONFIG)
    return done.returncode, done.stdout, restored


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-zcode-class-"))
    try:
        for case, printed, fake_exit, expected in CASES:
            code, stdout, restored = run_case(tmp, printed, fake_exit)
            if code != expected:
                print(f"BUG SHOWN: expected exit {expected} for {case}, got exit {code}")
                return 1
            if not restored:
                print(f"BUG SHOWN: expected the owner's zcode config back after {case}, got it changed")
                return 1
        print("OK: a successful run exits 0 whatever its answer says, and the CLI's own errors keep their code")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
