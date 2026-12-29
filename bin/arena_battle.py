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
import os
import random
import re
import shutil
import signal
import string
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from classify_auto import model_size_b  # noqa: E402
from lib_composer import ComposedContext, ComposeError, compose  # noqa: E402
from lib_freellmapi import ChatResult, Gateway, GatewayError, alias_reason, provider_allowed, read_key  # noqa: E402
from lib_local_telemetry import RunRecord, record_run  # noqa: E402
from lib_spec_schema import SpecBlueprint, SpecError, load_spec  # noqa: E402

DEFAULT_ARENA_DIR = Path(".dispatch") / "arena"
DEFAULT_ALLOWLIST = SCRIPT_DIR.parent / "data" / "free-provider-allowlist.json"
COPY_IGNORE = shutil.ignore_patterns(".git", "node_modules", ".dispatch", "__pycache__")
MAX_CONTESTANTS = 5
MIN_CONTESTANTS = 2
JUDGES = ("opus", "human")


class BattleError(RuntimeError):
    """Typed battle failure: bad input, gate refusal, unknown battle."""


ANSWER_KEEP_CHARS = 60000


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
    answer: str = ""  # raw model text, kept so a failed answer can be salvaged by hand


@dataclass
class Battle:
    battle_id: str
    spec_id: str
    task_class: str
    status: str
    contestants: list[Contestant] = field(default_factory=list)
    winner_label: str = ""
    picked_by: str = ""
    source: str = "freellmapi"


# ---------------------------------------------------------------- prompt / apply

ANSWER_FORMAT = """Reply ONLY with edit blocks. Three kinds:

1. Whole file (new or small files):
=== FILE: <path> ===
<full content>
=== END ===

2. Targeted edit (large files; SEARCH must match the current text exactly once):
=== EDIT: <path> ===
<<<<<<< SEARCH
<exact current lines>
=======
<new lines>
>>>>>>> REPLACE
=== END ===
(several SEARCH/REPLACE pairs may share one EDIT block)

3. Rename (both paths must be allowed):
=== RENAME: <old path> -> <new path> ===
"""
BLOCK = re.compile(r"^=== (FILE|EDIT): (.+?) ===\n(.*?)\n?=== END ===|^=== RENAME: (.+?) -> (.+?) ===$",
                   re.DOTALL | re.MULTILINE)
PAIR = re.compile(r"<<<<<<< SEARCH\n(.*?)\n?=======\n(.*?)\n?>>>>>>> REPLACE", re.DOTALL)


FOCUS_MIN_CHARS = 4000
FOCUS_CONTEXT_LINES = 3


def focus_windows(lines: list[str], pattern: re.Pattern[str], context: int = FOCUS_CONTEXT_LINES) -> list[tuple[int, int]]:
    """Merged [start, end) line windows around every matching line."""
    windows: list[tuple[int, int]] = []
    for index, line in enumerate(lines):
        if not pattern.search(line):
            continue
        start, end = max(0, index - context), min(len(lines), index + context + 1)
        if windows and start <= windows[-1][1]:
            windows[-1] = (windows[-1][0], max(windows[-1][1], end))
        else:
            windows.append((start, end))
    return windows


def render_file(rel: str, text: str, focus: str) -> str:
    if not focus or len(text) < FOCUS_MIN_CHARS:
        return f"=== CURRENT: {rel} ===\n{text}\n=== END ==="
    lines = text.splitlines()
    windows = focus_windows(lines, re.compile(focus))
    if not windows:
        return f"=== UNCHANGED: {rel} ({len(lines)} lines, nothing matches the task focus) ==="
    chunks = [f"@@ lines {start + 1}-{end} @@\n" + "\n".join(lines[start:end]) for start, end in windows]
    header = (f"=== EXCERPTS: {rel} ({len(lines)} lines; only lines near the task focus are shown. "
              "Use EDIT blocks; copy SEARCH text exactly from these lines, never the @@ markers) ===")
    return header + "\n" + "\n".join(chunks) + "\n=== END ==="


def build_prompt(spec: SpecBlueprint, workdir: Path, composed: ComposedContext | None = None) -> list[dict[str, str]]:
    parts = [f"Task class: {spec.task_class}", f"Task: {spec.backend_contract.interface}"]
    parts += [f"Constraint: {c}" for c in spec.constraints]
    root = workdir.resolve()
    for rel in spec.backend_contract.files:
        current = (root / rel).resolve()
        # Prompts may go to remote models: a spec must never pull files from outside the workdir.
        if not current.is_relative_to(root):
            raise BattleError(f"contract file escapes the workdir: {rel}")
        if current.is_file():
            parts.append(render_file(rel, current.read_text(encoding="utf-8"), spec.backend_contract.focus))
    parts.append(ANSWER_FORMAT + f"Allowed paths: {', '.join(spec.backend_contract.files)}")
    system = "You edit code. Output only edit blocks."
    if composed is not None and composed.render:
        # Opt-in (--compose-budget): the composed local context is prepended, with provenance, before the task.
        system = composed.render + "\n\n" + system
    return [{"role": "system", "content": system},
            {"role": "user", "content": "\n\n".join(parts)}]


def compose_for(spec: SpecBlueprint, model: str, budget_tokens: int, workdir: Path,
                telemetry_dir: str | None) -> ComposedContext:
    """Compose the local context for one model; a compose failure is a battle error (fail closed)."""
    try:
        return compose(spec, model, budget_tokens, workdir=workdir, telemetry_dir=telemetry_dir)
    except ComposeError as exc:
        raise BattleError(f"cannot compose the local context for {model}: {exc}") from exc


def safe_rel(path: str, allowed: tuple[str, ...]) -> str | None:
    rel = path.strip()
    if rel.startswith("/") or ".." in Path(rel).parts or rel not in allowed:
        return None
    return rel


def apply_edit(text: str, body: str) -> tuple[str, str]:
    pairs = PAIR.findall(body)
    if not pairs:
        return text, "edit_without_search_replace"
    for search, replace in pairs:
        count = text.count(search)
        if count != 1:
            return text, f"search_matched_{count}_times"
        text = text.replace(search, replace, 1)
    return text, ""


def apply_block(match: re.Match[str], spec: SpecBlueprint, target: Path, touched: set[str]) -> str:
    allowed = spec.backend_contract.files
    if match.group(4):
        old, new = safe_rel(match.group(4), allowed), safe_rel(match.group(5), allowed)
        if old is None or new is None or not (target / old).is_file():
            return f"rename_not_allowed:{match.group(4).strip()[:60]}"
        (target / new).parent.mkdir(parents=True, exist_ok=True)
        (target / old).rename(target / new)
        touched.update({old, new})
        return ""
    kind, rel = match.group(1), safe_rel(match.group(2), allowed)
    if rel is None:
        return f"path_not_allowed:{match.group(2).strip()[:80]}"
    path = target / rel
    if kind == "FILE":
        content = match.group(3)
        new_text = content if content.endswith("\n") else content + "\n"
    else:
        if not path.is_file():
            return f"edit_missing_file:{rel}"
        new_text, error = apply_edit(path.read_text(encoding="utf-8"), match.group(3))
        if error:
            return f"{error}:{rel}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new_text, encoding="utf-8")
    touched.add(rel)
    return ""


def render_diff(base: Path, target: Path, touched: set[str]) -> str:
    lines: list[str] = []
    for rel in sorted(touched):
        before = (base / rel).read_text(encoding="utf-8").splitlines(True) if (base / rel).is_file() else []
        after = (target / rel).read_text(encoding="utf-8").splitlines(True) if (target / rel).is_file() else []
        lines.extend(difflib.unified_diff(before, after, f"a/{rel}", f"b/{rel}"))
    return "".join(lines)


def apply_answer(text: str, spec: SpecBlueprint, base: Path, target: Path) -> tuple[str, str]:
    """Apply edit blocks in order onto target. Returns (unified diff, error reason)."""
    touched: set[str] = set()
    for match in BLOCK.finditer(text):
        error = apply_block(match, spec, target, touched)
        if error:
            return "", error
    diff = render_diff(base, target, touched)
    return (diff, "") if diff else ("", "no_file_blocks")


def find_node_modules(workdir: Path) -> list[Path]:
    """Top-level node_modules dirs (never descends into one, nor into .git)."""
    found: list[Path] = []
    for root, dirs, _files in os.walk(workdir):
        if "node_modules" in dirs:
            found.append(Path(root) / "node_modules")
        dirs[:] = [d for d in dirs if d not in ("node_modules", ".git", ".dispatch")]
    return found


def make_copy(workdir: Path, dest: Path, hidden_dir: Path | None = None) -> Path:
    """Copy the workdir (without heavy dirs) and link node_modules back. Hidden files come later."""
    shutil.copytree(workdir, dest, ignore=COPY_IGNORE)
    for modules in find_node_modules(workdir):
        link = dest / modules.relative_to(workdir)
        if not link.exists():
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(modules, target_is_directory=True)
    return dest


def overlay_hidden(hidden_dir: Path | None, dest: Path) -> None:
    if hidden_dir is not None and hidden_dir.is_dir():
        shutil.copytree(hidden_dir, dest, dirs_exist_ok=True)


def run_oracle(command: str, cwd: Path, timeout_s: float) -> tuple[bool, str]:
    proc = subprocess.Popen(["bash", "-c", command], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)  # what the oracle started must not outlive it
        proc.communicate()
        return False, "oracle_timeout"
    tail = "\n".join((out + err).splitlines()[-20:])
    return proc.returncode == 0, tail


# ---------------------------------------------------------------- battle

def blind_labels(models: list[str], seed: str) -> list[tuple[str, str]]:
    shuffled = sorted(models)
    random.Random(seed).shuffle(shuffled)
    return list(zip(string.ascii_uppercase, shuffled))


REPAIRABLE_PREFIXES = ("search_matched_", "no_file_blocks", "edit_without_search_replace", "edit_missing_file")
MAX_PARALLEL = 2
RETRIES = 3
MAX_WAIT_S = 60.0
SLEEP = time.sleep  # tests replace this


def chat_with_retry(gateway: Gateway, model: str, messages: list[dict[str, str]]) -> ChatResult | GatewayError:
    """Retry rate limits and upstream hiccups, waiting what the gateway asked for (capped)."""
    last: GatewayError | None = None
    for attempt in range(RETRIES):
        try:
            return gateway.chat(model, messages)
        except GatewayError as exc:
            last = exc
            if not exc.retryable or attempt == RETRIES - 1:
                break
            wait = exc.retry_after_s if exc.retry_after_s is not None else 5.0 * (2 ** attempt)
            SLEEP(min(MAX_WAIT_S, wait + 1.0))
    return last if last is not None else GatewayError("no attempt made")


def repair_messages(messages: list[dict[str, str]], answer: str, error: str) -> list[dict[str, str]]:
    hint = ("Your edit blocks could not be applied: " + error + ". "
            "A SEARCH text must match the CURRENT file exactly once: add surrounding lines to make it unique, "
            "or use one SEARCH/REPLACE pair per occurrence. Reply again with ALL edit blocks, corrected.")
    return [*messages, {"role": "assistant", "content": answer}, {"role": "user", "content": hint}]


def apply_and_judge(entrant: Contestant, text: str, spec: SpecBlueprint, workdir: Path,
                    oracle_timeout_s: float, hidden_dir: Path | None) -> str:
    """Apply one answer on a fresh copy and run the oracle. Returns the apply error, if any."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = make_copy(workdir, Path(tmp) / "work", hidden_dir)
        entrant.diff, error = apply_answer(text, spec, workdir, copy)
        if error:
            entrant.reason = error
            return error
        overlay_hidden(hidden_dir, copy)
        entrant.oracle_pass, entrant.oracle_tail = run_oracle(spec.oracle.command, copy, oracle_timeout_s)
    entrant.reason = "oracle_pass" if entrant.oracle_pass else "oracle_fail"
    return ""


def judge_contestant(label: str, model: str, answer: ChatResult | GatewayError, spec: SpecBlueprint,
                     workdir: Path, oracle_timeout_s: float, hidden_dir: Path | None = None,
                     gateway: Gateway | None = None, messages: list[dict[str, str]] | None = None) -> Contestant:
    entrant = Contestant(label=label, model=model)
    if isinstance(answer, GatewayError):
        entrant.discarded, entrant.reason = True, f"gateway_error:{answer}"[:300]
        return entrant
    entrant.latency_ms = answer.latency_ms
    entrant.answer = answer.text[:ANSWER_KEEP_CHARS]
    if answer.rerouted:
        entrant.discarded, entrant.reason = True, f"rerouted_to:{answer.routed_via}"
        return entrant
    error = apply_and_judge(entrant, answer.text, spec, workdir, oracle_timeout_s, hidden_dir)
    if not error or not error.startswith(REPAIRABLE_PREFIXES) or gateway is None or messages is None:
        return entrant
    # One repair round: same model, told exactly why its blocks did not apply.
    retry = chat_with_retry(gateway, model, repair_messages(messages, answer.text, error))
    if isinstance(retry, GatewayError) or retry.rerouted:
        entrant.reason = f"{error};repair_unavailable"
        return entrant
    entrant.latency_ms += retry.latency_ms
    entrant.answer = (entrant.answer + "\n\n=== REPAIR ===\n" + retry.text)[:ANSWER_KEEP_CHARS]
    second = apply_and_judge(entrant, retry.text, spec, workdir, oracle_timeout_s, hidden_dir)
    entrant.reason = f"repaired:{entrant.reason}" if not second else f"{error};repair_failed:{second}"
    return entrant


def collect_answers(gateway: Gateway, models: list[str], messages: dict[str, list[dict[str, str]]]) -> dict[str, ChatResult | GatewayError]:
    with ThreadPoolExecutor(max_workers=min(MAX_PARALLEL, len(models))) as pool:
        return dict(zip(models, pool.map(lambda m: chat_with_retry(gateway, m, messages[m]), models)))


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
        model_size_b=model_size_b(entrant.model), hardware_tier=battle.source,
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

def oracle_passes_on(spec: SpecBlueprint, workdir: Path, hidden_dir: Path | None, timeout_s: float,
                     mutate: str = "") -> bool:
    """Run the oracle on a fresh copy; `mutate=empty` truncates every contract file first (cheat probe)."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = make_copy(workdir, Path(tmp) / "work", hidden_dir)
        if mutate == "empty":
            for rel in spec.backend_contract.files:
                if (copy / rel).is_file():
                    (copy / rel).write_text("", encoding="utf-8")
        overlay_hidden(hidden_dir, copy)
        return run_oracle(spec.oracle.command, copy, timeout_s)[0]


def check_oracle_strength(spec: SpecBlueprint, workdir: Path, hidden_dir: Path | None, timeout_s: float) -> None:
    """Probes before any model call: the oracle must reject the untouched tree and an emptied contract."""
    if not spec.oracle.command:
        raise BattleError("spec has no oracle command: a battle cannot be judged")
    if oracle_passes_on(spec, workdir, hidden_dir, timeout_s):
        raise BattleError("weak oracle: passes on the untouched workdir (the battle measures nothing)")
    if spec.backend_contract.files and oracle_passes_on(spec, workdir, hidden_dir, timeout_s, mutate="empty"):
        raise BattleError("weak oracle: passes when every contract file is emptied")


def preflight_models(gateway: Gateway, models: list[str]) -> None:
    """Before any prompt is sent: every contestant must be one real, ready model."""
    try:
        entries = gateway.catalog_entries()
    except GatewayError as exc:
        raise BattleError(f"cannot read the gateway catalog: {exc}") from exc
    problems = []
    for model in models:
        entry = entries.get(model)
        if entry is None:
            problems.append(f"{model}: not in the gateway catalog")
            continue
        alias = alias_reason(model, entry)
        if alias:
            problems.append(f"{model}: {alias}")
            continue
        status = entry.get("execution_status", "ready")
        if status != "ready":
            problems.append(f"{model}: {status}")
    if problems:
        raise BattleError("contestants refused before spending quota: " + "; ".join(problems))


def run_battle(spec: SpecBlueprint, workdir: Path, models: list[str], gateway: Gateway, battle_id: str,
               arena_dir: Path, telemetry_dir: str | None, oracle_timeout_s: float = 120.0,
               hidden_dir: Path | None = None, compose_budget: int = 0) -> Battle:
    if not MIN_CONTESTANTS <= len(set(models)) <= MAX_CONTESTANTS:
        raise BattleError(f"need {MIN_CONTESTANTS}-{MAX_CONTESTANTS} distinct models, got {len(set(models))}")
    check_oracle_strength(spec, workdir, hidden_dir, oracle_timeout_s)
    preflight_models(gateway, sorted(set(models)))
    # With --compose-budget every contestant gets its own composed context (memory and vaccines are
    # per model); without it everyone shares the plain prompt, exactly as before.
    ordered = sorted(set(models))
    prompts = {m: build_prompt(spec, workdir, compose_for(spec, m, compose_budget, workdir, telemetry_dir)
                               if compose_budget else None) for m in ordered}
    answers = collect_answers(gateway, ordered, prompts)
    battle = Battle(battle_id=battle_id, spec_id=spec.id, task_class=spec.task_class, status="running")
    for label, model in blind_labels(list(answers), battle_id):
        battle.contestants.append(judge_contestant(label, model, answers[model], spec, workdir,
                                                   oracle_timeout_s, hidden_dir, gateway, prompts[model]))
    settle(battle)
    record_battle(battle, telemetry_dir)
    save_battle(battle, arena_dir)
    return battle


def judge_external(spec: SpecBlueprint, workdir: Path, answers: dict[str, str], battle_id: str,
                   arena_dir: Path, telemetry_dir: str | None, oracle_timeout_s: float = 120.0,
                   hidden_dir: Path | None = None, source: str = "external") -> Battle:
    """Judge answers produced elsewhere (e.g. pasted from a public arena) with the same oracle.

    Same probes, blind labels, apply rules and telemetry as a gateway battle; no repair round,
    since the model cannot be asked again from here."""
    if not MIN_CONTESTANTS <= len(answers) <= MAX_CONTESTANTS:
        raise BattleError(f"need {MIN_CONTESTANTS}-{MAX_CONTESTANTS} answers, got {len(answers)}")
    check_oracle_strength(spec, workdir, hidden_dir, oracle_timeout_s)
    battle = Battle(battle_id=battle_id, spec_id=spec.id, task_class=spec.task_class, status="running", source=source)
    for label, model in blind_labels(list(answers), battle_id):
        reply = ChatResult(model=model, text=answers[model], routed_via=model, latency_ms=0, rerouted=False)
        battle.contestants.append(judge_contestant(label, model, reply, spec, workdir, oracle_timeout_s, hidden_dir))
    settle(battle)
    record_battle(battle, telemetry_dir)
    save_battle(battle, arena_dir)
    return battle


def prompt_text(spec: SpecBlueprint, workdir: Path, composed: ComposedContext | None = None) -> str:
    """The battle prompt as one block of text, for pasting into a chat UI."""
    return "\n\n".join(m["content"] for m in build_prompt(spec, workdir, composed))


def parse_answer_args(pairs: list[str]) -> dict[str, str]:
    answers: dict[str, str] = {}
    for pair in pairs:
        name, sep, path = pair.partition("=")
        if not sep or not name.strip():
            raise BattleError(f"--answer must be NAME=FILE, got {pair!r}")
        answers[name.strip()] = Path(path).read_text(encoding="utf-8")
    return answers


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
    run_p.add_argument("--compose-budget", type=int, default=0,
                       help="opt in: prepend a composed local context (vaccines, memory, retrieval) of N est. tokens per model; 0 = off")
    prompt_p = sub.add_parser("prompt", help="print the battle prompt for pasting into a chat UI")
    prompt_p.add_argument("--spec", required=True)
    prompt_p.add_argument("--workdir", default=".")
    prompt_p.add_argument("--model", default="", help="model id the composed context is for (with --compose-budget)")
    prompt_p.add_argument("--compose-budget", type=int, default=0,
                          help="opt in: prepend the composed local context for --model; 0 = off (the plain prompt)")
    judge_p = sub.add_parser("judge", help="judge answers produced elsewhere with the spec oracle")
    judge_p.add_argument("--spec", required=True)
    judge_p.add_argument("--workdir", default=".")
    judge_p.add_argument("--answer", action="append", default=[], help="NAME=FILE (2 to 5 times)")
    judge_p.add_argument("--source", default="external", help="where the answers came from, e.g. arena.ai")
    judge_p.add_argument("--oracle-timeout", type=float, default=120.0)
    judge_p.add_argument("--battle-id", default="")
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
    hidden = (Path(args.spec).resolve().parent / spec.oracle.hidden_dir) if spec.oracle.hidden_dir else None
    battle = run_battle(spec, Path(args.workdir).resolve(), models, gateway, battle_id,
                        Path(args.arena_dir), args.telemetry_dir, args.oracle_timeout, hidden, args.compose_budget)
    return {"event": "arena_battle", "compose_budget": args.compose_budget, **blind_view(battle)}


def cmd_judge(args: argparse.Namespace) -> dict[str, Any]:
    spec = load_spec(args.spec)
    answers = parse_answer_args(args.answer)
    hidden = (Path(args.spec).resolve().parent / spec.oracle.hidden_dir) if spec.oracle.hidden_dir else None
    battle_id = args.battle_id or new_battle_id(spec, list(answers))
    battle = judge_external(spec, Path(args.workdir).resolve(), answers, battle_id, Path(args.arena_dir),
                            args.telemetry_dir, args.oracle_timeout, hidden, args.source)
    return {"event": "arena_judge", **blind_view(battle)}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    arena_dir = Path(args.arena_dir)
    try:
        if args.cmd == "run":
            out = cmd_run(args)
        elif args.cmd == "prompt":
            spec = load_spec(args.spec)
            workdir = Path(args.workdir).resolve()
            if args.compose_budget and not args.model.strip():
                print(json.dumps({"event": "arena_error", "error": "--compose-budget needs --model: the composed context is per model"}))
                return 2
            composed = compose_for(spec, args.model.strip(), args.compose_budget, workdir, args.telemetry_dir) \
                if args.compose_budget else None
            print(prompt_text(spec, workdir, composed))
            return 0
        elif args.cmd == "judge":
            out = cmd_judge(args)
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
