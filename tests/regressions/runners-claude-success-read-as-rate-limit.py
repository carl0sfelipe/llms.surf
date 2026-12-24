#!/usr/bin/env python3
"""A successful claude-code run is reported as a rate limit (exit 2) when "429" appears anywhere in the reply.

adapters/claude-code/runner.sh greps the whole reply for '429|rate.?limit' even when the CLI exited 0. The
reply of a successful run is the model's own text plus its token counts: an answer that adds a retry for
HTTP 429, a line number in a quoted file, or an output token count of 4290 all match. The callers trust
the exit code: bin/run-with-fallback.sh drops the answer, records a rate limit in the usage hub (which
then vetoes that model for the following dispatches) and runs the same work again on the next model of
the chain.

Runs the real adapters/claude-code/runner.sh against a fake claude. Exits 1 with BUG SHOWN while the
defect exists, 0 when a successful run exits 0 and a real rate limit keeps exit 2.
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


def reply(result, output_tokens=310, is_error=False):
    """One reply of `claude -p --output-format json`, as in tests/test-claude-code-cost.sh."""
    return ('{"type":"result","subtype":"success","is_error":%s,"result":"%s","total_cost_usd":0.41,'
            '"usage":{"input_tokens":120,"cache_read_input_tokens":8000,"cache_creation_input_tokens":900,'
            '"output_tokens":%s},"permission_denials":[]}' % (str(is_error).lower(), result, output_tokens))


# (case, what the fake claude prints, json format on, exit of the fake claude, exit the runner must give)
CASES = [
    ("a successful run whose answer adds a retry for HTTP 429",
     reply("Added a retry with backoff for HTTP 429 responses in the client."), True, 0, 0),
    ("a successful run whose output token count is 4290", reply("done", output_tokens=4290), True, 0, 0),
    ("a successful run in text format whose answer mentions a rate limit",
     "The rate limit is now applied per client.", False, 0, 0),
    ("a failed run that reports a 429", reply("API Error: 429 too many requests", is_error=True), True, 1, 2),
    ("a reply flagged as error that reports a 429",
     reply("API Error: 429 too many requests", is_error=True), True, 0, 2),
    ("a failed run whose session expired", "OAuth session expired, please login again", True, 1, 3),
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
    return done.returncode, done.stdout


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-claude-class-"))
    try:
        for case, printed, json_format, fake_exit, expected in CASES:
            code, stdout = run_case(tmp, printed, json_format, fake_exit)
            if code != expected:
                print(f"BUG SHOWN: expected exit {expected} for {case}, got exit {code}")
                return 1
            if printed.splitlines()[0] not in stdout:
                print(f"BUG SHOWN: expected the reply of {case} on the runner's output, got: {stdout.strip()!r}")
                return 1
        print("OK: a successful run exits 0 whatever its reply holds, and a real rate limit keeps exit 2")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
