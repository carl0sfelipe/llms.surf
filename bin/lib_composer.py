#!/usr/bin/env python3
"""lib_composer.py — triple-path local injection composer (Milestone 3).

compose(spec, model, budget_tokens) -> ComposedContext

Before a model gets a task, this decides what it should know, from three LOCAL
paths only, deterministically, within a token budget, with provenance on every
injected line. Nothing leaves the machine.

Sections, in priority order (filled first to last):
  1. vaccines   registry entries of kind "prompt" that match (task_class, model)
  2. mam        per-model pitfall notes distilled from local telemetry
  3. rag        BM25 chunks of contract files, the spec library (never quarantine) and docs/

Rules:
  - Fill by priority until the budget is reached. A section's items are taken
    in their own order; the first item that does not fit ends that section and
    every later one (nothing behind a dropped item is pulled forward: the order
    is the ranking, and skipping would silently re-rank).
  - Never cut a chunk in half: an item is injected whole or reported as dropped.
  - tokens_est is chars/4, an ESTIMATE (documented in docs/composer.md), not a
    tokenizer count. The budget is enforced against the estimate.
  - Deterministic: the same inputs produce byte-identical rendered text and the
    same decision log. No clocks, no randomness, no environment reads.
  - runner_args: adapter vaccines that match become runner arguments for a LOCAL
    runner; remote models get an empty list (an adapter cannot be applied remotely).

The decision log says, per item, whether it was injected or dropped and why
(budget_exhausted, no_fit, excluded), so a human can audit every line.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import lib_rag as rag  # noqa: E402
import lib_vaccines as vaccines  # noqa: E402
from lib_mam import Note, mam_notes, render_notes  # noqa: E402
from lib_spec_schema import SpecBlueprint, SpecError, load_spec  # noqa: E402

DEFAULT_BUDGET_TOKENS = 1500
CHARS_PER_TOKEN = 4  # the documented estimate; see tokens_est
RAG_TOP_K = 8         # candidates retrieved; the budget decides how many are injected
LOCAL_MODEL_HINTS = ("local", "llama", "qwen", "gguf", "mistral", "phi", "gemma", "deepseek", "tinyllama")
SECTION_ORDER = ("vaccines", "mam", "rag")


class ComposeError(RuntimeError):
    """Typed compose failure: bad inputs, unreadable sources."""


@dataclass(frozen=True)
class Item:
    section: str          # vaccines | mam | rag
    source: str           # vaccine:<id> | mam:<model> | rag:<source>
    id: str               # vaccine id, note reason, or chunk id path:start-end
    tokens_est: int       # chars/4 estimate, never zero for non-empty text
    why: str              # why this item is here, in one line
    text: str             # exactly what is injected

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Decision:
    id: str
    section: str
    status: str           # injected | dropped
    reason: str           # injected: priority order N; dropped: budget_exhausted | no_fit
    tokens_est: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ComposedContext:
    spec_id: str
    model: str
    task_class: str
    budget_tokens: int
    items: list[Item] = field(default_factory=list)
    decisions: list[Decision] = field(default_factory=list)
    runner_args: list[str] = field(default_factory=list)
    tokens_est: int = 0
    render: str = ""

    @property
    def sections(self) -> dict[str, list[Item]]:
        out: dict[str, list[Item]] = {name: [] for name in SECTION_ORDER}
        for item in self.items:
            out[item.section].append(item)
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"spec_id": self.spec_id, "model": self.model, "task_class": self.task_class,
                "budget_tokens": self.budget_tokens, "tokens_est": self.tokens_est,
                "runner_args": list(self.runner_args), "render": self.render,
                "items": [i.to_dict() for i in self.items], "decisions": [d.to_dict() for d in self.decisions]}


def tokens_est(text: str) -> int:
    return max(1, -(-len(text) // CHARS_PER_TOKEN))  # ceil(chars/4), at least 1


# ---------------------------------------------------------------- candidates per section

def vaccine_items(task_class: str, model: str, vaccines_dir: str | Path | None) -> list[Item]:
    entries = vaccines.matching(vaccines.load_registry(vaccines_dir), task_class, model)
    items: list[Item] = []
    for entry in entries:
        if entry["kind"] != "prompt":
            continue
        text = f"Vaccine {entry['id']} (reviewed corrective instruction): {entry['instruction']}"
        items.append(Item(section="vaccines", source=f"vaccine:{entry['id']}", id=entry["id"],
                          tokens_est=tokens_est(text), why="reviewed registry entry for this task class", text=text))
    return items


def mam_items(model: str, task_class: str, telemetry_dir: str | Path | None) -> list[Item]:
    notes: list[Note] = mam_notes(model, task_class, telemetry_dir)
    items: list[Item] = []
    for note in notes:
        text = f"- {note.text}"
        items.append(Item(section="mam", source=f"mam:{model}", id=note.reason, tokens_est=tokens_est(text),
                          why=f"{note.count} of {note.of} local runs failed this way", text=text))
    if items:  # one shared heading, counted as its own item so the budget sees it
        head = "Known pitfalls for you on this task class (from local telemetry):"
        items.insert(0, Item(section="mam", source=f"mam:{model}", id="mam:heading", tokens_est=tokens_est(head),
                             why="heading for the pitfall notes", text=head))
    return items


def rag_items(hits: list[rag.Hit]) -> list[Item]:
    items: list[Item] = []
    for hit in hits:
        text = f"--- {hit.chunk.id} ---\n{hit.chunk.text}"
        items.append(Item(section="rag", source=f"rag:{hit.chunk.source}", id=hit.chunk.id,
                          tokens_est=tokens_est(text), why=f"BM25 rank {hit.rank}, score {hit.score:.2f}", text=text))
    return items


# ---------------------------------------------------------------- budget fill

def _fill(sections: dict[str, list[Item]], budget_tokens: int) -> tuple[list[Item], list[Decision], int]:
    """Fill by priority. First item that does not fit stops everything after it."""
    injected: list[Item] = []
    decisions: list[Decision] = []
    used = 0
    exhausted = False
    for section in SECTION_ORDER:
        for item in sections[section]:
            if exhausted:
                decisions.append(Decision(item.id, section, "dropped", "budget_exhausted", item.tokens_est))
                continue
            if used + item.tokens_est > budget_tokens:
                exhausted = True
                decisions.append(Decision(item.id, section, "dropped", "no_fit", item.tokens_est))
                continue
            injected.append(item)
            used += item.tokens_est
            decisions.append(Decision(item.id, section, "injected", f"priority {len(injected)}", item.tokens_est))
    return injected, decisions, used


def render(items: list[Item]) -> str:
    """The composed text, byte-identical for identical items. Section headers separate the paths."""
    if not items:
        return ""
    parts: list[str] = ["=== COMPOSED LOCAL CONTEXT (vaccines, memory, retrieval) ==="]
    current = ""
    for item in items:
        if item.section != current:
            current = item.section
            parts.append(f"## {current}")
        parts.append(item.text)
    parts.append("=== END COMPOSED CONTEXT ===")
    return "\n".join(parts)


def is_local_model(model: str) -> bool:
    lowered = model.lower()
    return any(hint in lowered for hint in LOCAL_MODEL_HINTS)


def adapter_args(task_class: str, model: str, vaccines_dir: str | Path | None) -> list[str]:
    """Runner arguments for matching adapter vaccines; empty for a remote model."""
    if not is_local_model(model):
        return []
    args: list[str] = []
    for entry in vaccines.matching(vaccines.load_registry(vaccines_dir), task_class, model):
        if entry["kind"] == "adapter":
            args.append(entry["runner_flag"].format(path=entry["path"]))
    return args


# ---------------------------------------------------------------- compose

def compose(spec: SpecBlueprint, model: str, budget_tokens: int = DEFAULT_BUDGET_TOKENS, *,
            workdir: Path = Path("."), telemetry_dir: str | Path | None = None,
            vaccines_dir: str | Path | None = None, library_root: str | Path | None = None,
            docs_dir: Path = rag.DOCS_DIR, rag_top_k: int = RAG_TOP_K) -> ComposedContext:
    """Compose the local context for (spec, model) within budget_tokens (estimate: chars/4)."""
    if budget_tokens <= 0:
        raise ComposeError(f"budget_tokens must be positive, got {budget_tokens}")
    if not model.strip():
        raise ComposeError("model must be a non-empty id")
    try:
        sections = {
            "vaccines": vaccine_items(spec.task_class, model, vaccines_dir),
            "mam": mam_items(model, spec.task_class, telemetry_dir),
            "rag": rag_items(rag.retrieve(spec, workdir, rag_top_k, library_root, docs_dir)),
        }
    except (rag.RagError, vaccines.VaccineError) as exc:
        raise ComposeError(str(exc)) from exc
    items, decisions, used = _fill(sections, budget_tokens)
    return ComposedContext(spec_id=spec.id, model=model, task_class=spec.task_class, budget_tokens=budget_tokens,
                           items=items, decisions=decisions, runner_args=adapter_args(spec.task_class, model, vaccines_dir),
                           tokens_est=used, render=render(items))


# ---------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="compose", description="Compose the local context for (spec, model).")
    parser.add_argument("--spec", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--budget", type=int, default=DEFAULT_BUDGET_TOKENS)
    parser.add_argument("--workdir", default=".")
    parser.add_argument("--telemetry-dir", default=None)
    parser.add_argument("--vaccines-dir", default=None)
    parser.add_argument("--library-dir", default=None)
    parser.add_argument("--docs-dir", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        spec = load_spec(args.spec)
        context = compose(spec, args.model, args.budget, workdir=Path(args.workdir).resolve(),
                          telemetry_dir=args.telemetry_dir, vaccines_dir=args.vaccines_dir,
                          library_root=args.library_dir, docs_dir=Path(args.docs_dir) if args.docs_dir else rag.DOCS_DIR)
    except (SpecError, ComposeError, OSError) as exc:
        print(json.dumps({"event": "compose_error", "error_type": type(exc).__name__, "error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps({"event": "composed_context", **context.to_dict()}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
