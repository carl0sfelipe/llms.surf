#!/usr/bin/env python3
"""arena_orchestrator.py — time-flexible multi-track blind tournament (Milestone 4).

A tournament = one spec + 4 or 5 tracks. A track is a named lane with its own
contestant source:
  gateway   FreeLLMAPI models (reuses arena_battle: prompt, retries, one repair round)
  external  answers dropped as files into <arena>/<id>/inbox/<track>/<name>.txt
            (e.g. from a public arena or another CLI); judged with the same oracle
  local     a shell command template that writes an answer file (e.g. llama.cpp)
  human     a person's answer file, same inbox as external

Locked backend contract: at open, the sha256 of the spec file, of every
backend_contract.files file and of every hidden-oracle file is recorded. Before
judging ANY answer the hashes are recomputed; any drift refuses to judge
(ContractDrift): answers are judged against the contract that was locked.

Deadlines: each track has an absolute ISO timestamp or a relative one (+30m,
+2h, +1d) counted from open. Late answers are judged but flagged late and cannot
win; close judges everything that arrived, marks the rest missing and never
blocks on a slow track.

Critic pass: every oracle passer is reviewed by the tournament's critic command
on a fresh copy of the workdir with the answer applied, inside a read-only
window (bin/critic-guard.sh by default; `guard: hash` for a plain before/after
tree hash). A critic that modifies the copy is a violation: its verdict is void
and the answer cannot win.

Settle: one eligible passer -> decided; several -> needs_pick (blind pick);
none -> salvage queue (a human edits an answer, it is re-judged against the
locked contract). Every decision goes to local telemetry with the track name
in hardware_tier.

Atomic salvage (bin/lib_atomic_salvage.py): when nobody wins, every answer is
split into atoms (hunks against the locked base, new files, renames), grouped
into non-overlapping slots, and recombined across donors. `auto-salvage` judges
the most promising compositions within a budget of oracle runs; `compose`
judges one composition a human chose slot by slot. A passing composition is
only a proposal until `compose-accept` (human or opus) decides it; then every
donor gets a salvage pick in telemetry.
Model names live in <arena>/<id>.key.json (full state); <arena>/<id>.json is
the blind view and carries no model name.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import signal
import string
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import arena_battle as arena  # noqa: E402
import lib_atomic_salvage as atomic  # noqa: E402
from lib_freellmapi import Gateway, GatewayError, provider_allowed, read_key  # noqa: E402
from lib_local_telemetry import RunRecord, record_run  # noqa: E402
from lib_spec_schema import SpecBlueprint, load_spec  # noqa: E402

DEFAULT_ARENA_DIR = arena.DEFAULT_ARENA_DIR
TRACK_KINDS = ("gateway", "external", "local", "human")
INBOX_KINDS = ("external", "human")
RUNNABLE_KINDS = ("gateway", "local")
GUARDS = ("critic-guard", "hash")
STATUSES = ("open", "decided", "needs_pick", "salvage")
TRACK_STATUSES = ("waiting", "judged", "late", "missing")
MIN_TRACKS, MAX_TRACKS = 1, 8
MAX_ENTRANTS = 26  # one blind letter per entrant
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
TRACK_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
RELATIVE_DEADLINE_RE = re.compile(r"^\+(\d+)([smhd])$")
PATH_REFUSALS = ("path_not_allowed", "rename_not_allowed")
REPAIR_MARKER = "\n\n=== REPAIR ===\n"
CRITIC_GUARD = SCRIPT_DIR / "critic-guard.sh"
GUARD_VIOLATION_RCS = (4, 5)  # critic-guard.sh: 4 = quarantine (tree drift), 5 = write violation
TAIL_LINES = 20
COMPOSITE_RE = re.compile(r"^K\d{1,3}$")
MAX_COMPOSITES = 200
DEFAULT_AUTO_BUDGET = 8
MAX_AUTO_BUDGET = 50
KEY_SUFFIX = ".key.json"


class OrchestratorError(arena.BattleError):
    """Tournament refusal: bad tournament file, closed tournament, unknown id."""


class ContractDrift(OrchestratorError):
    """The locked backend contract changed after open: nothing may be judged."""


# ---------------------------------------------------------------- data model

@dataclass
class Track:
    name: str
    kind: str
    deadline: str
    deadline_epoch: float
    models: list[str] = field(default_factory=list)
    command: str = ""
    timeout: float = 600.0
    model_label: str = ""
    status: str = "waiting"  # waiting | judged | late | missing
    note: str = ""
    ingested: list[str] = field(default_factory=list)


@dataclass
class Entrant(arena.Contestant):
    track: str = ""
    late: bool = False
    arrived_at: float = 0.0
    critic_pass: bool = True
    critic_tail: str = ""
    critic_modified: bool = False
    critic_guard: str = ""
    recorded: bool = False
    salvage: dict[str, Any] = field(default_factory=dict)


@dataclass
class ContractLock:
    spec_path: str
    spec_sha256: str
    workdir: str
    files: dict[str, str]
    hidden_dir: str
    hidden: dict[str, str]


@dataclass
class Tournament:
    tournament_id: str
    status: str  # open | decided | needs_pick | salvage
    task_class: str
    spec_id: str
    opened_at: float
    lock: ContractLock
    tracks: list[Track] = field(default_factory=list)
    entrants: list[Entrant] = field(default_factory=list)
    oracle_timeout: float = 120.0
    compose_budget: int = 0
    critic_command: str = ""
    critic_timeout: float = 60.0
    critic_guard: str = "critic-guard"
    closed_at: float = 0.0
    winner_label: str = ""
    picked_by: str = ""
    salvaged: bool = False
    composites: list[dict[str, Any]] = field(default_factory=list)  # atomic salvage proposals, blind


@dataclass
class TournamentConfig:
    """The tournament file, validated but not yet resolved against disk."""
    tournament_id: str
    spec: str
    workdir: str = "."
    oracle_timeout: float = 120.0
    compose_budget: int = 0
    critic_command: str = ""
    critic_timeout: float = 60.0
    critic_guard: str = "critic-guard"
    tracks: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class CriticResult:
    approved: bool
    modified: bool
    tail: str
    guard: str


# ---------------------------------------------------------------- logging

def log_event(event: str, **fields: Any) -> None:
    """Structured JSON log line on stderr; stdout carries the command's result."""
    print(json.dumps({"event": event, **fields}, sort_keys=True), file=sys.stderr)


# ---------------------------------------------------------------- tournament file

def _scalar(text: str) -> Any:
    text = text.strip()
    if text == "":
        return None
    if len(text) >= 2 and text[0] in "\"'" and text[-1] == text[0]:
        return text[1:-1]
    lowered = text.lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    if lowered in ("null", "~"):
        return None
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return [_scalar(part) for part in inner.split(",")] if inner else []
    for cast in (int, float):
        try:
            return cast(text)  # type: ignore[return-value]
        except ValueError:
            continue
    return text


def _entry(rest: str, lineno: int) -> Any:
    """A list item body: `- key: value` opens a map, `- scalar` is a plain item."""
    key, sep, value = rest.partition(":")
    if not sep:
        return _scalar(rest)
    return {key.strip(): _scalar(value)}


def parse_tournament_yaml(text: str) -> dict[str, Any]:
    """Two-level YAML subset: top-level scalars, one nested map (critic:) and
    `tracks:` as a list of flat maps (`- key: value` opens an item; deeper-indented
    `key: value` lines belong to it). Inline lists are [a, b]. No anchors, no
    multi-line strings; ` #` starts a comment."""
    root: dict[str, Any] = {}
    parent: str | None = None
    item: Any = None
    dash_indent = -1
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split(" #", 1)[0].rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0:
            key, sep, rest = stripped.partition(":")
            if not sep:
                raise OrchestratorError(f"tournament line {lineno}: expected 'key: value'")
            parent, item, dash_indent = key.strip(), None, -1
            root[parent] = _scalar(rest)
            if root[parent] is None:
                root[parent] = {}
            continue
        if parent is None:
            raise OrchestratorError(f"tournament line {lineno}: indented line without a parent key")
        if stripped.startswith("- "):
            if not isinstance(root[parent], list):
                if root[parent] != {}:
                    raise OrchestratorError(f"tournament line {lineno}: list under a map entry")
                root[parent] = []
            dash_indent = indent
            item = _entry(stripped[2:], lineno)
            root[parent].append(item)
            continue
        key, sep, rest = stripped.partition(":")
        if not sep:
            raise OrchestratorError(f"tournament line {lineno}: expected 'key: value' or '- key: value'")
        if isinstance(root[parent], list):
            if not isinstance(item, dict) or indent <= dash_indent:
                raise OrchestratorError(f"tournament line {lineno}: line does not belong to a list item")
            item[key.strip()] = _scalar(rest)
            continue
        root[parent][key.strip()] = _scalar(rest)
    return root


def _number(data: dict[str, Any], key: str, default: float, minimum: float = 0.0, integer: bool = False) -> float:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < minimum:
        raise OrchestratorError(f"field '{key}' must be a number >= {minimum:g}")
    return int(value) if integer else float(value)


def _string(data: dict[str, Any], key: str, default: str = "") -> str:
    value = data.get(key, default)
    if value is None:
        value = default
    if not isinstance(value, str):
        raise OrchestratorError(f"field '{key}' must be a string")
    return value.strip()


def _models(raw: Any) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        return [part.strip() for part in raw.split(",") if part.strip()]
    if isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        return [item.strip() for item in raw if item.strip()]
    raise OrchestratorError("field 'models' must be a list of model ids or a comma-separated string")


def _validate_track(raw: Any, index: int, names: set[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise OrchestratorError(f"tracks[{index}] must be a map")
    name = _string(raw, "name")
    if not TRACK_NAME_RE.match(name):
        raise OrchestratorError(f"tracks[{index}].name must match [A-Za-z0-9._-]{{1,32}}: {name!r}")
    if name in names:
        raise OrchestratorError(f"duplicate track name: {name}")
    names.add(name)
    kind = _string(raw, "kind")
    if kind not in TRACK_KINDS:
        raise OrchestratorError(f"tracks[{name}].kind must be one of {TRACK_KINDS}, got {kind!r}")
    deadline = _string(raw, "deadline")
    if not deadline:
        raise OrchestratorError(f"tracks[{name}].deadline is required (+30m, +2h, +1d or an ISO timestamp)")
    models = _models(raw.get("models"))
    if kind == "gateway" and not models:
        raise OrchestratorError(f"tracks[{name}] is a gateway track and needs models: [id, ...]")
    if kind != "gateway" and models:
        raise OrchestratorError(f"tracks[{name}]: models are only read by gateway tracks")
    command = _string(raw, "command")
    if kind == "local" and not command:
        raise OrchestratorError(f"tracks[{name}] is a local track and needs a command that writes {{{{answer}}}}")
    timeout = _number(raw, "timeout", 600.0, minimum=1.0)
    return {"name": name, "kind": kind, "deadline": deadline, "models": models,
            "command": command, "timeout": timeout, "model_label": _string(raw, "model")}


def load_tournament_file(path: Path) -> TournamentConfig:
    if not path.is_file():
        raise OrchestratorError(f"tournament file not found: {path.name}")
    text = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise OrchestratorError(f"invalid JSON in {path.name}: {exc}") from exc
    elif suffix in (".yaml", ".yml"):
        data = parse_tournament_yaml(text)
    else:
        raise OrchestratorError(f"unsupported tournament extension: {suffix} (json, yaml, yml)")
    if not isinstance(data, dict):
        raise OrchestratorError("tournament file must be an object")
    return validate_tournament(data)


def validate_tournament(data: dict[str, Any]) -> TournamentConfig:
    tournament_id = _string(data, "id")
    if tournament_id and not NAME_RE.match(tournament_id):
        raise OrchestratorError("field 'id' must match [A-Za-z0-9._-]{1,64}")
    spec = _string(data, "spec")
    if not spec:
        raise OrchestratorError("field 'spec' (path to the spec file, relative to the tournament file) is required")
    critic = data.get("critic") or {}
    if not isinstance(critic, dict):
        raise OrchestratorError("field 'critic' must be a map")
    critic_command = _string(critic, "command")
    if critic and not critic_command:
        raise OrchestratorError("critic.command is required when a critic block is present")
    critic_guard = _string(critic, "guard", "critic-guard")
    if critic_guard not in GUARDS:
        raise OrchestratorError(f"critic.guard must be one of {GUARDS}")
    raw_tracks = data.get("tracks")
    if not isinstance(raw_tracks, list) or not MIN_TRACKS <= len(raw_tracks) <= MAX_TRACKS:
        raise OrchestratorError(f"field 'tracks' must list {MIN_TRACKS}-{MAX_TRACKS} tracks (a tournament is designed for 4 or 5)")
    names: set[str] = set()
    tracks = [_validate_track(raw, index, names) for index, raw in enumerate(raw_tracks)]
    return TournamentConfig(
        tournament_id=tournament_id, spec=spec, workdir=_string(data, "workdir", "."),
        oracle_timeout=_number(data, "oracle_timeout", 120.0, minimum=1.0),
        compose_budget=_number(data, "compose_budget", 0, integer=True),
        critic_command=critic_command, critic_timeout=_number(critic, "timeout", 60.0, minimum=1.0),
        critic_guard=critic_guard, tracks=tracks,
    )


def parse_deadline(text: str, now: float) -> float:
    """'+30m' counted from open, or an absolute ISO-8601 timestamp (naive means UTC)."""
    match = RELATIVE_DEADLINE_RE.match(text.strip())
    if match:
        seconds = int(match.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[match.group(2)]
        return now + seconds
    raw = text.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        stamp = dt.datetime.fromisoformat(raw)
    except ValueError as exc:
        raise OrchestratorError(f"deadline {text!r} is neither +N[s|m|h|d] nor an ISO-8601 timestamp") from exc
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt.timezone.utc)
    return stamp.timestamp()


# ---------------------------------------------------------------- locked contract

def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_hashes(root: Path) -> dict[str, str]:
    """sha256 of every regular file under root by posix relative path (symlinks skipped).
    .git is skipped like make_copy skips it: the guard's own snapshot repo and its
    index refreshes are not contestant content."""
    out: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(name for name in dirnames if name != ".git" and not (Path(dirpath) / name).is_symlink())
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if path.is_symlink() or not path.is_file():
                continue
            out[path.relative_to(root).as_posix()] = sha256_file(path)
    return out


def resolve_in_workdir(workdir: Path, rel: str) -> Path:
    current = (workdir / rel).resolve()
    if not current.is_relative_to(workdir):
        raise OrchestratorError(f"contract file escapes the workdir: {rel}")
    return current


def compute_lock(spec_path: Path, spec: SpecBlueprint, workdir: Path, hidden_dir: Path | None) -> ContractLock:
    """Snapshot of everything the answers will be judged against."""
    hidden_root = hidden_dir.resolve() if hidden_dir is not None else None
    files: dict[str, str] = {}
    for rel in spec.backend_contract.files:
        current = resolve_in_workdir(workdir, rel)
        if current.exists() and not current.is_file():
            raise OrchestratorError(f"contract file is not a regular file: {rel}")
        if hidden_root is not None and current.is_relative_to(hidden_root):
            raise OrchestratorError(f"contract file {rel} is inside the hidden oracle dir")
        files[rel] = sha256_file(current) if current.is_file() else ""
    return ContractLock(
        spec_path=str(spec_path), spec_sha256=sha256_file(spec_path), workdir=str(workdir), files=files,
        hidden_dir=str(hidden_root) if hidden_root is not None else "",
        hidden=tree_hashes(hidden_root) if hidden_root is not None and hidden_root.is_dir() else {},
    )


def verify_lock(lock: ContractLock) -> None:
    """Recompute every locked hash; any difference is a ContractDrift."""
    spec_path, workdir = Path(lock.spec_path), Path(lock.workdir)
    drifted: list[str] = []
    if not spec_path.is_file() or sha256_file(spec_path) != lock.spec_sha256:
        drifted.append(f"spec:{spec_path.name}")
    for rel, digest in lock.files.items():
        current = resolve_in_workdir(workdir, rel)
        if (sha256_file(current) if current.is_file() else "") != digest:
            drifted.append(f"contract:{rel}")
    hidden_root = Path(lock.hidden_dir) if lock.hidden_dir else None
    now_hidden = tree_hashes(hidden_root) if hidden_root is not None and hidden_root.is_dir() else {}
    for rel in sorted(set(now_hidden) | set(lock.hidden)):
        if now_hidden.get(rel) != lock.hidden.get(rel):
            drifted.append(f"hidden:{rel}")
    if drifted:
        raise ContractDrift("locked backend contract drifted since open; refusing to judge: " + ", ".join(drifted))


def spec_for(t: Tournament) -> tuple[SpecBlueprint, Path | None]:
    """The spec to judge with, only after the locked contract is re-verified."""
    verify_lock(t.lock)
    hidden = Path(t.lock.hidden_dir) if t.lock.hidden_dir else None
    return load_spec(t.lock.spec_path), hidden


# ---------------------------------------------------------------- persistence

def state_path(arena_dir: Path, tournament_id: str) -> Path:
    return arena_dir / f"{tournament_id}{KEY_SUFFIX}"


def tournament_dir(arena_dir: Path, t: Tournament) -> Path:
    return arena_dir / t.tournament_id


def inbox_dir(arena_dir: Path, t: Tournament, track: Track) -> Path:
    return tournament_dir(arena_dir, t) / "inbox" / track.name


def prompt_path(arena_dir: Path, t: Tournament) -> Path:
    return tournament_dir(arena_dir, t) / "prompt.txt"


def local_answer_path(arena_dir: Path, t: Tournament, track: Track) -> Path:
    return tournament_dir(arena_dir, t) / "local" / track.name / "answer.txt"


def eligible(entrant: Entrant) -> bool:
    return (entrant.oracle_pass and not entrant.discarded and not entrant.late
            and entrant.critic_pass and not entrant.critic_modified)


def salvage_queue(t: Tournament) -> list[str]:
    """Answers a human may edit and re-judge: not discarded, not late, not a winner."""
    if t.status != "salvage":
        return []
    return [entrant.label for entrant in t.entrants if not entrant.discarded and not entrant.late]


def blind_view(t: Tournament, now: float | None = None) -> dict[str, Any]:
    """Everything except the label -> model mapping: entrant models, the inbox stems
    (a stem IS the model name for external/human tracks) and the local model_label.
    A gateway track keeps its candidate list, like arena_battle: the set is public,
    which label is which is not."""
    view = asdict(t)
    for entrant in view["entrants"]:
        entrant.pop("model")
        entrant["eligible"] = eligible(next(e for e in t.entrants if e.label == entrant["label"]))
    for track in view["tracks"]:
        track["remaining_s"] = round(track["deadline_epoch"] - (now or time.time()), 1)
        track["ingested_count"] = len(track.pop("ingested"))
        track["model_label"] = ""
    view["salvage_queue"] = salvage_queue(t)
    return view


def reveal_view(t: Tournament) -> dict[str, Any]:
    """Full state with model names, once the tournament is decided; until then it stays blind."""
    if t.status != "decided":
        return blind_view(t)
    view = asdict(t)
    for entrant, original in zip(view["entrants"], t.entrants):
        entrant["eligible"] = eligible(original)
    view["salvage_queue"] = salvage_queue(t)
    return view


def save(t: Tournament, arena_dir: Path) -> Path:
    arena_dir.mkdir(parents=True, exist_ok=True)
    state_path(arena_dir, t.tournament_id).write_text(json.dumps(asdict(t), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    blind = arena_dir / f"{t.tournament_id}.json"
    blind.write_text(json.dumps(blind_view(t), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return blind


def load(tournament_id: str, arena_dir: Path) -> Tournament:
    if not NAME_RE.match(tournament_id):
        raise OrchestratorError(f"bad tournament id: {tournament_id!r}")
    path = state_path(arena_dir, tournament_id)
    if not path.is_file():
        raise OrchestratorError(f"unknown tournament: {tournament_id}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        lock = ContractLock(**data.pop("lock"))
        tracks = [Track(**track) for track in data.pop("tracks")]
        entrants = [Entrant(**entrant) for entrant in data.pop("entrants")]
        return Tournament(lock=lock, tracks=tracks, entrants=entrants, **data)
    except (json.JSONDecodeError, TypeError, KeyError) as exc:
        raise OrchestratorError(f"tournament state is unreadable: {tournament_id}: {exc}") from exc


def list_tournaments(arena_dir: Path) -> list[dict[str, Any]]:
    """Summaries, newest first; an unreadable state is listed with its error, never hidden."""
    out: list[dict[str, Any]] = []
    for path in sorted(arena_dir.glob(f"*{KEY_SUFFIX}"), key=lambda p: p.stat().st_mtime, reverse=True) if arena_dir.is_dir() else []:
        summary: dict[str, Any] = {"id": path.name[: -len(KEY_SUFFIX)]}
        try:
            t = load(summary["id"], arena_dir)
        except OrchestratorError as exc:
            summary["error"] = str(exc)
            out.append(summary)
            continue
        summary.update(status=t.status, spec_id=t.spec_id, task_class=t.task_class, opened_at=t.opened_at,
                       closed_at=t.closed_at, winner_label=t.winner_label, picked_by=t.picked_by,
                       salvaged=t.salvaged, entrants=len(t.entrants),
                       tracks=[{"name": tr.name, "kind": tr.kind, "status": tr.status,
                                "deadline": tr.deadline, "deadline_epoch": tr.deadline_epoch} for tr in t.tracks])
        out.append(summary)
    return out


def find_track(t: Tournament, name: str) -> Track:
    for track in t.tracks:
        if track.name == name:
            return track
    raise OrchestratorError(f"unknown track {name!r}; tracks: {[tr.name for tr in t.tracks]}")


def next_label(t: Tournament) -> str:
    used = {entrant.label for entrant in t.entrants}
    for letter in string.ascii_uppercase:
        if letter not in used:
            return letter
    raise OrchestratorError(f"no blind label left ({MAX_ENTRANTS} entrants max)")


def refresh_track_status(t: Tournament, track: Track) -> None:
    own = [entrant for entrant in t.entrants if entrant.track == track.name]
    if any(not entrant.late for entrant in own):
        track.status = "judged"
    elif own:
        track.status = "late"


# ---------------------------------------------------------------- open

def open_tournament(tournament_file: str | Path, arena_dir: Path, tournament_id: str = "") -> Tournament:
    path = Path(tournament_file).resolve()
    config = load_tournament_file(path)
    spec_path = (path.parent / config.spec).resolve()
    workdir = (path.parent / config.workdir).resolve()
    if not workdir.is_dir():
        raise OrchestratorError(f"workdir not found: {workdir}")
    spec = load_spec(spec_path)
    hidden = (spec_path.parent / spec.oracle.hidden_dir).resolve() if spec.oracle.hidden_dir else None
    lock = compute_lock(spec_path, spec, workdir, hidden)
    arena.check_oracle_strength(spec, workdir, hidden, config.oracle_timeout)
    tid = tournament_id or config.tournament_id or arena.new_battle_id(spec, [path.stem])
    if not NAME_RE.match(tid):
        raise OrchestratorError(f"tournament id must match [A-Za-z0-9._-]{{1,64}}: {tid!r}")
    if state_path(arena_dir, tid).exists():
        raise OrchestratorError(f"tournament already exists: {tid}")
    if config.critic_command and config.critic_guard == "critic-guard" and not CRITIC_GUARD.is_file():
        raise OrchestratorError(f"critic.guard=critic-guard needs {CRITIC_GUARD}; use guard: hash")
    now = time.time()
    t = Tournament(
        tournament_id=tid, status="open", task_class=spec.task_class, spec_id=spec.id, opened_at=now, lock=lock,
        oracle_timeout=config.oracle_timeout, compose_budget=config.compose_budget,
        critic_command=config.critic_command, critic_timeout=config.critic_timeout, critic_guard=config.critic_guard,
        tracks=[Track(
            name=raw["name"], kind=raw["kind"], deadline=raw["deadline"], deadline_epoch=parse_deadline(raw["deadline"], now),
            models=list(raw["models"]), command=raw["command"], timeout=raw["timeout"], model_label=raw["model_label"],
        ) for raw in config.tracks],
    )
    tournament_dir(arena_dir, t).mkdir(parents=True, exist_ok=True)  # prompt.txt lives there, inbox or not
    for track in t.tracks:
        if track.kind in INBOX_KINDS:
            inbox_dir(arena_dir, t, track).mkdir(parents=True, exist_ok=True)
    prompt_path(arena_dir, t).write_text(arena.prompt_text(spec, workdir) + "\n", encoding="utf-8")
    save(t, arena_dir)
    return t


# ---------------------------------------------------------------- critic pass

def judged_text(entrant: Entrant) -> str:
    """The text the oracle saw: a repaired gateway answer is the part after the REPAIR marker."""
    return entrant.answer.split(REPAIR_MARKER)[-1]


def _guard_snapshot(copy: Path) -> str:
    """git init + one commit so every file is tracked: the guard's drift is `git status --porcelain`,
    and an untracked file whose content changes shows the same `??` line before and after."""
    git = lambda *args: subprocess.run(  # noqa: E731
        ["git", "-C", str(copy), "-c", "user.name=arena-orc", "-c", "user.email=arena@oracfit.invalid", *args],
        capture_output=True, text=True, check=False)
    for args in (("init", "-q"), ("add", "-A", "-f"), ("commit", "-q", "--allow-empty", "--no-verify", "-m", "arena snapshot")):
        proc = git(*args)
        if proc.returncode != 0:
            return f"guard_unavailable: git {args[0]} failed: {proc.stderr.strip()[-200:]}"
    return ""


def run_under_critic_guard(t: Tournament, entrant: Entrant, copy: Path) -> tuple[bool, str, int]:
    """bash bin/critic-guard.sh run --target <copy> --task arena-<id>-<label> -- bash -c <critic>.
    The caller already made the git snapshot (see _guard_snapshot). Exit 0 = clean;
    1 = critic failed (its output is in the tail); 4/5 = the copy changed;
    124 = budget blown; 2/3 = the guard itself is broken or misused (never approved)."""
    if not (copy / ".git").is_dir() and _guard_snapshot(copy):
        return False, "guard_unavailable: git snapshot failed", 2
    budget = str(max(1, int(t.critic_timeout)))
    task = f"arena-{t.tournament_id}-{entrant.label}"[:64]
    env = {**os.environ, "ORACFIT_GUARD_POLL_S": os.environ.get("ORACFIT_GUARD_POLL_S", "0.5")}
    command = ["bash", str(CRITIC_GUARD), "run", "--target", str(copy), "--task", task, "--budget", budget,
               "--", "bash", "-c", t.critic_command]
    try:
        proc = subprocess.run(command, cwd=copy, capture_output=True, text=True, check=False,
                              timeout=t.critic_timeout + 120, env=env)
    except subprocess.TimeoutExpired:
        return False, "critic_guard_timeout", 124
    except OSError as exc:
        return False, f"guard_unavailable: {exc}", 2
    tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-TAIL_LINES:])
    return proc.returncode == 0, tail, proc.returncode


def run_critic_pass(t: Tournament, spec: SpecBlueprint, workdir: Path, hidden: Path | None,
                    text: str, entrant: Entrant) -> CriticResult:
    """Review one oracle passer on a fresh copy with the answer applied, inside a read-only window."""
    if not t.critic_command:
        return CriticResult(True, False, "", "none")
    with tempfile.TemporaryDirectory() as tmp:
        copy = arena.make_copy(workdir, Path(tmp) / "work", hidden)
        _, error = arena.apply_answer(text, spec, workdir, copy)
        if error:
            return CriticResult(False, False, f"critic_skipped:{error}", "none")
        arena.overlay_hidden(hidden, copy)
        if t.critic_guard == "critic-guard":
            failure = _guard_snapshot(copy)
            if failure:
                return CriticResult(False, False, failure, "critic-guard")
        before = tree_hashes(copy)
        if t.critic_guard == "critic-guard":
            approved, tail, _rc = run_under_critic_guard(t, entrant, copy)
            guard = "critic-guard"
        else:
            approved, tail = arena.run_oracle(t.critic_command, copy, t.critic_timeout)
            guard = "hash"
        modified = tree_hashes(copy) != before
        if modified:
            tail = f"{tail}\n[read-only window] the critic modified the contestant copy".strip()
        return CriticResult(approved=approved and not modified, modified=modified, tail=tail, guard=guard)


def wrap_entrant(t: Tournament, spec: SpecBlueprint, workdir: Path, hidden: Path | None,
                 base: arena.Contestant, judged: str, track: Track, late: bool, arrived_at: float) -> Entrant:
    """Turn an arena_battle verdict into a track entrant: path touchers are discarded, passers meet the critic."""
    entrant = Entrant(**asdict(base), track=track.name, late=late, arrived_at=arrived_at)
    if entrant.reason.startswith(PATH_REFUSALS):
        entrant.discarded = True
    if entrant.oracle_pass and not entrant.discarded:
        result = run_critic_pass(t, spec, workdir, hidden, judged, entrant)
        entrant.critic_pass, entrant.critic_tail = result.approved, result.tail
        entrant.critic_modified, entrant.critic_guard = result.modified, result.guard
        if result.modified:
            log_event("arena_critic_violation", tournament=t.tournament_id, track=track.name, label=entrant.label,
                      guard=result.guard)
    return entrant


def judge_text(t: Tournament, spec: SpecBlueprint, workdir: Path, hidden: Path | None, label: str, model: str,
               text: str, track: Track, late: bool, arrived_at: float) -> Entrant:
    """Judge an answer that arrived as text (inbox file or local runner): same oracle, no repair round."""
    reply = arena.ChatResult(model=model, text=text, routed_via=model, latency_ms=0, rerouted=False)
    base = arena.judge_contestant(label, model, reply, spec, workdir, t.oracle_timeout, hidden)
    return wrap_entrant(t, spec, workdir, hidden, base, text, track, late, arrived_at)


def new_entrant(t: Tournament, arena_dir: Path, entrant: Entrant, track: Track) -> None:
    t.entrants.append(entrant)
    refresh_track_status(t, track)
    log_event("arena_answer_judged", tournament=t.tournament_id, track=track.name, label=entrant.label,
              late=entrant.late, oracle_pass=entrant.oracle_pass, critic_pass=entrant.critic_pass,
              discarded=entrant.discarded, reason=entrant.reason)


# ---------------------------------------------------------------- ingest / run-track

def ingest(t: Tournament, arena_dir: Path) -> Tournament:
    """Pull every new inbox file (external and human tracks); files after the deadline are judged late."""
    if t.status != "open":
        raise OrchestratorError(f"tournament is {t.status}, not open: nothing is ingested after close")
    spec, hidden = spec_for(t)
    workdir = Path(t.lock.workdir)
    for track in t.tracks:
        if track.kind not in INBOX_KINDS:
            continue
        for file in sorted(inbox_dir(arena_dir, t, track).glob("*.txt")):
            if file.stem in track.ingested:
                continue
            if not NAME_RE.match(file.stem):
                track.note = f"skipped:{file.name} (name must match [A-Za-z0-9._-]{1,64})"
                continue
            if len(t.entrants) >= MAX_ENTRANTS:
                track.note = f"no blind label left ({MAX_ENTRANTS} entrants max)"
                break
            arrived_at = file.stat().st_mtime
            text = file.read_text(encoding="utf-8", errors="replace")
            late = arrived_at > track.deadline_epoch
            entrant = judge_text(t, spec, workdir, hidden, next_label(t), file.stem, text, track, late, arrived_at)
            track.ingested.append(file.stem)
            new_entrant(t, arena_dir, entrant, track)
    save(t, arena_dir)
    return t


def render_local_command(t: Tournament, track: Track, arena_dir: Path, answer: Path) -> str:
    """Placeholders are literal {prompt}, {answer}, {spec}, {workdir} (no str.format: shell braces stay)."""
    replacements = {"{prompt}": str(prompt_path(arena_dir, t)), "{answer}": str(answer),
                    "{spec}": t.lock.spec_path, "{workdir}": t.lock.workdir}
    command = track.command
    for key, value in replacements.items():
        command = command.replace(key, value)
    return command


def run_local_track(t: Tournament, track: Track, arena_dir: Path, spec: SpecBlueprint,
                    workdir: Path, hidden: Path | None) -> None:
    answer = local_answer_path(arena_dir, t, track)
    answer.parent.mkdir(parents=True, exist_ok=True)
    if answer.exists():
        answer.unlink()
    command = render_local_command(t, track, arena_dir, answer)
    started = time.time()  # the arrival of a run-track is the start of the run, not the end
    proc = subprocess.Popen(["bash", "-c", command], cwd=workdir, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, start_new_session=True)
    try:
        out, err = proc.communicate(timeout=track.timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)  # what the runner started must not outlive it
        proc.communicate()
        track.note = f"local_command_timeout:{track.timeout:g}s"
        log_event("arena_local_track_failed", tournament=t.tournament_id, track=track.name, note=track.note)
        return
    if proc.returncode != 0:
        tail = "\n".join((out + err).splitlines()[-TAIL_LINES:])
        track.note = f"local_command_failed:rc={proc.returncode}:{tail}"[:400]
    if not answer.is_file():
        track.note = track.note or "no_answer_file"
        log_event("arena_local_track_failed", tournament=t.tournament_id, track=track.name, note=track.note)
        return
    track.note = ""
    text = answer.read_text(encoding="utf-8", errors="replace")
    late = started > track.deadline_epoch
    entrant = judge_text(t, spec, workdir, hidden, next_label(t), track.model_label or track.name, text, track, late, started)
    new_entrant(t, arena_dir, entrant, track)


def run_gateway_track(t: Tournament, track: Track, arena_dir: Path, spec: SpecBlueprint,
                      workdir: Path, hidden: Path | None, gateway: Gateway, telemetry_dir: Path | None) -> None:
    models = sorted(set(track.models))
    arena.preflight_models(gateway, models)
    prompts = {}
    for model in models:
        composed = arena.compose_for(spec, model, t.compose_budget, workdir, str(telemetry_dir) if telemetry_dir else None) \
            if t.compose_budget else None
        prompts[model] = arena.build_prompt(spec, workdir, composed)
    started = time.time()
    answers = arena.collect_answers(gateway, models, prompts)
    for model in models:
        label = next_label(t)
        base = arena.judge_contestant(label, model, answers[model], spec, workdir, t.oracle_timeout, hidden,
                                      gateway, prompts[model])
        entrant = wrap_entrant(t, spec, workdir, hidden, base, judged_text(base), track,
                               started > track.deadline_epoch, started)
        new_entrant(t, arena_dir, entrant, track)


def run_track(t: Tournament, track_name: str, arena_dir: Path, gateway: Gateway | None = None,
              telemetry_dir: Path | None = None) -> Tournament:
    """Run a gateway or local track now. Inbox tracks are not run: they are ingested."""
    if t.status != "open":
        raise OrchestratorError(f"tournament is {t.status}, not open")
    track = find_track(t, track_name)
    if track.kind not in RUNNABLE_KINDS:
        raise OrchestratorError(f"track {track_name!r} is {track.kind}: drop answer files into inbox/{track_name}/ and run ingest")
    if track.status != "waiting":
        raise OrchestratorError(f"track {track_name!r} already ran ({track.status}); open a new tournament to run it again")
    if track.kind == "gateway" and gateway is None:
        raise OrchestratorError("a gateway track needs a gateway (--base-url, FreeLLMAPI loopback)")
    spec, hidden = spec_for(t)
    workdir = Path(t.lock.workdir)
    if track.kind == "gateway" and gateway is not None:
        run_gateway_track(t, track, arena_dir, spec, workdir, hidden, gateway, telemetry_dir)
    else:
        run_local_track(t, track, arena_dir, spec, workdir, hidden)
    save(t, arena_dir)
    return t


# ---------------------------------------------------------------- settle / pick / salvage

def settle(t: Tournament) -> None:
    passers = [entrant for entrant in t.entrants if eligible(entrant)]
    if len(passers) == 1:
        t.status, t.winner_label, t.picked_by = "decided", passers[0].label, "oracle"
    elif passers:
        t.status = "needs_pick"
    else:
        t.status = "salvage"


def to_record(t: Tournament, entrant: Entrant, run_suffix: str = "") -> RunRecord:
    won = entrant.label == t.winner_label
    picked = t.picked_by in arena.JUDGES
    clean_pass = entrant.oracle_pass and not entrant.late and entrant.critic_pass and not entrant.critic_modified
    trace: dict[str, Any] = {}
    if not clean_pass:
        trace = {"reason": entrant.reason or ("late" if entrant.late else ""), "late": entrant.late,
                 "oracle_tail": entrant.oracle_tail, "critic_tail": entrant.critic_tail}
    return RunRecord(
        run_id=f"{t.tournament_id}-{entrant.label}{run_suffix}", task_class=t.task_class, model=entrant.model,
        model_size_b=arena.model_size_b(entrant.model), hardware_tier=entrant.track, oracle_pass=entrant.oracle_pass,
        latency_ms=entrant.latency_ms, salvage_pick=picked and won, lost_battle=not won, failure_trace=trace,
    )


def record_tournament(t: Tournament, telemetry_dir: Path | None, include_eligible: bool = True) -> int:
    """Write one RunRecord per entrant (track name in hardware_tier); discarded answers are never recorded."""
    written = 0
    for entrant in t.entrants:
        if entrant.discarded or entrant.recorded or (not include_eligible and eligible(entrant)):
            continue
        record_run(to_record(t, entrant), telemetry_dir)
        entrant.recorded = True
        written += 1
    return written


def close(t: Tournament, arena_dir: Path, telemetry_dir: Path | None = None) -> Tournament:
    """Judge everything that arrived, mark the rest missing, settle. Never runs or waits for a track."""
    if t.status != "open":
        raise OrchestratorError(f"tournament is {t.status}, not open")
    ingest(t, arena_dir)
    for track in t.tracks:
        if track.status == "waiting":
            track.status = "missing"
    settle(t)
    t.closed_at = time.time()
    record_tournament(t, telemetry_dir, include_eligible=t.status != "needs_pick")
    save(t, arena_dir)
    return t


def pick(t: Tournament, label: str, by: str, arena_dir: Path, telemetry_dir: Path | None = None) -> Tournament:
    if by not in arena.JUDGES:
        raise OrchestratorError(f"--by must be one of {arena.JUDGES}")
    if t.status != "needs_pick":
        raise OrchestratorError(f"tournament is {t.status}, not needs_pick")
    passers = sorted(entrant.label for entrant in t.entrants if eligible(entrant))
    if label not in passers:
        raise OrchestratorError(f"label {label!r} is not an eligible passer; choose from {passers}")
    t.status, t.winner_label, t.picked_by = "decided", label, by
    record_tournament(t, telemetry_dir)
    save(t, arena_dir)
    return t


def salvage(t: Tournament, label: str, by: str, answer_text: str, arena_dir: Path,
            telemetry_dir: Path | None = None) -> Tournament:
    """Re-judge an edited answer against the locked contract; a pass wins as a salvage pick."""
    if by not in arena.JUDGES:
        raise OrchestratorError(f"--by must be one of {arena.JUDGES}")
    if t.status != "salvage":
        raise OrchestratorError(f"tournament is {t.status}, not salvage")
    queue = salvage_queue(t)
    if label not in queue:
        raise OrchestratorError(f"label {label!r} is not in the salvage queue {queue}")
    if not answer_text.strip():
        raise OrchestratorError("the salvage answer is empty")
    spec, hidden = spec_for(t)
    workdir = Path(t.lock.workdir)
    entrant = next(e for e in t.entrants if e.label == label)
    attempt = dict(entrant.salvage)
    attempt["attempts"] = int(attempt.get("attempts", 0)) + 1
    attempt["answer"] = answer_text[: arena.ANSWER_KEEP_CHARS]
    reply = arena.ChatResult(model=entrant.model, text=answer_text, routed_via=entrant.model, latency_ms=0, rerouted=False)
    fresh = arena.judge_contestant(label, entrant.model, reply, spec, workdir, t.oracle_timeout, hidden)
    discarded = fresh.reason.startswith(PATH_REFUSALS)
    result = run_critic_pass(t, spec, workdir, hidden, answer_text, entrant) if fresh.oracle_pass and not discarded \
        else CriticResult(True, False, "", "none")
    attempt.update(diff=fresh.diff, oracle_pass=fresh.oracle_pass, reason=fresh.reason, oracle_tail=fresh.oracle_tail,
                   discarded=discarded, critic_pass=result.approved, critic_modified=result.modified, critic_tail=result.tail)
    entrant.salvage = attempt
    if not (fresh.oracle_pass and not discarded and result.approved):
        log_event("arena_salvage_failed", tournament=t.tournament_id, track=entrant.track, label=label,
                  reason=fresh.reason, critic_pass=result.approved)
        save(t, arena_dir)
        return t
    entrant.answer, entrant.diff, entrant.oracle_tail = attempt["answer"], fresh.diff, fresh.oracle_tail
    entrant.oracle_pass, entrant.reason = True, "salvage_pass"
    entrant.critic_pass, entrant.critic_tail, entrant.critic_modified = result.approved, result.tail, result.modified
    t.status, t.winner_label, t.picked_by, t.salvaged = "decided", label, by, True
    record_run(to_record(t, entrant, run_suffix="-salvage"), telemetry_dir)
    save(t, arena_dir)
    return t


# ---------------------------------------------------------------- atomic salvage

@dataclass
class AtomicBoard:
    """Everything a composition is built from, read once per command."""
    spec: SpecBlueprint
    hidden: Path | None
    workdir: Path
    base: dict[str, str]
    extractions: list[atomic.Extraction]
    slots: list[atomic.Slot]


def donor_labels(t: Tournament) -> list[str]:
    """Who may donate atoms: every judged answer that was not discarded and was not late.
    A path toucher (discarded) never donates, and a late answer cannot win by proxy."""
    return sorted(entrant.label for entrant in t.entrants if not entrant.discarded and not entrant.late)


def atomic_board(t: Tournament) -> AtomicBoard:
    spec, hidden = spec_for(t)  # verifies the locked contract first
    workdir = Path(t.lock.workdir)
    base: dict[str, str] = {}
    for rel in spec.backend_contract.files:
        path = resolve_in_workdir(workdir, rel)
        if path.is_file():
            base[rel] = path.read_text(encoding="utf-8", errors="replace")
    by_label = {entrant.label: entrant for entrant in t.entrants}
    extractions = [atomic.extract(label, judged_text(by_label[label]), base, spec.backend_contract.files)
                   for label in donor_labels(t)]
    return AtomicBoard(spec=spec, hidden=hidden, workdir=workdir, base=base, extractions=extractions,
                       slots=atomic.build_slots(base, extractions))


def atomic_view(t: Tournament) -> dict[str, Any]:
    """Blind slot board for a human: labels and previews only, never a model name."""
    board = atomic_board(t)
    return {
        "tournament_id": t.tournament_id, "status": t.status, "donors": donor_labels(t),
        "skipped": {extraction.label: extraction.skipped for extraction in board.extractions if extraction.skipped},
        "slots": [{"slot_id": slot.slot_id, "paths": slot.paths,
                   "alternatives": [{"alt_id": alt.alt_id, "labels": alt.labels, "atoms": len(alt.atoms),
                                     "preview": alt.preview} for alt in slot.alternatives]}
                  for slot in board.slots],
    }


def _require_salvage(t: Tournament) -> None:
    if t.status != "salvage":
        raise OrchestratorError(f"tournament is {t.status}, not salvage")


def _known_failures(t: Tournament) -> set[str]:
    """Diffs already judged and lost: re-running the oracle on them proves nothing new."""
    known = {entrant.diff for entrant in t.entrants if entrant.diff and not eligible(entrant)}
    known.update(c["diff"] for c in t.composites if c.get("diff") and not c.get("eligible"))
    return known


def judge_composite(t: Tournament, board: AtomicBoard, choices: dict[str, str], origin: str, plan: str,
                    by: str) -> dict[str, Any]:
    """Render a composition as an ordinary answer and judge it like any other: path checks,
    the spec oracle on a fresh copy with the hidden overlay, then the read-only critic."""
    if len(t.composites) >= MAX_COMPOSITES:
        raise OrchestratorError(f"this tournament already holds {MAX_COMPOSITES} compositions")
    choices = atomic.validate_choices(board.slots, choices)
    text = atomic.render_answer(board.base, atomic.chosen_atoms(board.slots, choices))
    composite_id = f"K{len(t.composites) + 1}"
    reply = arena.ChatResult(model="composite", text=text, routed_via="composite", latency_ms=0, rerouted=False)
    fresh = arena.judge_contestant(composite_id, "composite", reply, board.spec, board.workdir, t.oracle_timeout, board.hidden)
    discarded = fresh.reason.startswith(PATH_REFUSALS)
    critic = CriticResult(True, False, "", "none")
    if fresh.oracle_pass and not discarded:
        critic = run_critic_pass(t, board.spec, board.workdir, board.hidden, text, Entrant(label=composite_id, model="composite"))
    record = {
        "composite_id": composite_id, "origin": origin, "plan": plan, "by": by, "choices": choices,
        "donors": atomic.donors(board.slots, choices), "answer": text[: arena.ANSWER_KEEP_CHARS],
        "diff": fresh.diff, "oracle_pass": fresh.oracle_pass, "reason": fresh.reason, "oracle_tail": fresh.oracle_tail,
        "discarded": discarded, "critic_pass": critic.approved, "critic_modified": critic.modified,
        "critic_tail": critic.tail, "critic_guard": critic.guard, "created_at": time.time(),
    }
    record["eligible"] = bool(fresh.oracle_pass and not discarded and critic.approved and not critic.modified)
    t.composites.append(record)
    log_event("arena_composite_judged", tournament=t.tournament_id, composite=composite_id, origin=origin, plan=plan,
              donors=record["donors"], oracle_pass=fresh.oracle_pass, eligible=record["eligible"], reason=fresh.reason)
    return record


def _existing(t: Tournament, board: AtomicBoard, choices: dict[str, str]) -> dict[str, Any] | None:
    full = atomic.validate_choices(board.slots, choices)
    return next((c for c in t.composites if c["choices"] == full), None)


def compose(t: Tournament, choices: dict[str, str], by: str, arena_dir: Path) -> tuple[Tournament, dict[str, Any]]:
    """Judge one composition a human (or opus) chose slot by slot. Proposal only: nothing is decided."""
    if by not in arena.JUDGES:
        raise OrchestratorError(f"--by must be one of {arena.JUDGES}")
    _require_salvage(t)
    board = atomic_board(t)
    if not board.slots:
        raise OrchestratorError("no answer holds an atom that applies to the locked base")
    if all(alt == atomic.BASE for alt in atomic.validate_choices(board.slots, choices).values()):
        raise OrchestratorError("the composition is the untouched base; choose at least one alternative")
    record = _existing(t, board, choices) or judge_composite(t, board, choices, "human", "manual", by)
    save(t, arena_dir)
    return t, record


def auto_salvage(t: Tournament, arena_dir: Path, budget: int = DEFAULT_AUTO_BUDGET,
                 keep_going: bool = False) -> tuple[Tournament, list[dict[str, Any]]]:
    """Judge the most promising compositions (lib_atomic_salvage.candidate_choices) until one is
    eligible or the budget of oracle runs is spent. Compositions whose diff already lost are skipped
    without an oracle run. Proposals only: compose-accept decides."""
    _require_salvage(t)
    if not 1 <= budget <= MAX_AUTO_BUDGET:
        raise OrchestratorError(f"--budget must be between 1 and {MAX_AUTO_BUDGET}")
    board = atomic_board(t)
    judged: list[dict[str, Any]] = []
    if not board.slots:
        log_event("arena_auto_salvage_empty", tournament=t.tournament_id)
        save(t, arena_dir)
        return t, judged
    known = _known_failures(t)
    for plan, choices in atomic.candidate_choices(board.slots, donor_labels(t)):
        if len(judged) >= budget:
            break
        if _existing(t, board, choices) is not None:
            continue
        text = atomic.render_answer(board.base, atomic.chosen_atoms(board.slots, choices))
        with tempfile.TemporaryDirectory() as tmp:
            copy = arena.make_copy(board.workdir, Path(tmp) / "work")
            diff, _ = arena.apply_answer(text, board.spec, board.workdir, copy)
        if diff in known:
            continue
        record = judge_composite(t, board, choices, "auto", plan, "auto")
        judged.append(record)
        known.add(record["diff"])
        save(t, arena_dir)
        if record["eligible"] and not keep_going:
            break
    log_event("arena_auto_salvage", tournament=t.tournament_id, judged=len(judged),
              eligible=[c["composite_id"] for c in judged if c["eligible"]])
    save(t, arena_dir)
    return t, judged


def donor_record(t: Tournament, entrant: Entrant, composite_id: str) -> RunRecord:
    """A donor's own answer failed, but its atoms are part of the accepted composition:
    one more run with salvage_pick=true (Auto Mode counts it as half a win)."""
    return RunRecord(
        run_id=f"{t.tournament_id}-{entrant.label}-atomic-{composite_id}", task_class=t.task_class, model=entrant.model,
        model_size_b=arena.model_size_b(entrant.model), hardware_tier=entrant.track, oracle_pass=False,
        latency_ms=0, salvage_pick=True, lost_battle=False, failure_trace={},
    )


def accept_composite(t: Tournament, composite_id: str, by: str, arena_dir: Path,
                     telemetry_dir: Path | None = None) -> Tournament:
    """Decide the tournament with an eligible composition. The lock is re-verified first."""
    if by not in arena.JUDGES:
        raise OrchestratorError(f"--by must be one of {arena.JUDGES}")
    _require_salvage(t)
    if not COMPOSITE_RE.match(composite_id):
        raise OrchestratorError(f"bad composition id: {composite_id!r}")
    record = next((c for c in t.composites if c["composite_id"] == composite_id), None)
    if record is None:
        raise OrchestratorError(f"unknown composition: {composite_id}")
    if not record["eligible"]:
        raise OrchestratorError(f"composition {composite_id} did not pass the oracle and the critic")
    verify_lock(t.lock)
    t.status, t.winner_label, t.picked_by, t.salvaged = "decided", composite_id, by, True
    record["accepted_by"] = by
    by_label = {entrant.label: entrant for entrant in t.entrants}
    for label in record["donors"]:
        record_run(donor_record(t, by_label[label], composite_id), telemetry_dir)
    log_event("arena_composite_accepted", tournament=t.tournament_id, composite=composite_id, by=by, donors=record["donors"])
    save(t, arena_dir)
    return t


def parse_choices(pairs: list[str]) -> dict[str, str]:
    """--choose SLOT=ALT, repeated. Split at the first '=': an alternative id may hold '=' (A=C),
    a slot id does not (use --choices-file for a contract path that contains '=')."""
    out: dict[str, str] = {}
    for pair in pairs:
        slot_id, sep, alt = pair.partition("=")
        if not sep or not slot_id or not alt:
            raise OrchestratorError(f"--choose expects SLOT=ALT, got {pair!r}")
        out[slot_id] = alt
    return out


# ---------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="arena_orchestrator", description="Time-flexible multi-track blind tournament judged by the spec oracle.")
    parser.add_argument("--arena-dir", default=str(DEFAULT_ARENA_DIR), help="where tournaments live (default .dispatch/arena)")
    parser.add_argument("--telemetry-dir", default=None, help="local telemetry dir (default .dispatch/telemetry)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    open_p = sub.add_parser("open", help="lock the contract and open the lanes")
    open_p.add_argument("tournament_file")
    open_p.add_argument("--id", default="", help="tournament id (default: the file's id, else generated)")
    for name, help_text in (("status", "blind view + per-track deadlines"), ("ingest", "pull inbox files and judge them"),
                            ("close", "judge what arrived, mark the rest missing, settle")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("tournament_id")
    run_p = sub.add_parser("run-track", help="run a gateway or local track now")
    run_p.add_argument("tournament_id")
    run_p.add_argument("track")
    run_p.add_argument("--base-url", default="http://127.0.0.1:3001", help="FreeLLMAPI gateway (loopback only)")
    run_p.add_argument("--allowlist", default=str(arena.DEFAULT_ALLOWLIST), help="providers allowed on the free path")
    pick_p = sub.add_parser("pick", help="decide between several passers, blind")
    pick_p.add_argument("tournament_id")
    pick_p.add_argument("label")
    pick_p.add_argument("--by", required=True, choices=arena.JUDGES)
    salvage_p = sub.add_parser("salvage", help="re-judge an edited answer against the locked contract")
    salvage_p.add_argument("tournament_id")
    salvage_p.add_argument("label")
    salvage_p.add_argument("--answer-file", required=True)
    salvage_p.add_argument("--by", required=True, choices=arena.JUDGES)
    atoms_p = sub.add_parser("atoms", help="blind slot board: every answer split into atoms, grouped into slots")
    atoms_p.add_argument("tournament_id")
    auto_p = sub.add_parser("auto-salvage", help="judge the most promising atom compositions within a budget")
    auto_p.add_argument("tournament_id")
    auto_p.add_argument("--budget", type=int, default=DEFAULT_AUTO_BUDGET,
                        help=f"oracle runs to spend (1-{MAX_AUTO_BUDGET}, default {DEFAULT_AUTO_BUDGET})")
    auto_p.add_argument("--keep-going", action="store_true", help="do not stop at the first eligible composition")
    compose_p = sub.add_parser("compose", help="judge one composition chosen slot by slot")
    compose_p.add_argument("tournament_id")
    compose_p.add_argument("--choose", action="append", default=[], metavar="SLOT=ALT",
                           help="alternative for a slot (repeat; slots left out keep the base)")
    compose_p.add_argument("--choices-file", default="", help="JSON object {slot_id: alt_id}")
    compose_p.add_argument("--by", required=True, choices=arena.JUDGES)
    accept_p = sub.add_parser("compose-accept", help="decide the tournament with an eligible composition")
    accept_p.add_argument("tournament_id")
    accept_p.add_argument("composite_id")
    accept_p.add_argument("--by", required=True, choices=arena.JUDGES)
    return parser


def cmd_atomic(args: argparse.Namespace, arena_dir: Path, telemetry_dir: Path | None) -> dict[str, Any]:
    t = load(args.tournament_id, arena_dir)
    if args.cmd == "atoms":
        return {"event": "arena_atoms", **atomic_view(t)}
    if args.cmd == "auto-salvage":
        t, judged = auto_salvage(t, arena_dir, args.budget, args.keep_going)
        return {"event": "arena_auto_salvage", "judged": [c["composite_id"] for c in judged], **blind_view(t)}
    if args.cmd == "compose":
        choices = parse_choices(args.choose)
        if args.choices_file:
            loaded = json.loads(Path(args.choices_file).read_text(encoding="utf-8"))
            if not isinstance(loaded, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in loaded.items()):
                raise OrchestratorError("--choices-file must hold a JSON object of strings")
            choices = {**loaded, **choices}
        t, record = compose(t, choices, args.by, arena_dir)
        return {"event": "arena_compose", "composite": record["composite_id"], **blind_view(t)}
    t = accept_composite(t, args.composite_id, args.by, arena_dir, telemetry_dir)
    return {"event": "arena_compose_accept", **reveal_view(t)}


def cmd_run_track(args: argparse.Namespace, arena_dir: Path, telemetry_dir: Path | None) -> dict[str, Any]:
    t = load(args.tournament_id, arena_dir)
    track = find_track(t, args.track)
    gateway = None
    if track.kind == "gateway":
        if not provider_allowed(args.allowlist):
            raise arena.BattleError("provider 'freellmapi' is not in the free-provider allowlist (law L5): a human must add it")
        gateway = Gateway(args.base_url, read_key())
    t = run_track(t, args.track, arena_dir, gateway, telemetry_dir)
    return {"event": "arena_track_run", **blind_view(t)}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    arena_dir = Path(args.arena_dir)
    telemetry_dir = Path(args.telemetry_dir) if args.telemetry_dir else None
    try:
        if args.cmd == "open":
            t = open_tournament(args.tournament_file, arena_dir, args.id)
            out = {"event": "arena_tournament_opened", **blind_view(t)}
        elif args.cmd == "status":
            out = {"event": "arena_tournament_status", **blind_view(load(args.tournament_id, arena_dir))}
        elif args.cmd == "ingest":
            out = {"event": "arena_ingested", **blind_view(ingest(load(args.tournament_id, arena_dir), arena_dir))}
        elif args.cmd == "run-track":
            out = cmd_run_track(args, arena_dir, telemetry_dir)
        elif args.cmd == "close":
            out = {"event": "arena_tournament_closed", **blind_view(close(load(args.tournament_id, arena_dir), arena_dir, telemetry_dir))}
        elif args.cmd in ("atoms", "auto-salvage", "compose", "compose-accept"):
            out = cmd_atomic(args, arena_dir, telemetry_dir)
        elif args.cmd == "pick":
            t = pick(load(args.tournament_id, arena_dir), args.label, args.by, arena_dir, telemetry_dir)
            out = {"event": "arena_pick", **reveal_view(t)}
        else:
            answer_text = Path(args.answer_file).read_text(encoding="utf-8", errors="replace")
            t = salvage(load(args.tournament_id, arena_dir), args.label, args.by, answer_text, arena_dir, telemetry_dir)
            out = {"event": "arena_salvage", **reveal_view(t)}
    except (arena.BattleError, GatewayError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"event": "arena_orchestrator_error", "kind": type(exc).__name__, "error": str(exc)}))
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
