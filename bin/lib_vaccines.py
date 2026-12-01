#!/usr/bin/env python3
"""lib_vaccines.py — failure-trace collector and vaccine registry (Milestone 3, path 3).

What a "vaccine" is here: a REVIEWED corrective instruction, or a DECLARED adapter.
Nothing in this module trains, modifies or downloads a weight. It reads local
telemetry, proposes candidates, and validates a registry a human edits by hand.

Two files under .dispatch/vaccines/:

  candidates.jsonl  written by collect(). One line per proposed candidate:
                    {id, task_class, pattern, evidence_n, models, status: "candidate"}.
                    A candidate is a PROPOSAL: nothing reads it at compose time.
  registry.json     written by a human. A list of entries with a `kind`:
                      prompt   {id, task_class, kind: "prompt", instruction, models?}
                               a corrective instruction the composer injects.
                      adapter  {id, task_class, kind: "adapter", path, runner_flag, models?}
                               a LoRA/adapter file handed to a LOCAL runner through
                               the composer's runner_args, e.g. runner_flag "--lora {path}".
                    The registry is validated before use (validate_registry): ids unique,
                    task_class known, adapter path present on disk, runner_flag contains {path}.

CLI (bin/compose.sh exposes collect/validate; this file is also runnable):
  collect   [--telemetry-dir D] [--vaccines-dir D] [--min-evidence N]
  validate  [--vaccines-dir D]
  promote   --candidate ID --kind prompt|adapter [--instruction TEXT] [--path FILE] [--runner-flag T]
            writes the candidate into registry.json (still a human action: you run it).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lib_local_telemetry import read_runs  # noqa: E402
from lib_mam import is_infra_reason, reason_prefix  # noqa: E402
from lib_spec_schema import TASK_CLASSES  # noqa: E402

DEFAULT_VACCINES_DIR = Path(".dispatch") / "vaccines"
CANDIDATES_FILE = "candidates.jsonl"
REGISTRY_FILE = "registry.json"
KINDS = ("prompt", "adapter")
CANDIDATE = "candidate"
MIN_EVIDENCE = 2
ID_OK = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")


class VaccineError(RuntimeError):
    """Typed vaccine failure: bad registry entry, unknown candidate, invalid request."""


@dataclass(frozen=True)
class Candidate:
    id: str
    task_class: str
    pattern: str          # the reason cluster, e.g. search_matched_0_times
    evidence_n: int       # runs with this failure in telemetry
    models: list[str]     # models that showed it, sorted
    status: str = CANDIDATE

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------- collecting

def _candidate_id(task_class: str, pattern: str) -> str:
    return f"vac-{task_class.lower()}-{re.sub(r'[^a-z0-9]+', '-', pattern.lower()).strip('-')}"


def collect(telemetry_dir: str | Path | None = None, vaccines_dir: str | Path | None = None,
            min_evidence: int = MIN_EVIDENCE) -> list[Candidate]:
    """Scan telemetry failure traces and propose vaccine candidates.

    Infrastructure failures are skipped (the model is not at fault); only reasons about the
    model's own output become candidates. Each (task_class, pattern) is one candidate.
    """
    clusters: dict[tuple[str, str], dict[str, Any]] = {}
    for run in read_runs(telemetry_dir):
        if run.get("oracle_pass", False) or not isinstance(run.get("failure_trace"), dict):
            continue
        reason = str(run["failure_trace"].get("reason", ""))
        if is_infra_reason(reason):
            continue
        task_class = str(run.get("task_class", ""))
        if task_class not in TASK_CLASSES:
            continue
        key = (task_class, reason_prefix(reason))
        bucket = clusters.setdefault(key, {"evidence_n": 0, "models": set()})
        bucket["evidence_n"] += 1
        bucket["models"].add(str(run.get("model", "")))
    candidates = [Candidate(id=_candidate_id(task_class, pattern), task_class=task_class, pattern=pattern,
                            evidence_n=b["evidence_n"], models=sorted(b["models"]))
                  for (task_class, pattern), b in clusters.items() if b["evidence_n"] >= min_evidence]
    candidates.sort(key=lambda c: (-c.evidence_n, c.id))
    write_candidates(candidates, vaccines_dir)
    return candidates


def write_candidates(candidates: list[Candidate], vaccines_dir: str | Path | None = None) -> Path:
    path = candidates_path(vaccines_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(json.dumps(c.to_dict(), sort_keys=True) + "\n" for c in candidates)
    path.write_text(body, encoding="utf-8")
    return path


def read_candidates(vaccines_dir: str | Path | None = None) -> list[dict[str, Any]]:
    path = candidates_path(vaccines_dir)
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


# ---------------------------------------------------------------- paths

def vaccines_root(override: str | Path | None = None) -> Path:
    return Path(override) if override else DEFAULT_VACCINES_DIR


def candidates_path(vaccines_dir: str | Path | None = None) -> Path:
    return vaccines_root(vaccines_dir) / CANDIDATES_FILE


def registry_path(vaccines_dir: str | Path | None = None) -> Path:
    return vaccines_root(vaccines_dir) / REGISTRY_FILE


# ---------------------------------------------------------------- registry

def _entry_error(entry: dict[str, Any], what: str) -> str:
    return f"registry entry {entry.get('id', '?')!r}: {what}"


def _validate_entry(entry: Any) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise VaccineError(f"registry entry must be an object, got {type(entry).__name__}")
    entry_id = entry.get("id")
    if not isinstance(entry_id, str) or not ID_OK.match(entry_id):
        raise VaccineError(_entry_error(entry, "id must match [a-z0-9][a-z0-9._-]"))
    if entry.get("task_class") not in TASK_CLASSES:
        raise VaccineError(_entry_error(entry, f"task_class must be one of {TASK_CLASSES}"))
    kind = entry.get("kind")
    if kind not in KINDS:
        raise VaccineError(_entry_error(entry, f"kind must be one of {KINDS}"))
    models = entry.get("models", [])
    if not isinstance(models, list) or not all(isinstance(m, str) for m in models):
        raise VaccineError(_entry_error(entry, "models must be a list of strings"))
    if kind == "prompt":
        instruction = entry.get("instruction")
        if not isinstance(instruction, str) or not instruction.strip():
            raise VaccineError(_entry_error(entry, "a prompt vaccine needs a non-empty instruction"))
        return entry
    path = entry.get("path")
    if not isinstance(path, str) or not path.strip():
        raise VaccineError(_entry_error(entry, "an adapter vaccine needs a path"))
    if not Path(path).is_file():
        raise VaccineError(_entry_error(entry, f"adapter file not found: {path}"))
    flag = entry.get("runner_flag")
    if not isinstance(flag, str) or "{path}" not in flag:
        raise VaccineError(_entry_error(entry, "runner_flag must be a template containing {path}"))
    return entry


def validate_registry(data: Any) -> list[dict[str, Any]]:
    """Validate the registry content; returns the entries. Raises VaccineError on any problem.

    Validated: top-level list, every entry shape, adapter file exists, runner_flag template,
    unique ids, known task_class. The registry is only ever trusted after this passes.
    """
    if not isinstance(data, list):
        raise VaccineError("registry.json must hold a JSON list of entries")
    entries = [_validate_entry(entry) for entry in data]
    seen: dict[str, int] = {}
    for entry in entries:
        if entry["id"] in seen:
            raise VaccineError(f"duplicate vaccine id '{entry['id']}'")
        seen[entry["id"]] = 1
    return entries


def load_registry(vaccines_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """The validated registry. A missing file is an empty registry (cold start), never an error."""
    path = registry_path(vaccines_dir)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise VaccineError(f"registry.json is not valid JSON: {exc}") from exc
    return validate_registry(data)


def matching(vaccines: list[dict[str, Any]], task_class: str, model: str) -> list[dict[str, Any]]:
    """Vaccines for this task class and this model (an entry without `models` applies to every model)."""
    return [v for v in vaccines
            if v.get("task_class") == task_class
            and (not v.get("models") or model in v["models"])]


# ---------------------------------------------------------------- promote

def promote(candidate_id: str, kind: str, vaccines_dir: str | Path | None = None, instruction: str = "",
             path: str = "", runner_flag: str = "--lora {path}") -> dict[str, Any]:
    """Move a candidate into the registry with a kind. The human runs this and chooses the kind.

    The entry is validated with the same rules as the whole registry BEFORE anything is written.
    """
    if kind not in KINDS:
        raise VaccineError(f"kind must be one of {KINDS}")
    candidate = next((c for c in read_candidates(vaccines_dir) if c.get("id") == candidate_id), None)
    if candidate is None:
        raise VaccineError(f"unknown candidate: {candidate_id}")
    entry: dict[str, Any] = {"id": candidate["id"], "task_class": candidate["task_class"], "kind": kind,
                             "models": candidate.get("models", []), "pattern": candidate.get("pattern", "")}
    if kind == "prompt":
        entry["instruction"] = instruction.strip()
    else:
        entry["path"], entry["runner_flag"] = path.strip(), runner_flag.strip()
    registry = load_registry(vaccines_dir)
    validate_registry([*registry, entry])  # duplicate id, missing file, bad template: refuse before writing
    registry.append(entry)
    _write_registry(registry, vaccines_dir)
    return entry


def _write_registry(registry: list[dict[str, Any]], vaccines_dir: str | Path | None = None) -> Path:
    target = registry_path(vaccines_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(registry, sort_keys=True, indent=1) + "\n", encoding="utf-8")
    tmp.replace(target)
    return target


# ---------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lib_vaccines", description="Failure-trace collector and vaccine registry.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("collect", "validate", "promote"):
        p = sub.add_parser(name)
        p.add_argument("--vaccines-dir", default=None)
        if name == "collect":
            p.add_argument("--telemetry-dir", default=None)
            p.add_argument("--min-evidence", type=int, default=MIN_EVIDENCE)
        if name == "promote":
            p.add_argument("--candidate", required=True)
            p.add_argument("--kind", required=True, choices=KINDS)
            p.add_argument("--instruction", default="")
            p.add_argument("--path", default="")
            p.add_argument("--runner-flag", default="--lora {path}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "collect":
            candidates = collect(args.telemetry_dir, args.vaccines_dir, args.min_evidence)
            out = {"event": "vaccine_candidates", "count": len(candidates),
                   "candidates": [c.to_dict() for c in candidates], "file": str(candidates_path(args.vaccines_dir))}
        elif args.cmd == "validate":
            entries = load_registry(args.vaccines_dir)
            out = {"event": "vaccine_registry_valid", "count": len(entries), "ids": [e["id"] for e in entries]}
        else:
            entry = promote(args.candidate, args.kind, args.vaccines_dir, args.instruction, args.path, args.runner_flag)
            out = {"event": "vaccine_promoted", **entry}
    except (VaccineError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"event": "vaccine_error", "command": args.cmd, "error_type": type(exc).__name__,
                          "error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
