#!/usr/bin/env python3
"""arena_battle.py — blind multi-model battle judged by the spec oracle.

Flow:
  run   N pinned models (via a local FreeLLMAPI gateway) get the same spec.
        Each answer is applied to its own copy of the workdir and the spec
        oracle runs there. Contestants are shuffled into blind labels A, B, C...
          - exactly one passes  -> decided, recorded to local telemetry
          - several pass        -> needs_pick: a judge picks a label blind
          - none passes         -> no_winner, every run recorded as a loss
        A reply that X-Routed-Via says came from another model is discarded
        (never credited, never recorded).
  show  blind view of a battle: labels, oracle results, diffs. No model names.
  pick  the judge picks a label (--by opus|human); models are revealed and the
        result is recorded (winner: salvage_pick, others: lost_battle).

Model names live in <arena>/<id>.key.json, apart from the blind view in
<arena>/<id>.json, so the judge reads only the blind file.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import random
import re
import shutil
import string
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from classify_auto import model_size_b  # noqa: E402
from lib_freellmapi import ChatResult, Gateway, GatewayError, provider_allowed, read_key  # noqa: E402
from lib_local_telemetry import RunRecord, record_run  # noqa: E402
from lib_spec_schema import SpecBlueprint, SpecError, load_spec  # noqa: E402

DEFAULT_ARENA_DIR = Path(".dispatch") / "arena"
DEFAULT_ALLOWLIST = SCRIPT_DIR.parent / "data" / "free-provider-allowlist.json"
COPY_IGNORE = shutil.ignore_patterns(".git", "node_modules", ".dispatch", "__pycache__")
FILE_BLOCK = re.compile(r"^=== FILE: (.+?) ===\n(.*?)\n?=== END ===", re.DOTALL | re.MULTILINE)
MAX_CONTESTANTS = 5
MIN_CONTESTANTS = 2
JUDGES = ("opus", "human")


class BattleError(RuntimeError):
    """Typed battle failure: bad input, gate refusal, unknown battle."""


@dataclass
class Contestant:
    label: str
    model: str
    oracle_pass: bool = False
    discarded: bool = False
    reason: str = ""
    latency_ms: int = 0
    diff: str = ""
    oracle_tail: str = ""


@dataclass
class Battle:
    battle_id: str
    spec_id: str
    task_class: str
    status: str
    contestants: list[Contestant] = field(default_factory=list)
    winner_label: str = ""
    picked_by: str = ""


# ---------------------------------------------------------------- prompt / apply

def build_prompt(spec: SpecBlueprint, workdir: Path) -> list[dict[str, str]]:
    parts = [f"Task class: {spec.task_class}", f"Interface: {spec.backend_contract.interface}"]
    parts += [f"Constraint: {c}" for c in spec.constraints]
    for rel in spec.backend_contract.files:
        current = workdir / rel
        text = current.read_text(encoding="utf-8") if current.is_file() else ""
        parts.append(f"=== CURRENT: {rel} ===\n{text}\n=== END ===")
    parts.append("Reply ONLY with the full new content of each file you change, as:\n"
                 "=== FILE: <path> ===\n<content>\n=== END ===\n"
                 f"Allowed paths: {', '.join(spec.backend_contract.files)}")
    return [{"role": "system", "content": "You edit code. Output only file blocks."},
            {"role": "user", "content": "\n\n".join(parts)}]


def safe_rel(path: str, allowed: tuple[str, ...]) -> str | None:
    rel = path.strip()
    if rel.startswith("/") or ".." in Path(rel).parts or rel not in allowed:
        return None
    return rel


def apply_answer(text: str, spec: SpecBlueprint, base: Path, target: Path) -> tuple[str, str]:
    """Write file blocks into target. Returns (unified diff, error reason)."""
    diffs: list[str] = []
    for raw_path, content in FILE_BLOCK.findall(text):
        rel = safe_rel(raw_path, spec.backend_contract.files)
        if rel is None:
            return "", f"path_not_allowed:{raw_path.strip()[:80]}"
        before = (base / rel).read_text(encoding="utf-8") if (base / rel).is_file() else ""
        after = content if content.endswith("\n") else content + "\n"
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        (target / rel).write_text(after, encoding="utf-8")
        diffs.extend(difflib.unified_diff(before.splitlines(True), after.splitlines(True), f"a/{rel}", f"b/{rel}"))
    if not diffs:
        return "", "no_file_blocks"
    return "".join(diffs), ""


def run_oracle(command: str, cwd: Path, timeout_s: float) -> tuple[bool, str]:
    try:
        proc = subprocess.run(["bash", "-c", command], cwd=cwd, capture_output=True, text=True,
                              timeout=timeout_s, check=False)
    except subprocess.TimeoutExpired:
        return False, "oracle_timeout"
    tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-20:])
    return proc.returncode == 0, tail


# ---------------------------------------------------------------- battle

def blind_labels(models: list[str], seed: str) -> list[tuple[str, str]]:
    shuffled = sorted(models)
    random.Random(seed).shuffle(shuffled)
    return list(zip(string.ascii_uppercase, shuffled))


def judge_contestant(label: str, model: str, answer: ChatResult | GatewayError, spec: SpecBlueprint,
                     workdir: Path, oracle_timeout_s: float) -> Contestant:
    entrant = Contestant(label=label, model=model)
    if isinstance(answer, GatewayError):
        entrant.discarded, entrant.reason = True, f"gateway_error:{answer}"
        return entrant
    entrant.latency_ms = answer.latency_ms
    if answer.rerouted:
        entrant.discarded, entrant.reason = True, f"rerouted_to:{answer.routed_via}"
        return entrant
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "work"
        shutil.copytree(workdir, copy, ignore=COPY_IGNORE)
        entrant.diff, error = apply_answer(answer.text, spec, workdir, copy)
        if error:
            entrant.reason = error
            return entrant
        entrant.oracle_pass, entrant.oracle_tail = run_oracle(spec.oracle.command, copy, oracle_timeout_s)
    entrant.reason = "oracle_pass" if entrant.oracle_pass else "oracle_fail"
    return entrant


def collect_answers(gateway: Gateway, models: list[str], messages: list[dict[str, str]]) -> dict[str, ChatResult | GatewayError]:
    def ask(model: str) -> ChatResult | GatewayError:
        try:
            return gateway.chat(model, messages)
        except GatewayError as exc:
            return exc
    with ThreadPoolExecutor(max_workers=len(models)) as pool:
        return dict(zip(models, pool.map(ask, models)))


def settle(battle: Battle) -> None:
    passers = [c for c in battle.contestants if c.oracle_pass and not c.discarded]
    if len(passers) == 1:
        battle.status, battle.winner_label, battle.picked_by = "decided", passers[0].label, "oracle"
    elif passers:
        battle.status = "needs_pick"
    else:
        battle.status = "no_winner"


def to_record(battle: Battle, entrant: Contestant, picked: bool) -> RunRecord:
    won = entrant.label == battle.winner_label
    return RunRecord(
        run_id=f"{battle.battle_id}-{entrant.label}", task_class=battle.task_class, model=entrant.model,
        model_size_b=model_size_b(entrant.model), hardware_tier="freellmapi",
        oracle_pass=entrant.oracle_pass, latency_ms=entrant.latency_ms,
        salvage_pick=picked and won, lost_battle=not won,
        failure_trace={} if entrant.oracle_pass else {"reason": entrant.reason, "oracle_tail": entrant.oracle_tail})


def record_battle(battle: Battle, telemetry_dir: str | None, only_unrecorded_passers: bool = False) -> None:
    for entrant in battle.contestants:
        if entrant.discarded:
            continue
        if only_unrecorded_passers and not entrant.oracle_pass:
            continue
        if battle.status == "needs_pick" and entrant.oracle_pass:
            continue  # recorded at pick time
        record_run(to_record(battle, entrant, picked=battle.picked_by in JUDGES), telemetry_dir)


# ---------------------------------------------------------------- persistence

def blind_view(battle: Battle) -> dict[str, Any]:
    view = asdict(battle)
    for entrant in view["contestants"]:
        entrant.pop("model")
    return view


def save_battle(battle: Battle, arena_dir: Path) -> Path:
    arena_dir.mkdir(parents=True, exist_ok=True)
    path = arena_dir / f"{battle.battle_id}.json"
    path.write_text(json.dumps(blind_view(battle), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    key = {c.label: c.model for c in battle.contestants}
    (arena_dir / f"{battle.battle_id}.key.json").write_text(json.dumps(key, sort_keys=True) + "\n", encoding="utf-8")
    return path


def load_battle(battle_id: str, arena_dir: Path) -> Battle:
    path, key_path = arena_dir / f"{battle_id}.json", arena_dir / f"{battle_id}.key.json"
    if not path.is_file() or not key_path.is_file():
        raise BattleError(f"unknown battle: {battle_id}")
    data = json.loads(path.read_text(encoding="utf-8"))
    key = json.loads(key_path.read_text(encoding="utf-8"))
    contestants = [Contestant(model=key[c["label"]], **c) for c in data.pop("contestants")]
    return Battle(contestants=contestants, **data)


# ---------------------------------------------------------------- commands

def run_battle(spec: SpecBlueprint, workdir: Path, models: list[str], gateway: Gateway, battle_id: str,
               arena_dir: Path, telemetry_dir: str | None, oracle_timeout_s: float = 120.0) -> Battle:
    if not MIN_CONTESTANTS <= len(set(models)) <= MAX_CONTESTANTS:
        raise BattleError(f"need {MIN_CONTESTANTS}-{MAX_CONTESTANTS} distinct models, got {len(set(models))}")
    if not spec.oracle.command:
        raise BattleError("spec has no oracle command: a battle cannot be judged")
    if run_oracle(spec.oracle.command, workdir, oracle_timeout_s)[0]:
        raise BattleError("oracle already passes on the untouched workdir: the battle measures nothing")
    answers = collect_answers(gateway, sorted(set(models)), build_prompt(spec, workdir))
    battle = Battle(battle_id=battle_id, spec_id=spec.id, task_class=spec.task_class, status="running")
    for label, model in blind_labels(list(answers), battle_id):
        battle.contestants.append(judge_contestant(label, model, answers[model], spec, workdir, oracle_timeout_s))
    settle(battle)
    record_battle(battle, telemetry_dir)
    save_battle(battle, arena_dir)
    return battle


def pick_winner(battle_id: str, label: str, judge: str, arena_dir: Path, telemetry_dir: str | None) -> Battle:
    if judge not in JUDGES:
        raise BattleError(f"--by must be one of {JUDGES}")
    battle = load_battle(battle_id, arena_dir)
    if battle.status != "needs_pick":
        raise BattleError(f"battle is {battle.status}, not needs_pick")
    passers = {c.label for c in battle.contestants if c.oracle_pass and not c.discarded}
    if label not in passers:
        raise BattleError(f"label {label} did not pass the oracle; choose from {sorted(passers)}")
    battle.status, battle.winner_label, battle.picked_by = "decided", label, judge
    record_battle(battle, telemetry_dir, only_unrecorded_passers=True)
    save_battle(battle, arena_dir)
    return battle


def new_battle_id(spec: SpecBlueprint, models: list[str]) -> str:
    stamp = subprocess.run(["date", "-u", "+%Y%m%dT%H%M%S"], capture_output=True, text=True, check=False).stdout.strip()
    digest = hashlib.sha256("|".join([spec.id, *sorted(models), stamp]).encode()).hexdigest()[:8]
    return f"{stamp}-{digest}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="arena_battle", description="Blind multi-model battle judged by the oracle.")
    parser.add_argument("--arena-dir", default=str(DEFAULT_ARENA_DIR))
    parser.add_argument("--telemetry-dir", default=None)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run_p = sub.add_parser("run")
    run_p.add_argument("--spec", required=True)
    run_p.add_argument("--workdir", default=".")
    run_p.add_argument("--models", default="", help="comma-separated gateway model ids")
    run_p.add_argument("--count", type=int, default=4, help="with no --models: first N ready models")
    run_p.add_argument("--base-url", default="http://127.0.0.1:3001")
    run_p.add_argument("--allowlist", default=str(DEFAULT_ALLOWLIST))
    run_p.add_argument("--oracle-timeout", type=float, default=120.0)
    run_p.add_argument("--battle-id", default="")
    show_p = sub.add_parser("show")
    show_p.add_argument("battle_id")
    pick_p = sub.add_parser("pick")
    pick_p.add_argument("battle_id")
    pick_p.add_argument("label")
    pick_p.add_argument("--by", required=True, choices=JUDGES)
    return parser


def cmd_run(args: argparse.Namespace) -> dict[str, Any]:
    if not provider_allowed(args.allowlist):
        raise BattleError("provider 'freellmapi' is not in the free-provider allowlist (law L5): a human must add it")
    spec = load_spec(args.spec)
    gateway = Gateway(args.base_url, read_key())
    models = [m.strip() for m in args.models.split(",") if m.strip()] or gateway.ready_models()[:args.count]
    battle_id = args.battle_id or new_battle_id(spec, models)
    battle = run_battle(spec, Path(args.workdir).resolve(), models, gateway, battle_id,
                        Path(args.arena_dir), args.telemetry_dir, args.oracle_timeout)
    return {"event": "arena_battle", **blind_view(battle)}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    arena_dir = Path(args.arena_dir)
    try:
        if args.cmd == "run":
            out = cmd_run(args)
        elif args.cmd == "show":
            out = {"event": "arena_blind_view", **blind_view(load_battle(args.battle_id, arena_dir))}
        else:
            battle = pick_winner(args.battle_id, args.label, args.by, arena_dir, args.telemetry_dir)
            out = {"event": "arena_pick", **asdict(battle)}
    except (BattleError, GatewayError, SpecError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"event": "arena_error", "error": str(exc)}))
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
