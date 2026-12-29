#!/usr/bin/env python3
"""classify_auto.py — Smart Auto Mode: the cheapest model AND effort expected to pass the oracle.

  1. class       declared by the caller or the spec, else inferred from the spec's opening lines
  2. difficulty  from the class (core/routing-policy.json) or the spec's own `difficulty:`; one step
                 up when the spec has no oracle, because a cheap miss would go unnoticed
  3. arms        every runnable model at every effort, each with an expected pass rate (benchmark
                 profile, then local runs) and a cost per attempt — bin/lib_routing.py
  4. choice      the cheapest arm whose expected pass rate clears the difficulty's floor. When none
                 does, the strongest arm, with clears_floor=false
  5. escalation  the arms to retry on, in order, when the oracle fails

Price used to be left out on purpose, so a symbol rename went to a paid frontier model on a perfect
score in an 8-question smoke suite. The full reasoning and the sources are in docs/routing.md.

Hard filters (kernel/dispatch-policy laws, restated for this path):
  L2  ids whose id_status is dead never enter the chain
  L6  the chain is never empty: no candidate is a typed error (exit 1), never a default
  L8  the fallback chain never repeats an id
  L3  ties break by pass rate, then id, so the ordering is a pure function of inputs
Also out: ids the policy denies, ids the active CLI cannot run, and (from the command line) providers
that bin/usage-hub.py reports as exhausted or rate limited.

Optional tie-break: with --systemone-endpoint, when the two best arms are different models within
TIE_COST_RATIO of each other's cost, bin/oracfit-systemone.py is asked to pick. The endpoint is
supplied by the caller; failures are ignored (the deterministic order stands).

Relay review gate (Milestone 2): a spec under .dispatch/library/quarantine, or a
spec declaring library_source: relay without an approval record for its exact
bytes, is refused before any scoring. Exit 3 with a classify_auto_refused log.

Output: one JSON decision log on stdout.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import lib_routing as routing  # noqa: E402
from lib_local_telemetry import load_index  # noqa: E402
from lib_routing import Arm  # noqa: E402
from lib_spec_library import DispatchRefused, LibraryError, assert_dispatchable  # noqa: E402
from lib_spec_schema import SpecBlueprint, SpecError, load_spec  # noqa: E402

DEAD_ID_STATUSES = frozenset({"FANTASMA", "NAO-ENCONTRADO", "NAO-VERIFICADO"})  # english-ok: registry enum values
LOCAL_TIERS = frozenset({"local", "self-hosted"})
SIZE_PATTERN = re.compile(r"(\d+(?:\.\d+)?)b(?![a-z])")
TIE_COST_RATIO = 1.05
GB_PER_B_PARAMS_Q4 = 0.55
RUNTIME_OVERHEAD_GB = 2.0
FALLBACK_DEPTH = 4
# adapters/<dir> -> key in the registry's cli_hints
HINT_KEYS = {"claude-code": "claude"}
QUOTA_TIMEOUT_S = 15


@dataclass(frozen=True)
class Decision:
    selected_model: str
    effort: str
    task_class: str
    class_source: str
    difficulty: str
    fit_score: float  # expected pass rate of the selected arm
    pass_floor: float
    clears_floor: bool
    est_cost_usd: float | None
    evidence_n: int
    rationale: str
    escalation: list[dict[str, Any]]
    fallback_chain: list[str]
    fallbacks: list[dict[str, Any]]
    spec_id: str
    cold_start: bool
    tie_break: str
    excluded: dict[str, str] = field(default_factory=dict)


class NoCandidateError(RuntimeError):
    """L6: no eligible model — a typed failure, never a silent default."""


# ---------------------------------------------------------------- eligibility

def model_size_b(model_id: str) -> float:
    match = SIZE_PATTERN.search(model_id.lower())
    return float(match.group(1)) if match else 0.0


def fits_hardware(entry: dict[str, Any], spec: SpecBlueprint) -> bool:
    tier = str(entry.get("tier", ""))
    if tier not in LOCAL_TIERS:
        return spec.hardware_budget.allow_remote
    size = model_size_b(str(entry.get("id", "")))
    if size <= 0:
        return True
    needed_gb = size * GB_PER_B_PARAMS_Q4 + RUNTIME_OVERHEAD_GB
    return needed_gb <= max(spec.hardware_budget.vram_gb, spec.hardware_budget.ram_gb)


def runs_on(entry: dict[str, Any], cli: str | None) -> bool:
    """A model without a hint for the CLI makes its runner exit 3 (core/runner-contract.md)."""
    if "cli_hints" not in entry:
        return True
    hints = entry.get("cli_hints") or {}
    return bool(hints.get(HINT_KEYS.get(cli, cli)) if cli else hints)


def exclusion_reason(entry: dict[str, Any], spec: SpecBlueprint, cli: str | None,
                     blocked: Mapping[str, str]) -> str | None:
    if entry.get("id_status") in DEAD_ID_STATUSES:
        return "dead id"
    if entry["id"] in blocked:
        return blocked[entry["id"]]
    if not runs_on(entry, cli):
        return f"no cli hint for {cli}" if cli else "no cli hint"
    if not fits_hardware(entry, spec):
        return "outside the hardware budget"
    return None


def collect_arms(registry: dict[str, Any], spec: SpecBlueprint, difficulty: str, index: dict[str, Any],
                 policy: dict[str, Any], cli: str | None, blocked: Mapping[str, str],
                 effort_supported: bool) -> tuple[list[Arm], dict[str, str]]:
    arms: list[Arm] = []
    excluded: dict[str, str] = {}
    seen: set[str] = set()
    for entry in registry.get("models", []):
        if not isinstance(entry, dict) or not entry.get("id") or entry["id"] in seen:
            continue
        seen.add(entry["id"])
        reason = exclusion_reason(entry, spec, cli, blocked)
        if reason:
            excluded[str(entry["id"])] = reason
            continue
        arms.extend(routing.build_arms(entry, spec.task_class, difficulty, index, policy, effort_supported))
    if not arms:
        raise NoCandidateError(f"no eligible model for task_class={spec.task_class}")
    return arms, excluded


# ---------------------------------------------------------------- class and difficulty

def resolve_class(spec: SpecBlueprint, text: str = "") -> tuple[SpecBlueprint, str]:
    if spec.class_declared:
        return spec, "declared"
    task_class, evidence = routing.infer_task_class(text or spec.id.replace("-", " "))
    return replace(spec, task_class=task_class), evidence


def resolve_difficulty(spec: SpecBlueprint, policy: dict[str, Any]) -> tuple[str, str]:
    if spec.difficulty:
        return spec.difficulty, "set by the spec"
    base = policy["task_class_difficulty"].get(spec.task_class, "normal")
    if spec.oracle.command or spec.oracle.hidden_dir:
        return base, f"{spec.task_class} is {base}"
    raised = routing.harder(base)
    return raised, f"{spec.task_class} is {base}, raised to {raised} because no oracle would catch a miss"


# ---------------------------------------------------------------- tie-break

def ask_systemone(endpoint: str, spec: SpecBlueprint, top: list[Arm]) -> str | None:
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


def apply_tie_break(ranked: list[Arm], floor: float, spec: SpecBlueprint,
                    endpoint: str | None) -> tuple[list[Arm], str]:
    if not endpoint or len(ranked) < 2:
        return ranked, "none"
    first, second = ranked[:2]
    comparable = second.expected_pass >= floor and first.model != second.model
    if not comparable or second.cost_key > first.cost_key * TIE_COST_RATIO:
        return ranked, "none"
    pick = ask_systemone(endpoint, spec, ranked[:2])
    if pick is None or pick == first.model:
        return ranked, "systemone_kept" if pick else "systemone_unavailable"
    return [second, first, *ranked[2:]], "systemone_swapped"


# ---------------------------------------------------------------- decision

def arm_label(arm: Arm) -> str:
    return f"{arm.model} ({arm.effort})" if arm.effort else arm.model


def arm_row(arm: Arm) -> dict[str, Any]:
    return {"model": arm.model, "effort": arm.effort, "expected_pass": round(arm.expected_pass, 3),
            "cost_usd": arm.cost_usd}


def build_rationale(top: Arm, floor: float, why_difficulty: str, spec: SpecBlueprint) -> str:
    if top.runs:
        basis = f"empirical win rate {top.wins}/{top.runs} on {spec.task_class}, smoothed toward prior {top.prior:.2f}"
    else:
        basis = f"cold start, {top.basis} prior {top.prior:.2f}"
    cost = "unknown cost" if top.cost_usd is None else ("no per-token cost" if top.cost_usd == 0
                                                        else f"about US${top.cost_usd:.2f} per attempt")
    verdict = (f"cheapest arm above the {floor:.0%} floor" if top.expected_pass >= floor
               else f"no arm clears the {floor:.0%} floor, so the strongest one")
    return f"{arm_label(top)}: {verdict}; expected pass {top.expected_pass:.0%} ({basis}); {cost}; {why_difficulty}"


def decide(spec: SpecBlueprint, registry: dict[str, Any], index: dict[str, Any],
           systemone_endpoint: str | None = None, *, policy: dict[str, Any] | None = None,
           cli: str | None = None, blocked: Mapping[str, str] | None = None,
           effort_supported: bool = True, class_source: str = "declared") -> Decision:
    policy = policy or routing.load_policy()
    blocked = {**routing.denied(policy), **(blocked or {})}
    difficulty, why = resolve_difficulty(spec, policy)
    floor = float(policy["difficulty"][difficulty]["floor"])
    arms, excluded = collect_arms(registry, spec, difficulty, index, policy, cli, blocked, effort_supported)
    ranked, tie = apply_tie_break(routing.rank(arms, floor), floor, spec, systemone_endpoint)
    top = ranked[0]
    fallbacks = routing.one_per_model(ranked[1:], top.model, FALLBACK_DEPTH)
    return Decision(
        selected_model=top.model,
        effort=top.effort,
        task_class=spec.task_class,
        class_source=class_source,
        difficulty=difficulty,
        fit_score=top.expected_pass,
        pass_floor=floor,
        clears_floor=top.expected_pass >= floor,
        est_cost_usd=top.cost_usd,
        evidence_n=top.runs,
        rationale=build_rationale(top, floor, why, spec),
        escalation=[arm_row(a) for a in routing.escalation_ladder(top, arms, policy)],
        fallback_chain=[a.model for a in fallbacks],
        fallbacks=[arm_row(a) for a in fallbacks],
        spec_id=spec.id,
        cold_start=all(a.runs == 0 for a in arms),
        tie_break=tie,
        excluded=excluded,
    )


# ---------------------------------------------------------------- environment (CLI only)

def active_cli(explicit: str | None) -> str | None:
    """--cli, else the adapter DISPATCH_RUNNER points at. The stub runner takes any model."""
    if explicit:
        return None if explicit == "any" else explicit
    match = re.search(r"adapters/([^/]+)/runner\.sh$", os.environ.get("DISPATCH_RUNNER", ""))
    return match.group(1) if match and match.group(1) != "stub" else None


def cli_takes_effort(cli: str | None) -> bool:
    if cli is None:
        return True
    capabilities = SCRIPT_DIR.parent / "adapters" / cli / "capabilities.env"
    return capabilities.is_file() and "EFFORT=1" in capabilities.read_text(encoding="utf-8").split()


def provider_of(entry: dict[str, Any], cli: str | None) -> str:
    """The provider id bin/usage-hub.py tracks: the opencode prefix, or the CLI's own subscription."""
    hints = entry.get("cli_hints") or {}
    if hints.get("claude") and cli in (None, "claude-code"):
        return "claude"
    hint = str(hints.get("opencode") or "")
    return hint.split("/", 1)[0] if "/" in hint else str(entry.get("provider") or "")


def quota_blocked(registry: dict[str, Any], cli: str | None) -> dict[str, str]:
    """Models whose provider has no quota now. Fail-open, like usage-hub itself: no sensor, no veto."""
    if os.environ.get("ORACFIT_QUOTA_GATE", "1") == "0":
        return {}
    providers: dict[str, list[str]] = {}
    for entry in registry.get("models", []):
        if isinstance(entry, dict) and entry.get("id") and runs_on(entry, cli):
            providers.setdefault(provider_of(entry, cli), []).append(entry["id"])
    blocked: dict[str, str] = {}
    for provider, models in providers.items():
        if not provider:
            continue
        cmd = [sys.executable, str(SCRIPT_DIR / "usage-hub.py"), "recommend", "--provider", provider, "--json"]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=QUOTA_TIMEOUT_S)
            action = json.loads(result.stdout).get("action")
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, AttributeError):
            continue
        if action in ("wait", "exhausted"):
            blocked.update({model: f"quota: {provider} says {action}" for model in models})
    return blocked


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="classify_auto",
                                     description="Pick the cheapest model and effort expected to pass a spec's oracle.")
    parser.add_argument("--spec", required=True, help="spec file (.json, .yaml, .yml or legacy .md)")
    parser.add_argument("--registry", default=os.environ.get("MODEL_REGISTRY") or str(SCRIPT_DIR.parent / "model-registry.json"))
    parser.add_argument("--policy", default=None, help="routing policy (default core/routing-policy.json)")
    parser.add_argument("--cli", default=None,
                        help="adapter that will run it (claude-code, opencode, ...); default: from DISPATCH_RUNNER; 'any' = no filter")
    parser.add_argument("--telemetry-dir", default=None, help="local telemetry dir (default .dispatch/telemetry)")
    parser.add_argument("--task-class", default=None, help="override the spec task_class")
    parser.add_argument("--class-only", action="store_true", help="print just the task class and exit")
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
            spec = replace(spec, task_class=args.task_class, class_declared=True)
        spec, class_source = resolve_class(spec, Path(args.spec).read_text(encoding="utf-8"))
        if args.class_only:
            print(spec.task_class)
            return 0
        registry = json.loads(Path(args.registry).read_text(encoding="utf-8"))
        cli = active_cli(args.cli)
        decision = decide(spec, registry, load_index(args.telemetry_dir), args.systemone_endpoint,
                          policy=routing.load_policy(args.policy), cli=cli, blocked=quota_blocked(registry, cli),
                          effort_supported=cli_takes_effort(cli), class_source=class_source)
    except DispatchRefused as exc:
        print(json.dumps({"event": "classify_auto_refused", "reason": exc.reason, "error": str(exc),
                          "spec_id": spec.id if spec else "", "spec_path": str(args.spec)}, sort_keys=True))
        return 3
    except (SpecError, NoCandidateError, LibraryError, routing.PolicyError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"event": "classify_auto_error", "error": str(exc)}, sort_keys=True))
        return 1
    print(json.dumps({"event": "classify_auto_decision", **asdict(decision)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
