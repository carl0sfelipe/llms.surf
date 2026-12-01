#!/usr/bin/env python3
"""lib_mam.py — Model as a Memory: per-model pitfall notes from local telemetry (Milestone 3, path 2).

For (model, task_class) this reads `failure_trace.reason` from every run in
.dispatch/telemetry/runs.jsonl (lib_local_telemetry), clusters the reasons by
prefix and renders short, factual notes with counts:

    "3 of your last 5 EDIT blocks did not match exactly once; copy SEARCH text verbatim."

Rules that keep the notes honest:
  - Only reasons about the MODEL'S OWN OUTPUT become notes. Gateway, routing,
    oracle-timeout and other infrastructure failures are excluded (INFRA_PREFIXES):
    the model cannot learn from them and must not be blamed for them.
  - Cold start = no notes. A model with no recorded runs gets an empty list,
    never an invented or generic tip.
  - Every note carries its counts (n, of, window) and the exact reason prefix,
    so a reader can verify it against runs.jsonl.
  - Local only: this module opens no socket and reads no remote URL.
"""
from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lib_local_telemetry import read_runs  # noqa: E402

DEFAULT_WINDOW = 20  # the last N runs of this (model, task_class) that are considered
MIN_SAMPLE = 3       # fewer own-output runs than this: not enough evidence, no notes
MAX_NOTES = 4

# Reason prefixes that are about the harness, not the model's output. Excluded from notes.
INFRA_PREFIXES = ("gateway_error", "rerouted_to", "oracle_timeout", "repair_unavailable")
# Everything else describes what the model wrote (search_matched_N_times, oracle_fail,
# path_not_allowed, edit_without_search_replace, no_file_blocks, edit_missing_file, ...).

# Factual phrasing per reason cluster. Unknown prefixes fall back to a generic, count-only line.
NOTE_TEXT: dict[str, str] = {
    "search_matched_0_times": "your SEARCH text was not found verbatim in the current file; copy it exactly from the lines shown",
    "search_matched_many": "your SEARCH text matched more than once; add surrounding lines to make it unique",
    "edit_without_search_replace": "an EDIT block had no SEARCH/REPLACE pair; use the exact markers",
    "edit_missing_file": "an EDIT block targeted a file that does not exist; check the allowed paths",
    "no_file_blocks": "the reply contained no FILE/EDIT/RENAME block; reply only with edit blocks",
    "path_not_allowed": "a block named a path outside the allowed list; touch only allowed paths",
    "rename_not_allowed": "a RENAME used a path outside the allowed list; both paths must be allowed",
    "oracle_fail": "the edit applied but the oracle rejected the result; re-read the constraints",
}


def _cluster_key(reason: str) -> str:
    """Reasons that teach the same lesson share one key (every search_matched_N>0 is 'not unique')."""
    head = reason_prefix(reason)
    if head.startswith("search_matched_") and head != "search_matched_0_times":
        return "search_matched_many"
    return head


@dataclass(frozen=True)
class Note:
    model: str
    task_class: str
    reason: str          # the cluster key, e.g. search_matched_0_times
    count: int           # runs in this cluster within the window
    of: int              # runs considered (own-output runs in the window)
    window: int          # the window size used
    text: str            # the rendered, factual sentence

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def reason_prefix(reason: str) -> str:
    """The stable prefix before any ':' detail (search_matched_0_times:src/x.ts -> search_matched_0_times)."""
    return reason.split(":", 1)[0] if reason else ""


def is_infra_reason(reason: str) -> bool:
    prefix = reason_prefix(reason)
    return not prefix or prefix.startswith(INFRA_PREFIXES)


def _own_output_runs(runs: list[dict[str, Any]], model: str, task_class: str, window: int) -> list[dict[str, Any]]:
    """Failed runs of this (model, task_class) whose reason is about the model's output, newest `window`."""
    rows = [r for r in runs
            if r.get("model") == model and r.get("task_class") == task_class
            and not r.get("oracle_pass", False)
            and isinstance(r.get("failure_trace"), dict)]
    reasons = [(r, str(r["failure_trace"].get("reason", ""))) for r in rows]
    own = [(r, reason) for r, reason in reasons if not is_infra_reason(reason)]
    return [r for r, _ in own[-window:]]


def mam_notes(model: str, task_class: str, telemetry_dir: str | Path | None = None,
              window: int = DEFAULT_WINDOW) -> list[Note]:
    """Pitfall notes for one (model, task_class). Empty on cold start or thin evidence."""
    runs = read_runs(telemetry_dir)
    own = _own_output_runs(runs, model, task_class, window)
    if len(own) < MIN_SAMPLE:
        return []
    clusters: dict[str, int] = {}
    for r in own:
        key = _cluster_key(str(r["failure_trace"].get("reason", "")))
        clusters[key] = clusters.get(key, 0) + 1
    ranked = sorted(clusters.items(), key=lambda kv: (-kv[1], kv[0]))
    notes: list[Note] = []
    for key, count in ranked[:MAX_NOTES]:
        text = NOTE_TEXT.get(key, f"failed with reason '{key}'")
        notes.append(Note(model=model, task_class=task_class, reason=key, count=count, of=len(own),
                          window=window, text=f"{count} of your last {len(own)} attempts on {task_class}: {text}"))
    return notes


def render_notes(notes: list[Note]) -> str:
    """Notes as the lines injected into a prompt. Empty string when there are none."""
    if not notes:
        return ""
    lines = [f"Known pitfalls for you on this task class (from {notes[0].of} local runs):"]
    lines += [f"- {n.text}" for n in notes]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="lib_mam", description="Per-model pitfall notes from local telemetry.")
    parser.add_argument("--model", required=True)
    parser.add_argument("--task-class", required=True)
    parser.add_argument("--telemetry-dir", default=None)
    parser.add_argument("--window", type=int, default=DEFAULT_WINDOW)
    args = parser.parse_args(argv)
    notes = mam_notes(args.model, args.task_class, args.telemetry_dir, args.window)
    print(json.dumps({"event": "mam_notes", "model": args.model, "task_class": args.task_class,
                      "count": len(notes), "notes": [n.to_dict() for n in notes]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
