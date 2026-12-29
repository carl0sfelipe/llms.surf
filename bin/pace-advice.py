#!/usr/bin/env python3
"""pace-advice.py <executor id>: what the cockpit says about that executor's quota, for scripts.

Prints one word: accelerate | hold | brake | brake_now | wait_reset | stop | use_extra_reset |
measuring | unknown. Exit 0 only for accelerate and hold (new work is welcome), else 1; 2 bad usage.
An unreadable quota is `unknown`: nobody starts extra work on a meter nobody can see.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib_cockpit  # noqa: E402
import lib_pacing_sources  # noqa: E402

GO = ("accelerate", "hold")


def advice_for(executor: str, rows: list[dict]) -> str:
    # An executor may have one row per machine: one machine with quota is enough to welcome work.
    words = [str(r.get("advice") or "unknown") for r in rows
             if r.get("id") == executor and not r.get("stale") and not r.get("no_reading")]
    return next((go for go in GO if go in words), words[0] if words else "unknown")


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: pace-advice.py <executor id>", file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    queue = os.environ.get("ORACFIT_AGY_QUEUE")
    pacing = lib_pacing_sources.build(Path(queue).expanduser() if queue else None, now)
    rows = lib_cockpit.executors({"quotas": pacing["subscriptions"]}, now)
    word = advice_for(sys.argv[1], rows)
    print(word)
    return 0 if word in GO else 1


if __name__ == "__main__":
    sys.exit(main())
