#!/usr/bin/env python3
"""classify_auto.py — Smart Auto Mode: route a spec by empirical task-to-model fit.

Score per candidate model (deterministic, no price-tag term):

  prior    = registry measured.suite_accuracy, else accuracy, else 0.5
  fit      = (wins + 0.5*salvage_picks + K*prior) / (runs + K)   # Bayesian smoothing
  + STRATEGIC_BONUS when the task class is strategic and the model is frontier

With no local evidence (cold start) fit collapses to the registry prior; with
evidence a lean local model beats a frontier flagship whenever its observed
win rate is higher. Frontier models only get a head start on strategic
planning / decomposition classes.

Hard filters (kernel/dispatch-policy laws, restated for this path):
  L2  ids whose id_status is dead never enter the chain
  L6  the chain is never empty: no candidate is a typed error (exit 1), never a default
  L8  the chain never repeats an id
  L3  ties break by id ascending, so the ordering is a pure function of inputs

Optional tie-break: with --systemone-endpoint, when the top two scores are
within TIE_EPSILON, bin/oracfit-systemone.py is asked to pick. The endpoint is
supplied by the caller; failures are ignored (the deterministic order stands).

Relay review gate (Milestone 2): a spec under .dispatch/library/quarantine, or a
spec declaring library_source: relay without an approval record for its exact
bytes, is refused before any scoring. Exit 3 with a classify_auto_refused log.

Output: one JSON decision log on stdout.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lib_local_telemetry import load_index  # noqa: E402
from lib_spec_library import DispatchRefused, LibraryError, assert_dispatchable  # noqa: E402
from lib_spec_schema import SpecBlueprint, SpecError, load_spec  # noqa: E402

DEAD_ID_STATUSES = frozenset({"FANTASMA", "NAO-ENCONTRADO", "NAO-VERIFICADO"})  # english-ok: registry enum values
LOCAL_TIERS = frozenset({"local", "self-hosted"})
STRATEGIC_CLASSES = frozenset({"ARCH", "PLANNING", "DECOMPOSITION"})
FRONTIER_TIERS = frozenset({"paid", "token-plan"})
FRONTIER_PATTERN = re.compile(r"opus|fable|sonnet|gpt-[56]|astra|luna|grok|-max\b|-pro\b")
SIZE_PATTERN = re.compile(r"(\d+(?:\.\d+)?)b(?![a-z])")
PRIOR_STRENGTH = 2.0
DEFAULT_PRIOR = 0.5
STRATEGIC_BONUS = 0.15
TIE_EPSILON = 0.02
GB_PER_B_PARAMS_Q4 = 0.55
RUNTIME_OVERHEAD_GB = 2.0
FALLBACK_DEPTH = 4


@dataclass(frozen=True)
class Candidate:
    model: str
    tier: str
    frontier: bool
    size_b: float
    prior: float
    runs: int
    wins: int
    salvage_picks: int
    fit_score: float


@dataclass(frozen=True)
class Decision:
    selected_model: str
    task_class: str
    fit_score: float
    evidence_n: int
    rationale: str
    fallback_chain: list[str]
    spec_id: str
    cold_start: bool
    tie_break: str


class NoCandidateError(RuntimeError):
    """L6: no eligible model — a typed failure, never a silent default."""


# ---------------------------------------------------------------- features

def model_size_b(model_id: str) -> float:
    match = SIZE_PATTERN.search(model_id.lower())
    return float(match.group(1)) if match else 0.0


def is_frontier(entry: dict[str, Any]) -> bool:
    return entry.get("tier") in FRONTIER_TIERS and bool(FRONTIER_PATTERN.search(str(entry.get("id", "")).lower()))


def registry_prior(entry: dict[str, Any]) -> float:
    measured = entry.get("measured") or {}
    for value in (measured.get("suite_accuracy"), entry.get("accuracy")):
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1:
            return float(value)
    return DEFAULT_PRIOR


def fits_hardware(entry: dict[str, Any], spec: SpecBlueprint) -> bool:
    tier = str(entry.get("tier", ""))
    if tier not in LOCAL_TIERS:
        return spec.hardware_budget.allow_remote
    size = model_size_b(str(entry.get("id", "")))
    if size <= 0:
        return True
    needed_gb = size * GB_PER_B_PARAMS_Q4 + RUNTIME_OVERHEAD_GB
    return needed_gb <= max(spec.hardware_budget.vram_gb, spec.hardware_budget.ram_gb)


def is_eligible(entry: dict[str, Any], spec: SpecBlueprint) -> bool:
    if not entry.get("id") or entry.get("id_status") in DEAD_ID_STATUSES:
        return False
    return fits_hardware(entry, spec)


# ---------------------------------------------------------------- scoring

def score_entry(entry: dict[str, Any], spec: SpecBlueprint, index: dict[str, Any]) -> Candidate:
    model = str(entry["id"])
    agg = index.get(f"{spec.task_class}|{model}") or {}
    runs = int(agg.get("runs", 0))
    wins = int(agg.get("wins", 0))
    salvage = int(agg.get("salvage_picks", 0))
    prior = registry_prior(entry)
    effective_wins = min(float(runs), wins + 0.5 * salvage)
    fit = (effective_wins + PRIOR_STRENGTH * prior) / (runs + PRIOR_STRENGTH)
    frontier = is_frontier(entry)
    if frontier and spec.task_class in STRATEGIC_CLASSES:
        fit += STRATEGIC_BONUS
    return Candidate(model=model, tier=str(entry.get("tier", "")), frontier=frontier,
                     size_b=model_size_b(model), prior=prior, runs=runs, wins=wins,
                     salvage_picks=salvage, fit_score=round(fit, 6))


def rank_candidates(registry: dict[str, Any], spec: SpecBlueprint, index: dict[str, Any]) -> list[Candidate]:
    seen: set[str] = set()
    ranked: list[Candidate] = []
    for entry in registry.get("models", []):
        if not isinstance(entry, dict) or not is_eligible(entry, spec):
            continue
        if entry["id"] in seen:
            continue
        seen.add(entry["id"])
        ranked.append(score_entry(entry, spec, index))
    ranked.sort(key=lambda c: (-c.fit_score, c.model))
    if not ranked:
        raise NoCandidateError(f"no eligible model for task_class={spec.task_class}")
    return ranked


# ---------------------------------------------------------------- tie-break

def ask_systemone(endpoint: str, spec: SpecBlueprint, top: list[Candidate]) -> str | None:
    options = [c.model for c in top]
    questions = {"questions": {"tiebreak": {"type": "choice", "options": options,
                                             "prompt": f"Best model for task_class {spec.task_class}?"}}}
    state = {"task_class": spec.task_class, "candidates": [asdict(c) for c in top]}
    with tempfile.TemporaryDirectory() as tmp:
        qpath, spath, opath = (Path(tmp) / n for n in ("q.json", "s.json", "o.json"))
        qpath.write_text(json.dumps(questions), encoding="utf-8")
        spath.write_text(json.dumps(state), encoding="utf-8")
        cmd = [sys.executable, str(SCRIPT_DIR / "oracfit-systemone.py"), "ask", "--endpoint", endpoint,
               "--questions", str(qpath), "--state", str(spath), "--out", str(opath), "--timeout", "10"]
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if result.returncode != 0 or not opath.is_file():
            return None
        answer = json.loads(opath.read_text(encoding="utf-8")).get("answers", {}).get("tiebreak")
    value = answer.get("value") if isinstance(answer, dict) else answer
    return value if value in options else None


def apply_tie_break(ranked: list[Candidate], spec: SpecBlueprint, endpoint: str | None) -> tuple[list[Candidate], str]:
    if not endpoint or len(ranked) < 2:
        return ranked, "none"
    if ranked[0].fit_score - ranked[1].fit_score > TIE_EPSILON:
        return ranked, "none"
    pick = ask_systemone(endpoint, spec, ranked[:2])
    if pick is None or pick == ranked[0].model:
        return ranked, "systemone_kept" if pick else "systemone_unavailable"
    return [ranked[1], ranked[0], *ranked[2:]], "systemone_swapped"


# ---------------------------------------------------------------- decision

def build_rationale(top: Candidate, spec: SpecBlueprint) -> str:
    if top.runs == 0:
        basis = f"cold start: registry prior {top.prior:.2f} (smoothing K={PRIOR_STRENGTH:g})"
    else:
        basis = f"empirical win rate {top.wins}/{top.runs} on {spec.task_class}, smoothed toward prior {top.prior:.2f}"
    kind = "frontier" if top.frontier else ("local" if top.tier in LOCAL_TIERS else top.tier)
    bonus = " + strategic frontier bonus" if top.frontier and spec.task_class in STRATEGIC_CLASSES else ""
    return f"{kind} model; {basis}{bonus}"


def decide(spec: SpecBlueprint, registry: dict[str, Any], index: dict[str, Any],
           systemone_endpoint: str | None = None) -> Decision:
    ranked = rank_candidates(registry, spec, index)
    ranked, tie = apply_tie_break(ranked, spec, systemone_endpoint)
    top = ranked[0]
    return Decision(
        selected_model=top.model,
        task_class=spec.task_class,
        fit_score=top.fit_score,
        evidence_n=top.runs,
        rationale=build_rationale(top, spec),
        fallback_chain=[c.model for c in ranked[1:1 + FALLBACK_DEPTH]],
        spec_id=spec.id,
        cold_start=all(c.runs == 0 for c in ranked),
        tie_break=tie,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="classify_auto", description="Route a spec by empirical task-to-model fit.")
    parser.add_argument("--spec", required=True, help="spec file (.json, .yaml, .yml or legacy .md)")
    parser.add_argument("--registry", default=str(SCRIPT_DIR.parent / "model-registry.json"))
    parser.add_argument("--telemetry-dir", default=None, help="local telemetry dir (default .dispatch/telemetry)")
    parser.add_argument("--task-class", default=None, help="override the spec task_class")
    parser.add_argument("--systemone-endpoint", default=None, help="optional /v1/systemone URL for tie-breaks")
    parser.add_argument("--library-dir", default=None,
                        help="spec library root for the relay review gate (default <repo>/.dispatch/library)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    spec: SpecBlueprint | None = None
    try:
        spec = load_spec(args.spec)
        assert_dispatchable(Path(args.spec), spec, args.library_dir)
        if args.task_class:
            spec = SpecBlueprint(**{**spec.__dict__, "task_class": args.task_class})
        registry = json.loads(Path(args.registry).read_text(encoding="utf-8"))
        decision = decide(spec, registry, load_index(args.telemetry_dir), args.systemone_endpoint)
    except DispatchRefused as exc:
        print(json.dumps({"event": "classify_auto_refused", "reason": exc.reason, "error": str(exc),
                          "spec_id": spec.id if spec else "", "spec_path": str(args.spec)}, sort_keys=True))
        return 3
    except (SpecError, NoCandidateError, LibraryError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"event": "classify_auto_error", "error": str(exc)}, sort_keys=True))
        return 1
    print(json.dumps({"event": "classify_auto_decision", **asdict(decision)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
