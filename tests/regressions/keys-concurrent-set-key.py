#!/usr/bin/env python3
"""Proof: lib_secrets.py loses an acknowledged key when two panel threads save different keys at once."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin"))
import lib_secrets  # noqa: E402  # loads real bin/lib_secrets.py


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        secrets_file = base / "secrets" / "secrets.env"
        providers_file = base / "providers.json"
        providers_file.write_text(json.dumps({
            "providers": [
                {"id": "prov-a", "label": "A", "kind": "api_key", "env": "PROVA_API_KEY"},
                {"id": "prov-b", "label": "B", "kind": "api_key", "env": "PROVB_API_KEY"},
            ]
        }), encoding="utf-8")
        env = {
            "HOME": str(base / "home"),
            "ORACFIT_SECRETS_FILE": str(secrets_file),
            "ORACFIT_PROVIDERS_FILE": str(providers_file),
        }

        with mock.patch.dict(os.environ, env):
            orig_read = lib_secrets._read
            barrier = threading.Barrier(2)
            count_lock = threading.Lock()
            calls = 0

            def sync_read(*args, **kwargs):
                nonlocal calls
                values = orig_read(*args, **kwargs)
                with count_lock:
                    calls += 1
                    my_call = calls
                if my_call <= 2:
                    try:
                        barrier.wait(timeout=3)
                    except threading.BrokenBarrierError:
                        pass
                return values

            outcomes: dict[str, object] = {}

            def save(pid: str, value: str) -> None:
                try:
                    outcomes[pid] = lib_secrets.set_key(pid, value)
                except Exception as exc:
                    outcomes[pid] = exc

            with mock.patch.object(lib_secrets, "_read", sync_read):
                t1 = threading.Thread(target=save, args=("prov-a", "FAKEKEY-A-11111111"))
                t2 = threading.Thread(target=save, args=("prov-b", "FAKEKEY-B-22222222"))
                t1.start()
                t2.start()
                t1.join(timeout=20)
                t2.join(timeout=20)

            after = {}
            for line in secrets_file.read_text(encoding="utf-8").splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    k, _, v = line.partition("=")
                    after[k.strip()] = v.strip()

        expected = {"prov-a": ("PROVA_API_KEY", "FAKEKEY-A-11111111"),
                    "prov-b": ("PROVB_API_KEY", "FAKEKEY-B-22222222")}
        lost_acked = []
        for pid, (env_name, value) in expected.items():
            out = outcomes.get(pid)
            if isinstance(out, dict) and out.get("ok") is True and after.get(env_name) != value:
                lost_acked.append(pid)

        if not lost_acked:
            return 0

        print(
            "BUG SHOWN: expected every set_key returning ok=True to leave its key in secrets.env, "
            f"got silently lost keys for {lost_acked} after concurrent saves; stored vars={sorted(after)}"
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
