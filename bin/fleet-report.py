#!/usr/bin/env python3
"""Compare fleet lanes across results.jsonl files written by bin/dispatch-fleet.py.

    bin/fleet-report.py FILE [FILE...] [--json]

Each lane is one paid plan. The report sums attempts, passes, first-try passes, median
seconds and output tokens, and output tokens per passed item (including failed attempts
in the token total). With --json it prints one JSON object; otherwise a compact table.

Exit: 0 = report printed, 3 = a file could not be read.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path


def read_results(paths: list[Path]) -> tuple[list[dict], int, int, list[dict]]:
    """Collect valid result objects and count unreadable lines and items without a lane."""
    rows: list[dict] = []
    no_lane = 0
    unreadable = 0
    failed: list[dict] = []
    for path in paths:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                text = line.strip()
                if not text:
                    continue
                try:
                    rec = json.loads(text)
                except ValueError:
                    unreadable += 1
                    continue
                if not isinstance(rec, dict):
                    unreadable += 1
                    continue
                why = rec.get("why", "")
                if why is None:
                    why = ""
                elif not isinstance(why, str):
                    why = str(why)
                if not rec.get("passed"):
                    failed.append({"name": rec.get("name"), "run": rec.get("run"), "why": why})
                lane = rec.get("lane")
                if lane is None or lane == "":
                    no_lane += 1
                else:
                    rec["why"] = why
                    rows.append(rec)
    return rows, no_lane, unreadable, failed


def build_report(paths: list[Path]) -> dict:
    rows, no_lane, unreadable, failed = read_results(paths)
    grouped: dict[str, list[dict]] = {}
    spent: dict[str, int] = {}  # an item that changed plans charges each one only for its own tokens
    for rec in rows:
        grouped.setdefault(rec["lane"], []).append(rec)
        for lane, used in (rec.get("by_lane") or {rec["lane"]: rec.get("tokens") or {}}).items():
            grouped.setdefault(lane, [])
            spent[lane] = spent.get(lane, 0) + used.get("output", 0)

    lanes = []
    for name, items in grouped.items():
        passed = sum(1 for r in items if r.get("passed"))
        first_try = sum(1 for r in items if r.get("passed") and r.get("attempts") == 1)
        seconds = [r.get("seconds", 0) for r in items]
        outputs = [((r.get("by_lane") or {}).get(name) or r.get("tokens") or {}).get("output", 0) for r in items]
        lanes.append({
            "lane": name,
            "items": len(items),
            "passed": passed,
            "first_try": first_try,
            "median_seconds": statistics.median(seconds) if items else None,
            "median_output": statistics.median(outputs) if items else None,
            "output": spent[name],
            "output_per_pass": round(spent[name] / passed) if passed else None,
        })
    lanes.sort(key=lambda s: (-s["items"], str(s["lane"])))
    return {"lanes": lanes, "no_lane": no_lane, "unreadable": unreadable, "failed": failed}


def fmt_number(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def format_table(report: dict) -> str:
    lines = [f"{'lane':24} {'items':>5} {'pass':>5} {'1st':>5} {'med_s':>7} {'med_out':>8} {'out/pass':>9}"]
    for s in report["lanes"]:
        name = str(s["lane"])[:24]
        lines.append(
            f"{name:24} {s['items']:5d} {s['passed']:5d} {s['first_try']:5d} "
            f"{fmt_number(s['median_seconds']):>7} {fmt_number(s['median_output']):>8} "
            f"{fmt_number(s['output_per_pass']):>9}"[:100]
        )
    for item in report["failed"]:
        lines.append(f"failed {item.get('name')} ({item.get('run')})"[:100])
        lines.append("    " + " ".join(item["why"].split())[:80])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare fleet lanes from results.jsonl files.")
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    args = parser.parse_args(argv)

    for path in args.files:
        if not path.is_file():
            print(f"fleet-report: file not found: {path}", file=sys.stderr)
            return 3
    try:
        report = build_report(args.files)
    except OSError as err:
        print(f"fleet-report: {err}", file=sys.stderr)
        return 3

    if args.json:
        print(json.dumps(report))
    else:
        print(format_table(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
