#!/usr/bin/env python3
"""Proof: lib_spec_relay.py maps distinct non-UTF-8 passphrase files to the same passphrase."""
import sys

sys.dont_write_bytecode = True

import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin"))
import lib_spec_relay as relay  # noqa: E402

# Ensure the proof references and loads the real relay module file.
assert Path(relay.__file__).resolve() == (ROOT / "bin" / "lib_spec_relay.py").resolve()


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-relay-keyfile-")).resolve()
    try:
        spec = tmp / "spec.yaml"
        secret_text = "secret: launch-code-42\n"
        spec.write_text(secret_text, encoding="utf-8")
        k1 = tmp / "key1.bin"
        k2 = tmp / "key2.bin"
        k1.write_bytes(b"vault-key-\xff-tail\n")
        k2.write_bytes(b"vault-key-\xfe-tail\n")  # one byte different: 0xff vs 0xfe

        try:
            p1 = relay.read_passphrase(k1)
            p2 = relay.read_passphrase(k2)
        except relay.RelayError:
            print("OK: non-UTF-8 passphrase file refused with RelayError")
            return 0

        bundle = relay.seal(spec, p1, iterations=relay.MIN_ITERATIONS)
        try:
            opened = relay.open_bundle(bundle, p2)
        except relay.RelayAuthError:
            print("OK: distinct keyfile bytes rejected by authentication")
            return 0
        except relay.RelayError:
            print("OK: second keyfile refused with RelayError")
            return 0

        print(
            "BUG SHOWN: expected key2 (one byte different from key1) to be rejected with RelayAuthError, "
            f"got successful decryption {opened!r} because both files became {ascii(p1)} via utf-8 errors=replace"
        )
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
