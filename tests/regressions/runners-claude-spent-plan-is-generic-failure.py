#!/usr/bin/env python3
"""A spent Claude plan is not reported as exit 4 by adapters/claude-code/runner.sh: nothing in the runner
maps a spent plan to exit 4, although its own header lists "4=quota exausta".

When the plan's window is over, `claude -p` reports that the usage limit was reached and exits non-zero.
The runner answers 1 (a plain failure), or 2 when the message arrives inside a 429. The callers treat 1
and 2 as anything but an empty plan: bin/dispatch-mode.sh runs the oracle on work the model never did,
feeds that failure back as the model's "gap" and spends every remaining attempt on the same empty plan,
and bin/run-with-fallback.sh only moves to the next model of the chain on exit 4.

Runs the real adapters/claude-code/runner.sh against a fake claude that refuses the call. Exits 1 with
BUG SHOWN while the defect exists, 0 when the refusal is exit 4 and a true per-minute rate limit keeps 2.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
RUNNER = ROOT / "adapters" / "claude-code" / "runner.sh"


def reply(result):
    """One error reply of `claude -p --output-format json`, as in tests/test-claude-code-cost.sh."""
    return ('{"type":"result","subtype":"success","is_error":true,"result":"%s","total_cost_usd":0,'
            '"usage":{"input_tokens":0,"cache_read_input_tokens":0,"cache_creation_input_tokens":0,'
            '"output_tokens":0},"permission_denials":[]}' % result)


SPENT = "Claude AI usage limit reached|your limit will reset at 7am"
PER_MINUTE = ("This request would exceed your account's rate limit of 50,000 input tokens per minute. "
              "For details, refer to: https://docs.anthropic.com")

# (case, what the fake claude prints, json format on, exit of the fake claude, exit the runner must give)
CASES = [
    ("a spent plan reported inside a 429",
     reply('API Error: 429 {"type":"error","error":{"type":"rate_limit_error","message":"%s"}}' % SPENT), True, 1, 4),
    ("a spent plan reported as a plain line in text format", SPENT, False, 1, 4),
    ("a per-minute rate limit",
     reply('API Error: 429 {"type":"error","error":{"type":"rate_limit_error","message":"%s"}}' % PER_MINUTE),
     True, 1, 2),
    ("a failed run that says nothing about the plan", reply("Error: the tool call was interrupted"), True, 1, 1),
]


def run_case(tmp, printed, json_format, fake_exit):
    bin_dir, home, work, out = tmp / "bin", tmp / "home", tmp / "work", tmp / "fake-output.txt"
    for path in (bin_dir, home, work):
        path.mkdir(parents=True, exist_ok=True)
    fake = bin_dir / "claude"
    fake.write_text('#!/bin/bash\ncat "$FAKE_OUTPUT"\nexit "$FAKE_EXIT"\n')
    fake.chmod(0o755)
    out.write_text(printed + "\n")
    (tmp / "spec.md").write_text("# Task\n")
    (tmp / "registry.json").write_text(json.dumps({"models": [{"id": "claude-sonnet-5", "cli_hints": {"claude": "sonnet"}}]}))
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "LANG": "C.UTF-8",
        "CLAUDE_BIN": str(fake), "MODEL_REGISTRY": str(tmp / "registry.json"),
        "DISPATCH_RUNNER_FORMAT_JSON": "1" if json_format else "0",
        "FAKE_OUTPUT": str(out), "FAKE_EXIT": str(fake_exit),
    }
    done = subprocess.run(["bash", str(RUNNER), "claude-sonnet-5", str(tmp / "spec.md")],
                          cwd=work, env=env, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout + done.stderr


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-claude-plan-"))
    try:
        for case, printed, json_format, fake_exit, expected in CASES:
            code, output = run_case(tmp, printed, json_format, fake_exit)
            if code != expected:
                print(f"BUG SHOWN: expected exit {expected} for {case}, got exit {code}")
                return 1
        print("OK: a spent plan is exit 4 and a per-minute rate limit keeps exit 2")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
