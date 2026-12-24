#!/usr/bin/env python3
"""A successful Antigravity run is reported as a rate limit, a spent quota or a login error because of the
words of its own response.

adapters/antigravity/runner.sh greps the whole JSON reply (and stderr) for '429|rate.?limit|resource.?exhausted',
'quota' and 'not logged in|unauthenticated|login required' whatever the status of the call. The response of a
SUCCESS reply is the model's own text and the reply also carries token counts: an answer that fixes a 429
retry path, or an input token count of 42917, ends with exit 2; an answer that mentions a quota ends with
exit 4. The callers trust the exit code: bin/dispatch-mode.sh stops every attempt on 3 or 4, and
bin/run-with-fallback.sh records an event in the usage hub that never happened and runs the same work
again on the next model of the chain.

Runs the real adapters/antigravity/runner.sh against a fake agy. Exits 1 with BUG SHOWN while the defect
exists, 0 when a successful reply exits 0 and a refused call keeps its code.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
RUNNER = ROOT / "adapters" / "antigravity" / "runner.sh"


def reply(response, status="SUCCESS", input_tokens=120):
    """One `agy -p --output-format json` reply (keys as adapters/antigravity/runner.sh reads them)."""
    return json.dumps({"conversation_id": "c-1", "status": status, "response": response, "duration_seconds": 12.5,
                       "num_turns": 3, "usage": {"input_tokens": input_tokens, "output_tokens": 310,
                                                 "thinking_tokens": 0, "cache_read_tokens": 8000,
                                                 "total_tokens": 8430}})


# (case, what the fake agy prints on stdout, what it prints on stderr, exit of the fake agy, exit the runner must give)
CASES = [
    ("a successful run whose response fixes a 429 retry path",
     reply("Fixed the 429 retry path in the client."), "", 0, 0),
    ("a successful run whose input token count is 42917", reply("done", input_tokens=42917), "", 0, 0),
    ("a successful run whose response mentions a quota",
     reply("Done. The quota is now checked before the upload."), "", 0, 0),
    ("a refused call that exceeded its quota", reply("You exceeded your quota", status="ERROR"), "", 1, 4),
    ("a refused call that hit a 429", "", "Error: 429 Too Many Requests", 1, 2),
    ("a refused call that is not logged in", "", "not logged in: run agy to sign in", 1, 3),
]


def run_case(tmp, stdout_text, stderr_text, fake_exit):
    bin_dir, home, work, out, err = tmp / "bin", tmp / "home", tmp / "work", tmp / "fake-out.txt", tmp / "fake-err.txt"
    for path in (bin_dir, home, work):
        path.mkdir(parents=True, exist_ok=True)
    fake = bin_dir / "agy"
    fake.write_text('#!/bin/bash\ncat "$FAKE_OUT"\ncat "$FAKE_ERR" >&2\nexit "$FAKE_EXIT"\n')
    fake.chmod(0o755)
    out.write_text(stdout_text + "\n")
    err.write_text(stderr_text + "\n" if stderr_text else "")
    (tmp / "spec.md").write_text("# Task\n")
    (tmp / "registry.json").write_text(json.dumps({"models": [{"id": "gemini-helium-high", "cli_hints": {"agy": "gemini-helium-high"}}]}))
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "LANG": "C.UTF-8",
        "AGY_BIN": str(fake), "MODEL_REGISTRY": str(tmp / "registry.json"),
        "FAKE_OUT": str(out), "FAKE_ERR": str(err), "FAKE_EXIT": str(fake_exit),
    }
    done = subprocess.run(["bash", str(RUNNER), "gemini-helium-high", str(tmp / "spec.md")],
                          cwd=work, env=env, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-agy-class-"))
    try:
        for case, stdout_text, stderr_text, fake_exit, expected in CASES:
            code, stdout = run_case(tmp, stdout_text, stderr_text, fake_exit)
            if code != expected:
                print(f"BUG SHOWN: expected exit {expected} for {case}, got exit {code}")
                return 1
            response = json.loads(stdout_text)["response"] if stdout_text else ""
            if response and response not in stdout:
                print(f"BUG SHOWN: expected the response of {case} on the runner's output, got: {stdout.strip()!r}")
                return 1
        print("OK: a successful reply exits 0 whatever its response says, and a refused call keeps its code")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
