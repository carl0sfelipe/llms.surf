#!/usr/bin/env python3
"""lib_atomic_salvage.py — split arena answers into atoms and recombine them across contestants.

When no answer wins a tournament, each one often still holds good pieces: a
correct function here, a correct header there, one broken SEARCH block that
sank an otherwise good answer. This module turns every answer into ATOMS, the
smallest pieces that apply on their own to the locked base:

  hunk    a change to lines [start, end) of a base file (difflib opcodes, with
          nearby changes merged so one coherent edit stays one atom)
  file    a whole new file (the path did not exist in the base)
  rename  old -> new, with the new file's full content

Extraction is TOLERANT: blocks that do not apply (a SEARCH that matches 0 or 2
times, a missing file) are skipped and reported, and the rest still counts. A
whole-file answer is diffed against the base, so it yields hunks too: a header
from one answer and a footer from another can be combined.

Atoms from all donors are grouped into SLOTS: the connected parts of the
"these two atoms overlap" graph, per path. Slots never overlap each other, so
choosing one ALTERNATIVE per slot (a donor's version, or `base`) always gives
a conflict-free composition. Donors whose atoms are identical share one
alternative (its votes).

This module is pure: no oracle, no state, no network. The orchestrator
(bin/arena_orchestrator.py) judges compositions with the tournament's own
oracle and critic, against the same locked contract.
"""
from __future__ import annotations

import difflib
import hashlib
import itertools
from dataclasses import dataclass, field
from typing import Iterable

import arena_battle as arena

MERGE_GAP = 2           # equal lines between two changes that still make them one hunk
MAX_ALTERNATIVES = 26   # per slot, besides base (one per blind label at most)
BASE = "base"


class AtomicError(ValueError):
    """A composition that cannot be built: unknown slot, unknown alternative."""


@dataclass(frozen=True)
class Atom:
    label: str
    path: str
    kind: str                 # hunk | file | rename
    start: int = 0            # hunk only: base line range [start, end)
    end: int = 0
    new_text: str = ""        # hunk: replacement lines; file/rename: the whole new file
    rename_from: str = ""

    @property
    def paths(self) -> tuple[str, ...]:
        return (self.rename_from, self.path) if self.kind == "rename" else (self.path,)

    @property
    def whole_path(self) -> bool:
        return self.kind in ("file", "rename")

    def content_key(self) -> str:
        raw = "\0".join((self.kind, self.rename_from, self.path, str(self.start), str(self.end), self.new_text))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


@dataclass
class Extraction:
    label: str
    atoms: list[Atom] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)   # "<block n>:<reason>"


@dataclass
class Alternative:
    alt_id: str               # the donor labels that share it, joined by "=" (e.g. "A=C")
    labels: list[str]
    atoms: list[Atom]
    preview: str              # unified diff of this alternative against the base, for a human


@dataclass
class Slot:
    slot_id: str              # "<path>:<start>-<end>" or "<path>:file"
    paths: list[str]
    alternatives: list[Alternative]


# ---------------------------------------------------------------- tolerant extraction

def _apply_pairs(text: str, body: str) -> tuple[str, list[str]]:
    """Apply each SEARCH/REPLACE pair that matches exactly once; report the others."""
    pairs = arena.PAIR.findall(body)
    if not pairs:
        return text, ["edit_without_search_replace"]
    problems: list[str] = []
    for index, (search, replace) in enumerate(pairs, 1):
        count = text.count(search)
        if count != 1:
            problems.append(f"pair {index}: search_matched_{count}_times")
            continue
        text = text.replace(search, replace, 1)
    return text, problems


def tolerant_state(answer: str, base: dict[str, str], allowed: tuple[str, ...]) -> tuple[dict[str, str], list[tuple[str, str]], list[str]]:
    """Apply every block that can apply, in order, on an in-memory copy of the base.
    Returns (final files, renames old->new, skipped reasons)."""
    state = dict(base)
    renames: list[tuple[str, str]] = []
    skipped: list[str] = []
    for number, match in enumerate(arena.BLOCK.finditer(answer), 1):
        if match.group(4):
            old, new = arena.safe_rel(match.group(4), allowed), arena.safe_rel(match.group(5), allowed)
            if old is None or new is None or old not in state:
                skipped.append(f"block {number}: rename_not_applicable")
                continue
            state[new] = state.pop(old)
            renames.append((old, new))
            continue
        rel = arena.safe_rel(match.group(2), allowed)
        if rel is None:
            skipped.append(f"block {number}: path_not_allowed")
            continue
        if match.group(1) == "FILE":
            content = match.group(3)
            state[rel] = content if content.endswith("\n") else content + "\n"
            continue
        if rel not in state:
            skipped.append(f"block {number}: edit_missing_file:{rel}")
            continue
        state[rel], problems = _apply_pairs(state[rel], match.group(3))
        skipped.extend(f"block {number}: {problem}" for problem in problems)
    return state, renames, skipped


def _hunks(label: str, path: str, before: str, after: str) -> list[Atom]:
    old, new = before.splitlines(keepends=True), after.splitlines(keepends=True)
    groups: list[list[tuple[str, int, int, int, int]]] = []
    for op in difflib.SequenceMatcher(a=old, b=new, autojunk=False).get_opcodes():
        if op[0] == "equal":
            continue
        if groups and op[1] - groups[-1][-1][2] <= MERGE_GAP:
            groups[-1].append(op)
        else:
            groups.append([op])
    atoms: list[Atom] = []
    for group in groups:
        start, end = group[0][1], group[-1][2]
        new_start, new_end = group[0][3], group[-1][4]
        atoms.append(Atom(label=label, path=path, kind="hunk", start=start, end=end,
                          new_text="".join(new[new_start:new_end])))
    return atoms


def extract(label: str, answer: str, base: dict[str, str], allowed: tuple[str, ...]) -> Extraction:
    """Every atom an answer holds, measured against the locked base."""
    state, renames, skipped = tolerant_state(answer, base, allowed)
    out = Extraction(label=label, skipped=skipped)
    renamed = {old for old, _ in renames} | {new for _, new in renames}
    for old, new in renames:
        if new in state and old not in state:
            out.atoms.append(Atom(label=label, path=new, kind="rename", rename_from=old, new_text=state[new]))
    for path in sorted(state):
        if path in renamed:
            continue
        if path not in base:
            out.atoms.append(Atom(label=label, path=path, kind="file", new_text=state[path]))
        elif state[path] != base[path]:
            out.atoms.extend(_hunks(label, path, base[path], state[path]))
    return out


# ---------------------------------------------------------------- slots

def _overlap(a: Atom, b: Atom) -> bool:
    shared = set(a.paths) & set(b.paths)
    if not shared:
        return False
    if a.whole_path or b.whole_path:
        return True
    # Inclusive bounds: an insertion at line n conflicts with a change that starts or ends at n.
    return a.start <= b.end and b.start <= a.end


def _components(atoms: list[Atom]) -> list[list[Atom]]:
    parent = list(range(len(atoms)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, j in itertools.combinations(range(len(atoms)), 2):
        if _overlap(atoms[i], atoms[j]):
            parent[find(i)] = find(j)
    groups: dict[int, list[Atom]] = {}
    for index, atom in enumerate(atoms):
        groups.setdefault(find(index), []).append(atom)
    return list(groups.values())


def _slot_id(atoms: list[Atom]) -> str:
    paths = sorted({path for atom in atoms for path in atom.paths})
    if any(atom.whole_path for atom in atoms) or len(paths) > 1:
        return f"{'+'.join(paths)}:file"
    return f"{paths[0]}:{min(a.start for a in atoms)}-{max(a.end for a in atoms)}"


def render_files(base: dict[str, str], atoms: Iterable[Atom]) -> dict[str, str | None]:
    """The files a set of non-overlapping atoms produces. None marks a path renamed away."""
    out: dict[str, str | None] = {}
    by_path: dict[str, list[Atom]] = {}
    for atom in atoms:
        if atom.kind == "rename":
            out[atom.rename_from] = None
            out[atom.path] = atom.new_text
        elif atom.kind == "file":
            out[atom.path] = atom.new_text
        else:
            by_path.setdefault(atom.path, []).append(atom)
    for path, hunks in by_path.items():
        lines = base[path].splitlines(keepends=True)
        for hunk in sorted(hunks, key=lambda a: a.start, reverse=True):
            lines[hunk.start:hunk.end] = hunk.new_text.splitlines(keepends=True)
        out[path] = "".join(lines)
    return out


def preview(base: dict[str, str], atoms: list[Atom]) -> str:
    files = render_files(base, atoms)
    chunks: list[str] = []
    for path in sorted(files):
        before = base.get(path, "").splitlines(keepends=True)
        after = (files[path] or "").splitlines(keepends=True)
        chunks.extend(difflib.unified_diff(before, after, f"a/{path}", f"b/{path}", n=2))
    return "".join(chunks)


def build_slots(base: dict[str, str], extractions: list[Extraction]) -> list[Slot]:
    """Group every donor's atoms into non-overlapping slots with deduplicated alternatives."""
    atoms = [atom for extraction in extractions for atom in extraction.atoms]
    slots: list[Slot] = []
    for component in _components(atoms):
        by_label: dict[str, list[Atom]] = {}
        for atom in component:
            by_label.setdefault(atom.label, []).append(atom)
        by_content: dict[tuple[str, ...], list[str]] = {}
        for label in sorted(by_label):
            key = tuple(sorted(atom.content_key() for atom in by_label[label]))
            by_content.setdefault(key, []).append(label)
        alternatives = []
        for labels in sorted(by_content.values(), key=lambda ls: (-len(ls), ls[0])):
            chosen = by_label[labels[0]]
            alternatives.append(Alternative(alt_id="=".join(labels), labels=labels, atoms=chosen,
                                            preview=preview(base, chosen)))
        slot_id = _slot_id(component)
        slots.append(Slot(slot_id=slot_id, paths=sorted({p for a in component for p in a.paths}),
                          alternatives=alternatives[:MAX_ALTERNATIVES]))
    slots.sort(key=lambda s: (s.paths, s.slot_id))
    return slots


# ---------------------------------------------------------------- compositions

def alternative_for(slot: Slot, label: str) -> str:
    """The alternative a donor chose in this slot, or base when it left the slot alone."""
    for alternative in slot.alternatives:
        if label in alternative.labels:
            return alternative.alt_id
    return BASE


def validate_choices(slots: list[Slot], choices: dict[str, str]) -> dict[str, str]:
    """Every slot gets a choice (missing = base); unknown slots or alternatives are refused."""
    by_id = {slot.slot_id: slot for slot in slots}
    unknown = sorted(set(choices) - set(by_id))
    if unknown:
        raise AtomicError(f"unknown slot(s): {unknown}")
    out: dict[str, str] = {}
    for slot in slots:
        choice = choices.get(slot.slot_id, BASE)
        if choice != BASE and choice not in {alt.alt_id for alt in slot.alternatives}:
            raise AtomicError(f"slot {slot.slot_id}: unknown alternative {choice!r}")
        out[slot.slot_id] = choice
    return out


def chosen_atoms(slots: list[Slot], choices: dict[str, str]) -> list[Atom]:
    atoms: list[Atom] = []
    for slot in slots:
        choice = choices.get(slot.slot_id, BASE)
        for alternative in slot.alternatives:
            if alternative.alt_id == choice:
                atoms.extend(alternative.atoms)
    return atoms


def donors(slots: list[Slot], choices: dict[str, str]) -> list[str]:
    """Labels credited for a composition: every donor of every chosen alternative."""
    out: set[str] = set()
    for slot in slots:
        for alternative in slot.alternatives:
            if alternative.alt_id == choices.get(slot.slot_id):
                out.update(alternative.labels)
    return sorted(out)


def render_answer(base: dict[str, str], atoms: list[Atom]) -> str:
    """The composition as an ordinary arena answer (RENAME blocks, then whole FILE blocks),
    so it goes through the exact same apply, path checks, oracle and critic as any answer."""
    lines: list[str] = []
    for atom in sorted((a for a in atoms if a.kind == "rename"), key=lambda a: a.path):
        lines.append(f"=== RENAME: {atom.rename_from} -> {atom.path} ===")
    for path, text in sorted(render_files(base, atoms).items()):
        if text is None or text == base.get(path):
            continue
        body = text[:-1] if text.endswith("\n") else text
        lines.append(f"=== FILE: {path} ===\n{body}\n=== END ===")
    return "\n".join(lines) + ("\n" if lines else "")


def candidate_choices(slots: list[Slot], labels: list[str]) -> list[tuple[str, dict[str, str]]]:
    """Compositions worth judging, most promising first, deduplicated. Deterministic.

    1. self:<L>      each donor's own atoms (drops only the blocks that did not apply)
    2. majority      every slot takes its most-shared non-base alternative
    3. fill:<P>+<Q>  P's atoms, with Q filling the slots P left alone
    4. drop:<L>@<S>  a donor's own atoms minus one slot (one bad hunk can sink a good answer)
    """
    plans: list[tuple[str, dict[str, str]]] = []
    for label in labels:
        plans.append((f"self:{label}", {s.slot_id: alternative_for(s, label) for s in slots}))
    plans.append(("majority", {s.slot_id: s.alternatives[0].alt_id if s.alternatives else BASE for s in slots}))
    for first, second in itertools.permutations(labels, 2):
        choice = {}
        for slot in slots:
            mine = alternative_for(slot, first)
            choice[slot.slot_id] = mine if mine != BASE else alternative_for(slot, second)
        plans.append((f"fill:{first}+{second}", choice))
    for label in labels:
        own = {s.slot_id: alternative_for(s, label) for s in slots}
        touched = [slot_id for slot_id, alt in own.items() if alt != BASE]
        if len(touched) < 2:
            continue
        for slot_id in touched:
            plans.append((f"drop:{label}@{slot_id}", {**own, slot_id: BASE}))
    seen: set[tuple[tuple[str, str], ...]] = set()
    out: list[tuple[str, dict[str, str]]] = []
    for name, choice in plans:
        key = tuple(sorted(choice.items()))
        if key in seen or all(alt == BASE for alt in choice.values()):
            continue
        seen.add(key)
        out.append((name, choice))
    return out
