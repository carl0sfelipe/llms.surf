#!/usr/bin/env python3
"""Deterministic tests for atomic salvage (bin/lib_atomic_salvage.py + the orchestrator commands).

The scenario every tournament test uses: a file with two functions, and a hidden
oracle that needs BOTH fixed. Answer A fixes `area` but carries a SEARCH block
that matches nothing, so the whole answer fails to apply. Answer B rewrites the
whole file: `perimeter` is right, `area` is broken. Neither can win; A's `area`
hunk plus B's `perimeter` hunk can. Temp dirs only, no network, no socket.
Run: bash tests/test-arena-orchestrator.sh
"""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

import arena_orchestrator as orc  # noqa: E402
import lib_atomic_salvage as atomic  # noqa: E402
import lib_local_telemetry as telemetry  # noqa: E402

sys.path.insert(0, str(ROOT / "tests"))
from test_arena_orchestrator import _Headers, load_panel_module  # noqa: E402

BASE = (
    "// shapes\n"
    "function area(w, h) {\n"
    "  return w + h;\n"
    "}\n"
    "\n"
    "const UNIT = 'cm';\n"
    "\n"
    "\n"
    "function perimeter(w, h) {\n"
    "  return w * h;\n"
    "}\n"
)
FIXED_AREA = BASE.replace("return w + h;", "return w * h;", 1)
FIXED_BOTH = FIXED_AREA.replace("function perimeter(w, h) {\n  return w * h;", "function perimeter(w, h) {\n  return 2 * (w + h);")

# A: a good area fix, then a pair whose SEARCH does not exist -> the whole answer fails to apply.
ANSWER_A = ("=== EDIT: src/shapes.js ===\n<<<<<<< SEARCH\n  return w + h;\n=======\n  return w * h;\n>>>>>>> REPLACE\n"
            "<<<<<<< SEARCH\nfunction volume() {}\n=======\nfunction volume(w, h, d) { return w * h * d; }\n"
            ">>>>>>> REPLACE\n=== END ===")
# B: whole file, perimeter right, area broken differently.
ANSWER_B = "=== FILE: src/shapes.js ===\n" + BASE.replace("return w + h;", "return w - h;", 1).replace(
    "function perimeter(w, h) {\n  return w * h;", "function perimeter(w, h) {\n  return 2 * (w + h);") + "=== END ==="
ORACLE = ("grep -q 'return w \\* h;' src/shapes.js && grep -q 'return 2 \\* (w + h);' src/shapes.js "
          "&& ! grep -q 'return w - h;' src/shapes.js\n")
ALLOWED = ("src/shapes.js", "src/new.js")


class ExtractionTests(unittest.TestCase):
    base = {"src/shapes.js": BASE}

    def test_tolerant_extraction_keeps_the_pair_that_applies(self) -> None:
        extraction = atomic.extract("A", ANSWER_A, self.base, ALLOWED)
        self.assertEqual(len(extraction.atoms), 1)
        self.assertEqual(extraction.atoms[0].kind, "hunk")
        self.assertIn("return w * h;", extraction.atoms[0].new_text)
        self.assertEqual(extraction.skipped, ["block 1: pair 2: search_matched_0_times"])

    def test_whole_file_answer_becomes_separate_hunks(self) -> None:
        atoms = atomic.extract("B", ANSWER_B, self.base, ALLOWED).atoms
        self.assertEqual([(a.start, a.end) for a in atoms], [(2, 3), (9, 10)])

    def test_close_changes_merge_into_one_hunk(self) -> None:
        answer = "=== FILE: src/shapes.js ===\n" + BASE.replace("// shapes", "// SHAPES").replace("return w + h;", "return w * h;") + "=== END ==="
        atoms = atomic.extract("C", answer, self.base, ALLOWED).atoms
        self.assertEqual(len(atoms), 1)  # lines 0 and 2 are one equal line apart (<= MERGE_GAP)

    def test_new_file_and_rename_are_whole_path_atoms(self) -> None:
        answer = ("=== FILE: src/new.js ===\nexport {};\n=== END ===\n"
                  "=== RENAME: src/shapes.js -> src/new.js ===\n")
        extraction = atomic.extract("D", answer, self.base, ALLOWED)
        self.assertEqual(extraction.skipped, [])
        self.assertEqual([a.kind for a in extraction.atoms], ["rename"])

    def test_disallowed_path_is_skipped_never_extracted(self) -> None:
        answer = "=== FILE: ../evil.sh ===\nrm -rf /\n=== END ===\n" + ANSWER_A
        extraction = atomic.extract("E", answer, self.base, ALLOWED)
        self.assertTrue(all(atom.path in ALLOWED for atom in extraction.atoms))
        self.assertIn("block 1: path_not_allowed", extraction.skipped)


class SlotTests(unittest.TestCase):
    base = {"src/shapes.js": BASE}

    def board(self, *answers: tuple[str, str]) -> list[atomic.Slot]:
        return atomic.build_slots(self.base, [atomic.extract(label, text, self.base, ALLOWED) for label, text in answers])

    def test_overlapping_atoms_share_a_slot_and_others_do_not(self) -> None:
        slots = self.board(("A", ANSWER_A), ("B", ANSWER_B))
        self.assertEqual([s.slot_id for s in slots], ["src/shapes.js:2-3", "src/shapes.js:9-10"])
        self.assertEqual([alt.alt_id for alt in slots[0].alternatives], ["A", "B"])
        self.assertEqual([alt.alt_id for alt in slots[1].alternatives], ["B"])

    def test_identical_atoms_from_two_donors_are_one_alternative(self) -> None:
        slots = self.board(("A", ANSWER_A), ("C", ANSWER_A))
        self.assertEqual([alt.alt_id for alt in slots[0].alternatives], ["A=C"])

    def test_composition_renders_both_halves(self) -> None:
        slots = self.board(("A", ANSWER_A), ("B", ANSWER_B))
        choices = atomic.validate_choices(slots, {"src/shapes.js:2-3": "A", "src/shapes.js:9-10": "B"})
        files = atomic.render_files(self.base, atomic.chosen_atoms(slots, choices))
        self.assertEqual(files["src/shapes.js"], FIXED_BOTH)
        self.assertEqual(atomic.donors(slots, choices), ["A", "B"])
        self.assertTrue(atomic.render_answer(self.base, atomic.chosen_atoms(slots, choices)).startswith("=== FILE: src/shapes.js ==="))

    def test_unknown_slot_or_alternative_is_refused(self) -> None:
        slots = self.board(("A", ANSWER_A), ("B", ANSWER_B))
        with self.assertRaises(atomic.AtomicError):
            atomic.validate_choices(slots, {"nope:0-1": "A"})
        with self.assertRaises(atomic.AtomicError):
            atomic.validate_choices(slots, {"src/shapes.js:9-10": "A"})

    def test_candidates_are_deterministic_and_find_the_pair(self) -> None:
        slots = self.board(("A", ANSWER_A), ("B", ANSWER_B))
        plans = atomic.candidate_choices(slots, ["A", "B"])
        self.assertEqual(plans, atomic.candidate_choices(slots, ["A", "B"]))
        self.assertEqual(plans[0][0], "self:A")
        winning = {"src/shapes.js:2-3": "A", "src/shapes.js:9-10": "B"}
        self.assertIn(winning, [choice for _, choice in plans])
        self.assertNotIn({s.slot_id: atomic.BASE for s in slots}, [choice for _, choice in plans])


class _TournamentBase(unittest.TestCase):
    """The two-function scenario on disk, with helpers; holds no test of its own."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="test-atomic-salvage."))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.workdir = self.tmp / "repo"
        (self.workdir / "src").mkdir(parents=True)
        (self.workdir / "src/shapes.js").write_text(BASE)
        hidden = self.tmp / "hidden"
        hidden.mkdir()
        (hidden / "check.sh").write_text(ORACLE)
        tf = self.tmp / "tf"
        tf.mkdir()
        (tf / "spec.json").write_text(json.dumps({
            "id": "shapes", "task_class": "MECANICO_TRANSFORM",
            "backend_contract": {"files": list(ALLOWED)},
            "oracle": {"command": "bash check.sh", "kind": "shell", "hidden_dir": "../hidden"},
        }))
        self.tournament_file = tf / "t.json"
        self.tournament_file.write_text(json.dumps({
            "id": "t1", "spec": "spec.json", "workdir": "../repo",
            "tracks": [{"name": "arena-ai", "kind": "external", "deadline": "2099-01-01T00:00:00Z"},
                       {"name": "human", "kind": "human", "deadline": "2099-01-01T00:00:00Z"}],
        }))
        self.arena_dir = self.tmp / "arena"
        self.tel = self.tmp / "telemetry"
        self.err = io.StringIO()

    def quiet(self):
        return contextlib.redirect_stderr(self.err)

    def closed(self, answers: dict[str, str]) -> orc.Tournament:
        with self.quiet():
            t = orc.open_tournament(self.tournament_file, self.arena_dir, "t1")
            inbox = self.arena_dir / "t1" / "inbox" / "arena-ai"
            for stem, text in answers.items():
                (inbox / f"{stem}.txt").write_text(text)
            return orc.close(orc.load("t1", self.arena_dir), self.arena_dir, self.tel)


class TournamentTests(_TournamentBase):
    def test_auto_salvage_finds_the_composition_nobody_wrote(self) -> None:
        t = self.closed({"model-a": ANSWER_A, "model-b": ANSWER_B})
        self.assertEqual(t.status, "salvage")
        with self.quiet():
            t, judged = orc.auto_salvage(t, self.arena_dir, budget=8)
        winners = [c for c in judged if c["eligible"]]
        self.assertEqual(len(winners), 1)
        self.assertEqual(winners[0]["donors"], ["A", "B"])
        self.assertEqual(t.status, "salvage")  # a proposal, not a decision
        self.assertNotIn("model-a", json.dumps(orc.blind_view(t)))

    def test_accept_decides_and_credits_every_donor(self) -> None:
        t = self.closed({"model-a": ANSWER_A, "model-b": ANSWER_B})
        with self.quiet():
            t, judged = orc.auto_salvage(t, self.arena_dir)
            winner = next(c for c in judged if c["eligible"])["composite_id"]
            t = orc.accept_composite(orc.load("t1", self.arena_dir), winner, "human", self.arena_dir, self.tel)
        self.assertEqual((t.status, t.winner_label, t.picked_by, t.salvaged), ("decided", winner, "human", True))
        atomic_rows = [r for r in telemetry.read_runs(self.tel) if "-atomic-" in r["run_id"]]
        self.assertEqual(sorted(r["model"] for r in atomic_rows), ["model-a", "model-b"])
        self.assertTrue(all(r["salvage_pick"] and not r["oracle_pass"] for r in atomic_rows))

    def test_manual_compose_and_failed_composition_cannot_be_accepted(self) -> None:
        t = self.closed({"model-a": ANSWER_A, "model-b": ANSWER_B})
        with self.quiet():
            t, bad = orc.compose(t, {"src/shapes.js:2-3": "B"}, "human", self.arena_dir)
            self.assertFalse(bad["eligible"])
            with self.assertRaises(orc.OrchestratorError):
                orc.accept_composite(t, bad["composite_id"], "human", self.arena_dir, self.tel)
            t, good = orc.compose(t, {"src/shapes.js:2-3": "A", "src/shapes.js:9-10": "B"}, "human", self.arena_dir)
            self.assertTrue(good["eligible"])
            t, again = orc.compose(t, {"src/shapes.js:2-3": "A", "src/shapes.js:9-10": "B"}, "human", self.arena_dir)
        self.assertEqual(again["composite_id"], good["composite_id"])  # same choices: no second oracle run
        self.assertEqual(len(t.composites), 2)

    def test_untouched_base_is_refused(self) -> None:
        t = self.closed({"model-a": ANSWER_A, "model-b": ANSWER_B})
        with self.quiet(), self.assertRaises(orc.OrchestratorError):
            orc.compose(t, {}, "human", self.arena_dir)

    def test_contract_drift_refuses_atomic_salvage(self) -> None:
        t = self.closed({"model-a": ANSWER_A, "model-b": ANSWER_B})
        (self.workdir / "src/shapes.js").write_text(BASE + "// drift\n")
        with self.quiet(), self.assertRaises(orc.ContractDrift):
            orc.auto_salvage(t, self.arena_dir)

    def test_path_toucher_never_donates(self) -> None:
        escape = "=== FILE: ../evil.sh ===\nrm -rf /\n=== END ===\n" + ANSWER_A
        t = self.closed({"model-a": escape, "model-b": ANSWER_B})
        self.assertEqual(orc.donor_labels(t), ["B"])
        view = orc.atomic_view(t)
        self.assertEqual({alt["alt_id"] for slot in view["slots"] for alt in slot["alternatives"]}, {"B"})

    def test_only_a_salvage_tournament_accepts_compositions(self) -> None:
        good = "=== FILE: src/shapes.js ===\n" + FIXED_BOTH + "=== END ==="
        t = self.closed({"model-a": good, "model-b": ANSWER_B})
        self.assertEqual(t.status, "decided")
        with self.quiet(), self.assertRaises(orc.OrchestratorError):
            orc.auto_salvage(t, self.arena_dir)

    def test_cli_atoms_and_auto_salvage(self) -> None:
        self.closed({"model-a": ANSWER_A, "model-b": ANSWER_B})
        out = io.StringIO()
        with self.quiet(), contextlib.redirect_stdout(out):
            rc = orc.main(["--arena-dir", str(self.arena_dir), "atoms", "t1"])
        self.assertEqual(rc, 0)
        board = json.loads(out.getvalue())
        self.assertEqual(len(board["slots"]), 2)
        self.assertEqual(board["skipped"], {"A": ["block 1: pair 2: search_matched_0_times"]})
        out = io.StringIO()
        with self.quiet(), contextlib.redirect_stdout(out):
            rc = orc.main(["--arena-dir", str(self.arena_dir), "compose", "t1", "--by", "human",
                           "--choose", "src/shapes.js:2-3=A", "--choose", "src/shapes.js:9-10=B"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["composite"], "K1")


class PanelAtomicRouteTests(_TournamentBase):
    """The three atomic writes and the atoms view, on a handler built without a socket."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.panel = load_panel_module()

    def handler(self, client: str = "127.0.0.1", headers: dict | None = None, body: dict | None = None):
        handler = object.__new__(self.panel.OracfitPanelHandler)
        handler.client_address = (client, 4242)
        handler.headers = _Headers({"Host": "127.0.0.1:8080", **(headers or {})})
        raw = json.dumps(body).encode() if body is not None else b""
        handler.headers["Content-Length"] = str(len(raw))
        handler.rfile = io.BytesIO(raw)
        handler.wfile = io.BytesIO()
        handler.logs_dir = self.tmp / "logs"  # the panel reads <logs>/../arena and <logs>/../telemetry
        handler.oracfit_root = ROOT
        handler.statuses = []
        handler.send_response = lambda status, message=None: handler.statuses.append(status)
        handler.send_error = lambda status, message=None, explain=None: handler.statuses.append(status)
        handler.send_header = lambda *args, **kwargs: None
        handler.end_headers = lambda: None
        return handler

    def write(self, action: str, body: dict, headers: dict | None = None, client: str = "127.0.0.1"):
        good = {"Origin": "http://127.0.0.1:8080", "X-Arena-Token": self.panel.ARENA_TOKEN}
        handler = self.handler(client=client, headers=headers if headers is not None else good, body=body)
        with self.quiet():
            handler._handle_gui_arena_write("t1", action)
        return handler.statuses, json.loads(handler.wfile.getvalue() or b"{}")

    def test_atoms_view_is_local_only_and_blind(self) -> None:
        self.closed({"model-a": ANSWER_A, "model-b": ANSWER_B})
        remote = self.handler(client="192.168.1.9")
        remote._handle_gui_arena_atoms("t1")
        self.assertEqual(remote.statuses, [403])
        local = self.handler()
        local._handle_gui_arena_atoms("t1")
        self.assertEqual(local.statuses, [200])
        board = json.loads(local.wfile.getvalue())["atoms"]
        self.assertEqual(len(board["slots"]), 2)
        self.assertNotIn("model-a", json.dumps(board))

    def test_atomic_writes_refuse_missing_token_cross_origin_and_remote(self) -> None:
        self.closed({"model-a": ANSWER_A, "model-b": ANSWER_B})
        body = {"choices": {"src/shapes.js:2-3": "A"}, "by": "human"}
        self.assertEqual(self.write("compose", body, headers={"Origin": "http://127.0.0.1:8080"})[0], [403])
        self.assertEqual(self.write("compose", body, headers={"Origin": "https://evil.example",
                                                             "X-Arena-Token": self.panel.ARENA_TOKEN})[0], [403])
        self.assertEqual(self.write("auto-salvage", {}, client="10.0.0.2")[0], [403])
        self.assertEqual(orc.load("t1", self.arena_dir).composites, [])

    def test_bad_bodies_are_400(self) -> None:
        self.closed({"model-a": ANSWER_A, "model-b": ANSWER_B})
        self.assertEqual(self.write("compose", {"choices": ["A"]})[0], [400])
        self.assertEqual(self.write("auto-salvage", {"budget": 99})[0], [400])
        self.assertEqual(self.write("compose-accept", {"composite": "../x"})[0], [400])

    def test_auto_salvage_then_accept_through_the_panel(self) -> None:
        self.closed({"model-a": ANSWER_A, "model-b": ANSWER_B})
        statuses, reply = self.write("auto-salvage", {"budget": 8})
        self.assertEqual(statuses, [200])
        winner = next(c["composite_id"] for c in reply["tournament"]["composites"] if c["eligible"])
        statuses, reply = self.write("compose-accept", {"composite": winner, "by": "human"})
        self.assertEqual(statuses, [200])
        self.assertEqual((reply["tournament"]["status"], reply["tournament"]["winner_label"]), ("decided", winner))
        self.assertEqual(self.write("compose-accept", {"composite": winner})[0], [409])  # already decided


if __name__ == "__main__":
    unittest.main(verbosity=1)
