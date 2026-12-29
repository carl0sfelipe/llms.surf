#!/usr/bin/env python3
"""Proof: lib-free-credentials.sh returns exit 1 (no key) instead of 3 (corrupt storage) on invalid UTF-8."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIB = ROOT / "bin" / "lib-free-credentials.sh"  # loads real bin/lib-free-credentials.sh


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        auth_file = base / "auth.json"
        # Corrupted JSON store containing bytes that are not valid UTF-8.
        auth_file.write_bytes(b'{"opencode": {"type": "api", "key": "\xff\xfe"}}\n')
        cfg_missing = base / "opencode-missing.json"
        env = {
            **os.environ,
            "HOME": str(base / "home"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "ORACFIT_AUTH_JSON": str(auth_file),
            "ORACFIT_OPENCODE_CONFIG": str(cfg_missing),
        }
        proc = subprocess.run(
            ["bash", "-c", 'source "$1"; free_cred_has_provider opencode', "_", str(LIB)],
            capture_output=True, text=True, timeout=20, env=env,
        )
        rc = proc.returncode

    if rc == 3:
        return 0

    print(
        "BUG SHOWN: expected exit 3 (storage present but illegible/corrupt, fail loud) for auth.json "
        f"with invalid UTF-8, got exit {rc} (interpreted by callers as provider has no stored credential)"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
