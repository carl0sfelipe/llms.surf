#!/usr/bin/env python3
"""Proof: lib_freellmapi.py provider_allowed grants access on non-list providers / crashes on non-dict JSON."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin"))
import lib_freellmapi  # noqa: E402  # loads real bin/lib_freellmapi.py


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        # "freellmapi" is a substring of the string value, NOT an allowed provider entry.
        string_file = base / "string-providers.json"
        string_file.write_text('{"providers": "do-not-allow-freellmapi"}', encoding="utf-8")
        granted_on_string = lib_freellmapi.provider_allowed(string_file)

        # Valid JSON but wrong top-level shape: gate is supposed to deny (return False), not crash.
        array_file = base / "array.json"
        array_file.write_text('["opencode"]', encoding="utf-8")
        raised = None
        array_allowed = None
        try:
            array_allowed = lib_freellmapi.provider_allowed(array_file)
        except Exception as exc:
            raised = type(exc).__name__

    if not granted_on_string and raised is None and array_allowed is False:
        return 0

    print(
        "BUG SHOWN: expected provider_allowed to return False when freellmapi is not in a providers list "
        f"and for non-object allowlist JSON, got provider_allowed(string 'do-not-allow-freellmapi')={granted_on_string} "
        f"and provider_allowed(list)={array_allowed} raised={raised}"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
