#!/usr/bin/env python3
"""lib_routing.py — what the classify phase needs to pick a model AND an effort.

The unit of choice is an arm: one model at one effort level. For an arm this module answers two
questions, for a task of a given difficulty:

  expected_pass   how often would it clear the oracle?
  cost_usd        what does one attempt cost? Ranking adds a small price for waiting (output tokens)

expected_pass comes from one ability per arm on a logit scale (the Rasch model):

  ability  = logit(benchmark pass rate)                       core/routing-policy.json, profiles
  prior    = sigmoid(ability + difficulty offset)             the offsets are calibrated there too
  expected = (wins + 0.5*salvage + K*prior) / (runs + K)      local runs take over as they pile up

A model without a benchmark profile gets the Wilson lower bound of its registry suite, read as an
easy-task score: 8/8 on a smoke suite is not proof, so it is worth 68% and stays below the floor
until local runs say otherwise.

Everything here is a pure function of its inputs: no network, no clock, no model call.
Reasoning, sources and limits: docs/routing.md.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
POLICY_PATH = ROOT / "core" / "routing-policy.json"
DIFFICULTIES = ("easy", "normal", "hard", "frontier")
FREE_TIERS = frozenset({"free", "local", "self-hosted"})
DEFAULT_SUITE_N = 8
UNMEASURED_SUITE = 0.5
Z95 = 1.96
FALLBACK_CLASS = "CODE"
CLASS_TEXT_LIMIT = 300
TITLE = re.compile(r"^#\s+(.+)$", re.MULTILINE)


class PolicyError(ValueError):
    """The routing policy is unreadable or incomplete. Never silently defaulted."""


@dataclass(frozen=True)
class Arm:
    model: str
    effort: str
    tier: str
    prior: float
    runs: int
    wins: int
    expected_pass: float
    cost_usd: float | None
    basis: str  # where the prior comes from: benchmark, suite or unmeasured
    wait_usd: float = 0.0

    @property
    def cost_key(self) -> float:
        return math.inf if self.cost_usd is None else self.cost_usd + self.wait_usd


# ---------------------------------------------------------------- math

def logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def wilson_lower(rate: float, n: int) -> float:
    if n <= 0:
        return 0.0
    z2 = Z95 * Z95
    centre = rate + z2 / (2 * n)
    margin = Z95 * math.sqrt((rate * (1 - rate) + z2 / (4 * n)) / n)
    return max(0.0, (centre - margin) / (1 + z2 / n))


# ---------------------------------------------------------------- policy

def load_policy(path: str | Path | None = None) -> dict[str, Any]:
    source = Path(path) if path else POLICY_PATH
    try:
        policy = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PolicyError(f"routing policy unreadable: {source.name}: {exc}") from exc
    missing = [d for d in DIFFICULTIES if d not in policy.get("difficulty", {})]
    if missing:
        raise PolicyError(f"routing policy lacks difficulty rows: {missing}")
    for model, profile in policy.get("profiles", {}).items():
        if profile.get("default_effort") not in profile.get("efforts", {}):
            raise PolicyError(f"profile {model}: default_effort is not one of its efforts")
    return policy


def denied(policy: dict[str, Any]) -> dict[str, str]:
    return {row["id"]: row.get("reason", "denied by policy") for row in policy.get("deny", [])}


def harder(difficulty: str) -> str:
    return DIFFICULTIES[min(DIFFICULTIES.index(difficulty) + 1, len(DIFFICULTIES) - 1)]


# ---------------------------------------------------------------- task class

# english-ok-begin: specs are also written in Portuguese and must be classified the same way
CLASS_SIGNALS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ARCH", re.compile(
        r"\b(architecture|design decision|security|vulnerab\w*|exploit|cryptograph\w*|threat model|"
        r"data migration|race condition|arquitetura|seguran[cç]a|vulnerabilidade|migra[cç][aã]o de dados|"
        r"condi[cç][aã]o de corrida)\b", re.IGNORECASE)),
    ("BUGFIX", re.compile(
        r"\b(fix(es|ed)?|bugs?|bugfix|regression|crash(es|ed)?|broken|root cause|flaky|"
        r"conserta\w*|corrig\w+|corre[cç][aã]o|regress[aã]o|quebr(a|ou|ado)|causa raiz)\b", re.IGNORECASE)),
    ("CODE", re.compile(
        r"\b(implement\w*|add(s|ed)?|create\w*|build|endpoint|feature|refactor\w*|tests?|"
        r"implementa\w*|adiciona\w*|cria\w*|funcionalidade|refator\w*|testes?)\b", re.IGNORECASE)),
    ("MECANICO_TRANSFORM", re.compile(
        r"\b(renam(e|es|ed|ing)|find and replace|search and replace|typos?|bump version|reformat|debrand|"
        r"renome\w*|troca(r)? (o |de )?nome|substitui\w*|formata\w*)\b", re.IGNORECASE)),
)
# english-ok-end


def infer_task_class(text: str) -> tuple[str, str]:
    """(class, evidence) from a spec's title, or its opening when it has none.

    Hardest signal wins; no signal means ordinary code. The body is left out on purpose: specs mention
    tests, bugs and security for a hundred reasons that say nothing about the task.
    """
    title = TITLE.search(text)
    opening = title.group(1) if title else text[:CLASS_TEXT_LIMIT]
    for task_class, pattern in CLASS_SIGNALS:
        match = pattern.search(opening)
        if match and task_class == "CODE" and CLASS_SIGNALS[-1][1].search(opening):
            continue  # "rename X and update its tests" is still a rename
        if match:
            return task_class, f"inferred from '{match.group(0).lower()}'"
    return FALLBACK_CLASS, "no signal in the spec, treated as ordinary code"


# ---------------------------------------------------------------- arms

def _easy_scale_ability(entry: dict[str, Any], policy: dict[str, Any]) -> tuple[float, str]:
    measured = entry.get("measured") or {}
    for value, n in ((measured.get("suite_accuracy"), measured.get("suite_n")), (entry.get("accuracy"), None)):
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1:
            size = n if isinstance(n, int) and n > 0 else DEFAULT_SUITE_N
            return logit(wilson_lower(float(value), size)) - policy["difficulty"]["easy"]["offset"], "suite"
    return logit(UNMEASURED_SUITE) - policy["difficulty"]["easy"]["offset"], "unmeasured"


def _evidence(index: dict[str, Any], task_class: str, model: str, effort: str) -> tuple[int, int, int]:
    """Local (runs, wins, salvage) for the arm. Rows written before efforts were recorded count for every effort."""
    row = index.get(f"{task_class}|{model}|{effort}") if effort else None
    if row is None:
        by_effort = any(key.startswith(f"{task_class}|{model}|") for key in index)
        row = None if (effort and by_effort) else index.get(f"{task_class}|{model}")
    row = row or {}
    return int(row.get("runs", 0)), int(row.get("wins", 0)), int(row.get("salvage_picks", 0))


def build_arms(entry: dict[str, Any], task_class: str, difficulty: str, index: dict[str, Any],
               policy: dict[str, Any], effort_supported: bool = True) -> list[Arm]:
    model, tier = str(entry["id"]), str(entry.get("tier", ""))
    offset = float(policy["difficulty"][difficulty]["offset"])
    strength = float(policy.get("prior_strength", 2))
    profile = policy.get("profiles", {}).get(model)
    wait_price = float(policy.get("wait_usd_per_100k_output_tokens", 0.0)) / 100
    rows: list[tuple[str, float, float | None, str, float]] = []
    if profile:
        for effort, (rate, cost, output_k) in profile["efforts"].items():
            if effort_supported or effort == profile["default_effort"]:
                rows.append((effort, logit(float(rate)), float(cost), "benchmark", float(output_k) * wait_price))
    else:
        ability, basis = _easy_scale_ability(entry, policy)
        rows.append(("", ability, None, basis, 0.0))
    arms = []
    for effort, ability, cost, basis, wait in rows:
        prior = sigmoid(ability + offset)
        runs, wins, salvage = _evidence(index, task_class, model, effort)
        credited = min(float(runs), wins + 0.5 * salvage)
        arms.append(Arm(model=model, effort=effort, tier=tier, prior=round(prior, 6), runs=runs, wins=wins,
                        expected_pass=round((credited + strength * prior) / (runs + strength), 6),
                        cost_usd=0.0 if tier in FREE_TIERS else cost, basis=basis, wait_usd=round(wait, 6)))
    return arms


# ---------------------------------------------------------------- choice

def rank(arms: list[Arm], floor: float) -> list[Arm]:
    """Cheapest arm that clears the floor first; then the ones that do not, strongest first."""
    clears = sorted((a for a in arms if a.expected_pass >= floor),
                    key=lambda a: (a.cost_key, -a.expected_pass, a.model, a.effort))
    below = sorted((a for a in arms if a.expected_pass < floor),
                   key=lambda a: (-a.expected_pass, a.cost_key, a.model, a.effort))
    return clears + below


def escalation_ladder(start: Arm, arms: list[Arm], policy: dict[str, Any]) -> list[Arm]:
    """Next rungs after a failed oracle: each one is the cheapest arm that is clearly stronger than the last.

    'Clearly' matters: an arm two points better mostly fails the same tasks, so retrying on it buys little.
    """
    gain = float(policy.get("escalation_gain_logit", 0.5))
    ladder: list[Arm] = []
    current = start
    while len(ladder) < int(policy.get("escalation_depth", 3)):
        stronger = [a for a in arms if logit(a.expected_pass) >= logit(current.expected_pass) + gain]
        if not stronger:
            break
        current = min(stronger, key=lambda a: (a.cost_key, -a.expected_pass, a.model, a.effort))
        ladder.append(current)
    return ladder


def one_per_model(ranked: list[Arm], skip: str, depth: int) -> list[Arm]:
    seen = {skip}
    chain: list[Arm] = []
    for arm in ranked:
        if arm.model in seen:
            continue
        seen.add(arm.model)
        chain.append(arm)
        if len(chain) == depth:
            break
    return chain
