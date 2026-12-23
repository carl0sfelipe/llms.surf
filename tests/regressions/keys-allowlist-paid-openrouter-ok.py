#!/usr/bin/env python3
"""Proof: lib-oracfit-allowlist.sh marks a paid model on an allowlisted provider as allowlist_status=ok."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIB = ROOT / "bin" / "lib-oracfit-allowlist.sh"  # loads real bin/lib-oracfit-allowlist.sh


def main() -> int:
    registry = json.loads((ROOT / "model-registry.json").read_text(encoding="utf-8"))
    paid_or = next(
        m for m in registry["models"]
        if m.get("provider") == "openrouter" and m.get("tier") == "paid"
    )
    mid, prov = paid_or["id"], paid_or["provider"]

    with tempfile.TemporaryDirectory() as tmp:
        efetivo = Path(tmp) / "run.efetivo"
        # Exact line written by run-with-fallback.sh: "<ref>\t<provider>\n".
        efetivo.write_text(f"{mid}\t{prov}\n", encoding="utf-8")
        env = {
            **os.environ,
            "HOME": tmp,
            "FREE_PROVIDER_ALLOWLIST": str(ROOT / "data" / "free-provider-allowlist.json"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        proc = subprocess.run(
            [
                "bash", "-c",
                'source "$1"; oracfit_free_path_read "$2"; printf "%s" "$ALLOWLIST_STATUS"',
                "_", str(LIB), str(efetivo),
            ],
            capture_output=True, text=True, timeout=20, env=env,
        )
        status = proc.stdout.strip()

    if proc.returncode == 0 and status and status != "ok":
        return 0

    print(
        "BUG SHOWN: expected paid model "
        f"{mid} (provider {prov}, registry tier=paid, non-:free ref) not to pass the free allowlist "
        f"(expected allowlist_status fora-do-escopo or violado), got ALLOWLIST_STATUS={status!r}"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
