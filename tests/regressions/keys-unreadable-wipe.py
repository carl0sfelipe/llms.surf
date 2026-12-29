#!/usr/bin/env python3
"""Proof: lib_secrets.py wipes existing keys when the secrets file is unreadable on save."""
from __future__ import annotations

import json
import os
import sys
import tempfile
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
                {"id": "prov-c", "label": "C", "kind": "api_key", "env": "PROVC_API_KEY"},
            ]
        }), encoding="utf-8")
        env = {
            "HOME": str(base / "home"),
            "ORACFIT_SECRETS_FILE": str(secrets_file),
            "ORACFIT_PROVIDERS_FILE": str(providers_file),
        }
        with mock.patch.dict(os.environ, env):
            lib_secrets.set_key("prov-a", "FAKEKEY-A-11111111")
            lib_secrets.set_key("prov-b", "FAKEKEY-B-22222222")

            # Stored file becomes unreadable (e.g. restored with bad mode/owner).
            secrets_file.chmod(0o000)
            orig_read_text = Path.read_text
            force_eacces = os.access(secrets_file, os.R_OK)

            def guarded_read_text(self, *args, **kwargs):
                if force_eacces and Path(self) == secrets_file:
                    raise PermissionError(13, "Permission denied", str(self))
                return orig_read_text(self, *args, **kwargs)

            raised = None
            result = None
            try:
                with mock.patch.object(Path, "read_text", guarded_read_text):
                    try:
                        result = lib_secrets.set_key("prov-c", "FAKEKEY-C-33333333")
                    except Exception as exc:  # expected when fixed to fail loud
                        raised = exc
            finally:
                if secrets_file.exists():
                    secrets_file.chmod(0o600)

            raw = secrets_file.read_text(encoding="utf-8")
            after = {}
            for line in raw.splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    k, _, v = line.partition("=")
                    after[k.strip()] = v.strip()

            kept = after.get("PROVA_API_KEY") == "FAKEKEY-A-11111111" and after.get("PROVB_API_KEY") == "FAKEKEY-B-22222222"
            if kept:
                return 0

            print(
                "BUG SHOWN: expected saving prov-c on an unreadable secrets.env to fail without losing "
                f"existing keys, got set_key ok={result is not None and result.get('ok')} "
                f"(raised={type(raised).__name__ if raised else None}) and remaining keys {sorted(after)}"
            )
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
