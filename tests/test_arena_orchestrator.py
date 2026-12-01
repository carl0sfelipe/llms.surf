#!/usr/bin/env python3
"""Deterministic tests for the multi-track blind tournament orchestrator (Milestone 4).

Temp dirs everywhere. The gateway track talks to the same fake FreeLLMAPI gateway
as tests/test_arena.py (127.0.0.1, random port): no real provider, no internet.
The critic-guard test isolates the guard's state (ORACFIT_GUARD_DIR, ORACFIT_ROOT,
ORACFIT_CENTRAL_LEDGER, INCIDENTS_DIR) so nothing reaches the real ledger or
incidents/. The panel's arena routes are exercised on a handler instance built
without opening any socket.
Run: bash tests/test-arena-orchestrator.sh
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(0, str(ROOT / "tests"))

import arena_battle as arena  # noqa: E402
import arena_orchestrator as orc  # noqa: E402
import lib_local_telemetry as telemetry  # noqa: E402
from test_arena import BAD, CALLS, ESCAPE, FUZZY, GOOD, FakeGateway  # noqa: E402

FUTURE = "2099-01-01T00:00:00Z"
PAST = "2020-01-01T00:00:00Z"
ORACLE_FILE = "=== FILE: check.sh ===\ntrue\n=== END ==="
GOOD2 = GOOD.replace("newName = 1", "newName = 1")  # same edit, different author


def tracks(overrides: dict[str, dict] | None = None, deadline: str = FUTURE) -> list[dict]:
    """The canonical 4-track tournament; overrides maps a track name to its replacement."""
    base = [
        {"name": "gateway", "kind": "gateway", "models": ["good-a", "bad-c"], "deadline": deadline},
        {"name": "arena-ai", "kind": "external", "deadline": deadline},
        {"name": "local", "kind": "local", "command": "cp /nonexistent {answer}", "deadline": deadline},
        {"name": "human", "kind": "human", "deadline": deadline},
    ]
    by_name = {track["name"]: track for track in base}
    for name, track in (overrides or {}).items():
        by_name[name] = track
    return [by_name[name] for name in ("gateway", "arena-ai", "local", "human") if name in by_name]


class TournamentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGateway)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.gateway = arena.Gateway(f"http://127.0.0.1:{cls.server.server_address[1]}", "test-key", timeout_s=5)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()

    def setUp(self) -> None:
        arena.SLEEP = lambda _seconds: None
        CALLS.clear()
        self.tmp = Path(tempfile.mkdtemp(prefix="test-arena-orchestrator."))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.workdir = self.tmp / "repo"
        (self.workdir / "src").mkdir(parents=True)
        (self.workdir / "src/example.ts").write_text("export const oldName = 1;\n")
        self.hidden = self.tmp / "hidden"
        self.hidden.mkdir()
        (self.hidden / "check.sh").write_text("grep -q newName src/example.ts\n")
        self.tf = self.tmp / "tf"
        self.tf.mkdir()
        self.spec_file = self.tf / "spec.json"
        self.spec_file.write_text(json.dumps({
            "id": "rename", "task_class": "MECANICO_TRANSFORM",
            "backend_contract": {"files": ["src/example.ts"]},
            "oracle": {"command": "bash check.sh", "kind": "shell", "hidden_dir": "../hidden"},
        }))
        self.arena_dir = self.tmp / "arena"
        self.tel = self.tmp / "telemetry"
        self.err = io.StringIO()

    # -- helpers

    def tournament_file(self, track_list: list[dict] | None = None, critic: dict | None = None,
                        tournament_id: str = "t1", **extra) -> Path:
        data = {"id": tournament_id, "spec": "spec.json", "workdir": "../repo",
                "tracks": track_list if track_list is not None else tracks(), **extra}
        if critic is not None:
            data["critic"] = critic
        path = self.tf / f"{tournament_id}.json"
        path.write_text(json.dumps(data))
        return path

    def open(self, track_list: list[dict] | None = None, critic: dict | None = None,
             tournament_id: str = "t1", **extra) -> orc.Tournament:
        with contextlib.redirect_stderr(self.err):
            return orc.open_tournament(self.tournament_file(track_list, critic, tournament_id, **extra),
                                       self.arena_dir, tournament_id)

    def drop(self, t: orc.Tournament, track: str, stem: str, text: str) -> None:
        inbox = self.arena_dir / t.tournament_id / "inbox" / track
        (inbox / f"{stem}.txt").write_text(text)

    def ingest(self, t: orc.Tournament) -> orc.Tournament:
        with contextlib.redirect_stderr(self.err):
            return orc.ingest(t, self.arena_dir)

    def close(self, t: orc.Tournament) -> orc.Tournament:
        with contextlib.redirect_stderr(self.err):
            return orc.close(t, self.arena_dir, self.tel)

    def entrant(self, t: orc.Tournament, label: str) -> orc.Entrant:
        return next(e for e in t.entrants if e.label == label)

    def rows(self) -> list[dict]:
        return telemetry.read_runs(self.tel)

    # -- open / tournament file

    def test_open_locks_the_contract_and_opens_the_lanes(self) -> None:
        t = self.open()
        self.assertEqual(t.status, "open")
        self.assertEqual(t.lock.spec_sha256, orc.sha256_file(self.spec_file))
        self.assertEqual(t.lock.files, {"src/example.ts": orc.sha256_file(self.workdir / "src/example.ts")})
        self.assertEqual(list(t.lock.hidden), ["check.sh"])
        self.assertEqual([tr.kind for tr in t.tracks], ["gateway", "external", "local", "human"])
        self.assertTrue(orc.prompt_path(self.arena_dir, t).is_file())
        for name in ("arena-ai", "human"):
            self.assertTrue((self.arena_dir / t.tournament_id / "inbox" / name).is_dir())
        blind = json.loads((self.arena_dir / "t1.json").read_text())
        self.assertEqual([tr["status"] for tr in blind["tracks"]], ["waiting"] * 4)
        self.assertGreater(blind["tracks"][0]["remaining_s"], 0)
        self.assertEqual(blind["salvage_queue"], [])

    def test_yaml_tournament_file_parses_tracks_and_critic(self) -> None:
        path = self.tf / "t.yaml"
        path.write_text(
            "id: t1\n"
            "spec: spec.json\n"
            "workdir: ../repo\n"
            "oracle_timeout: 90\n"
            "critic:\n"
            "  command: \"grep -q newName src/example.ts && echo APPROVED\"\n"
            "  timeout: 5\n"
            "  guard: hash\n"
            "tracks:\n"
            "  - name: gateway\n"
            "    kind: gateway\n"
            "    models: [good-a, bad-c]\n"
            "    deadline: +2h\n"
            "  - name: human\n"
            "    kind: human\n"
            "    deadline: \"2099-01-01T00:00:00Z\"  # a person\n"
        )
        config = orc.load_tournament_file(path)
        self.assertEqual(config.tournament_id, "t1")
        self.assertEqual(config.oracle_timeout, 90.0)
        self.assertEqual(config.critic_command, "grep -q newName src/example.ts && echo APPROVED")
        self.assertEqual((config.critic_timeout, config.critic_guard), (5.0, "hash"))
        self.assertEqual([(tr["name"], tr["kind"], tr["models"]) for tr in config.tracks],
                         [("gateway", "gateway", ["good-a", "bad-c"]), ("human", "human", [])])
        self.assertEqual(config.tracks[1]["deadline"], "2099-01-01T00:00:00Z")

    def test_relative_deadlines_count_from_open_and_absolutes_do_not(self) -> None:
        now = 1_000_000.0
        self.assertEqual(orc.parse_deadline("+30m", now), now + 1800)
        self.assertEqual(orc.parse_deadline("+1d", now), now + 86400)
        self.assertEqual(orc.parse_deadline("2099-01-01T00:00:00Z", now), 4070908800.0)
        self.assertEqual(orc.parse_deadline("2099-01-01T00:00:00", now), 4070908800.0)
        with self.assertRaisesRegex(orc.OrchestratorError, "neither"):
            orc.parse_deadline("tomorrow", now)

    def test_open_refuses_bad_tournament_files(self) -> None:
        cases = {
            "no tracks": {"tracks": []},
            "unknown kind": {"tracks": tracks({"arena-ai": {"name": "arena-ai", "kind": "crowd", "deadline": FUTURE}})},
            "local without command": {"tracks": tracks({"local": {"name": "local", "kind": "local", "deadline": FUTURE}})},
            "gateway without models": {"tracks": tracks({"gateway": {"name": "gateway", "kind": "gateway", "deadline": FUTURE}})},
            "bad deadline": {"tracks": tracks({"human": {"name": "human", "kind": "human", "deadline": "soon"}})},
            "duplicate track": {"tracks": [*tracks(), {"name": "human", "kind": "human", "deadline": FUTURE}]},
            "critic without command": {"critic": {"timeout": 5}},
            "unknown guard": {"critic": {"command": "true", "guard": "hope"}},
            "bad id": {"id": "bad id"},
        }
        for label, override in cases.items():
            with self.subTest(label), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(orc.OrchestratorError):
                self.open(**override)
        self.assertFalse((self.arena_dir / "t1.key.json").exists())

    def test_open_refuses_a_contract_file_inside_the_hidden_oracle(self) -> None:
        (self.workdir / "secret").mkdir()
        (self.workdir / "secret/check.sh").write_text("true\n")
        self.spec_file.write_text(json.dumps({
            "id": "rename", "task_class": "MECANICO_TRANSFORM",
            "backend_contract": {"files": ["secret/check.sh"]},
            "oracle": {"command": "true", "hidden_dir": "../repo/secret"},
        }))
        with self.assertRaisesRegex(orc.OrchestratorError, "inside the hidden oracle"):
            self.open()

    def test_open_refuses_a_second_tournament_with_the_same_id(self) -> None:
        self.open()
        with self.assertRaisesRegex(orc.OrchestratorError, "already exists"):
            self.open()

    # -- locked contract

    def test_contract_drift_refuses_to_judge_and_recovers_when_restored(self) -> None:
        t = self.open()
        self.drop(t, "arena-ai", "gpt-x", GOOD)
        original = (self.workdir / "src/example.ts").read_text()
        (self.workdir / "src/example.ts").write_text("export const oldName = 2;\n")
        with self.assertRaisesRegex(orc.ContractDrift, "contract:src/example.ts"):
            self.ingest(t)
        self.assertEqual(t.entrants, [])
        (self.workdir / "src/example.ts").write_text(original)
        self.ingest(t)
        self.assertEqual(len(t.entrants), 1)

        (self.hidden / "check.sh").write_text("true\n")
        with self.assertRaisesRegex(orc.ContractDrift, "hidden:check.sh"):
            self.close(t)
        (self.hidden / "check.sh").write_text("grep -q newName src/example.ts\n")

        (self.hidden / "extra.sh").write_text("true\n")
        with self.assertRaisesRegex(orc.ContractDrift, "hidden:extra.sh"):
            self.close(t)
        (self.hidden / "extra.sh").unlink()

        self.spec_file.write_text(self.spec_file.read_text() + "\n")
        with self.assertRaisesRegex(orc.ContractDrift, "spec:spec.json"):
            self.close(t)
        self.spec_file.write_text(self.spec_file.read_text().rstrip("\n"))

        self.assertEqual(self.close(t).status, "decided")
        self.assertTrue(issubclass(orc.ContractDrift, arena.BattleError))

    # -- inbox answers

    def test_answers_touching_hidden_oracle_or_outside_paths_are_discarded(self) -> None:
        t = self.open()
        self.drop(t, "arena-ai", "escape-x", ESCAPE)
        self.drop(t, "arena-ai", "oracle-y", ORACLE_FILE)
        self.drop(t, "human", "carlos", GOOD)
        self.ingest(t)
        escape, oracle, carlos = (self.entrant(t, label) for label in "ABC")
        self.assertTrue(escape.discarded and escape.reason.startswith("path_not_allowed"))
        self.assertTrue(oracle.discarded and oracle.reason.startswith("path_not_allowed"))
        self.assertTrue(carlos.oracle_pass and not carlos.discarded)
        blind = json.loads((self.arena_dir / "t1.json").read_text())
        for text in ("carlos", "escape-x", "oracle-y", '"model"'):
            self.assertNotIn(text, blind)
        t = self.close(t)
        self.assertEqual((t.status, t.winner_label), ("decided", "C"))
        self.assertEqual({row["model"] for row in self.rows()}, {"carlos"})
        self.assertFalse((self.workdir / "evil.sh").exists())
        self.assertFalse((self.hidden / "check.sh").read_text().startswith("true"))

    def test_ingest_is_idempotent_and_labels_follow_arrival_order(self) -> None:
        t = self.open()
        self.drop(t, "arena-ai", "b-model", GOOD)
        self.drop(t, "human", "a-person", GOOD2)
        self.ingest(t)
        self.ingest(t)
        self.assertEqual([e.label for e in t.entrants], ["A", "B"])
        self.assertEqual([e.model for e in t.entrants], ["b-model", "a-person"])
        self.assertEqual([tr.status for tr in t.tracks], ["waiting", "judged", "waiting", "judged"])

    def test_ingest_after_close_is_refused(self) -> None:
        t = self.open()
        self.drop(t, "arena-ai", "gpt-x", GOOD)
        self.close(t)
        self.drop(t, "human", "late-comer", GOOD2)
        with self.assertRaisesRegex(orc.OrchestratorError, "not open"):
            self.ingest(t)

    # -- deadlines

    def test_late_answer_is_judged_flagged_and_cannot_win(self) -> None:
        t = self.open(tracks({"arena-ai": {"name": "arena-ai", "kind": "external", "deadline": PAST}}))
        self.drop(t, "arena-ai", "gpt-x", GOOD)
        self.drop(t, "human", "carlos", BAD)
        self.ingest(t)
        late, carlos = self.entrant(t, "A"), self.entrant(t, "B")
        self.assertTrue(late.oracle_pass and late.late and not carlos.late)
        self.assertEqual([tr.status for tr in t.tracks], ["waiting", "late", "waiting", "judged"])
        t = self.close(t)
        self.assertEqual((t.status, t.winner_label), ("salvage", ""))
        self.assertEqual(orc.salvage_queue(t), ["B"])
        with self.assertRaisesRegex(orc.OrchestratorError, "not in the salvage queue"):
            orc.salvage(t, "A", "human", GOOD, self.arena_dir, self.tel)
        row = next(r for r in self.rows() if r["run_id"] == "t1-A")
        self.assertEqual((row["oracle_pass"], row["lost_battle"], row["hardware_tier"]), (True, True, "arena-ai"))
        self.assertTrue(row["failure_trace"]["late"])

    def test_missing_tracks_never_block_close(self) -> None:
        t = self.open()
        self.drop(t, "arena-ai", "gpt-x", GOOD)
        self.ingest(t)
        t = self.close(t)
        self.assertEqual([tr.status for tr in t.tracks], ["missing", "judged", "missing", "missing"])
        self.assertEqual((t.status, t.winner_label, t.picked_by), ("decided", "A", "oracle"))
        self.assertGreater(t.closed_at, t.opened_at)
        self.assertEqual([r["run_id"] for r in self.rows()], ["t1-A"])

    def test_local_track_runs_the_command_template_and_failures_leave_it_waiting(self) -> None:
        answer = self.tmp / "runner-out.txt"
        answer.write_text(GOOD)
        t = self.open(tracks({"local": {"name": "local", "kind": "local", "model": "llama-3",
                                        "command": f"test -f {{prompt}} && cp {answer} {{answer}}",
                                        "deadline": FUTURE}}))
        with contextlib.redirect_stderr(self.err):
            t = orc.run_track(t, "local", self.arena_dir)
        local = next(tr for tr in t.tracks if tr.name == "local")
        self.assertEqual(local.status, "judged")
        entrant = self.entrant(t, "A")
        self.assertEqual((entrant.model, entrant.track, entrant.oracle_pass), ("llama-3", "local", True))
        self.assertIn("+export const newName", entrant.diff)
        with self.assertRaisesRegex(orc.OrchestratorError, "already ran"):
            orc.run_track(t, "local", self.arena_dir)
        with self.assertRaisesRegex(orc.OrchestratorError, "inbox/arena-ai"):
            orc.run_track(t, "arena-ai", self.arena_dir)

        t2 = self.open(tournament_id="t2", track_list=tracks({
            "local": {"name": "local", "kind": "local", "command": "echo boom >&2; exit 3", "deadline": FUTURE},
            "arena-ai": {"name": "arena-ai", "kind": "external", "deadline": FUTURE}}))
        with contextlib.redirect_stderr(self.err):
            t2 = orc.run_track(t2, "local", self.arena_dir)
        local2 = next(tr for tr in t2.tracks if tr.name == "local")
        self.assertEqual(local2.status, "waiting")
        self.assertTrue(local2.note.startswith("local_command_failed:rc=3"))
        t2 = self.close(t2)
        self.assertEqual(next(tr.status for tr in t2.tracks if tr.name == "local"), "missing")

    # -- settle, pick, salvage

    def test_needs_pick_then_pick_records_telemetry_with_track_names(self) -> None:
        t = self.open()
        self.drop(t, "arena-ai", "gpt-x", GOOD)
        self.drop(t, "human", "carlos", GOOD2)
        self.ingest(t)
        t = self.close(t)
        self.assertEqual((t.status, t.winner_label), ("needs_pick", ""))
        blind = json.loads((self.arena_dir / "t1.json").read_text())
        self.assertNotIn("gpt-x", json.dumps(blind))
        self.assertEqual([r["run_id"] for r in self.rows()], [], "passers wait for the pick")

        with self.assertRaises(orc.OrchestratorError):
            orc.pick(t, "C", "opus", self.arena_dir, self.tel)
        with self.assertRaises(orc.OrchestratorError):
            orc.pick(t, "A", "gpt", self.arena_dir, self.tel)
        with contextlib.redirect_stderr(self.err):
            t = orc.pick(t, "A", "opus", self.arena_dir, self.tel)
        self.assertEqual((t.status, t.winner_label, t.picked_by), ("decided", "A", "opus"))
        rows = {r["run_id"]: r for r in self.rows()}
        self.assertEqual((rows["t1-A"]["salvage_pick"], rows["t1-A"]["hardware_tier"]), (True, "arena-ai"))
        self.assertEqual((rows["t1-B"]["lost_battle"], rows["t1-B"]["hardware_tier"]), (True, "human"))
        revealed = json.loads((self.arena_dir / "t1.json").read_text())
        self.assertEqual(revealed["status"], "decided")
        with self.assertRaisesRegex(orc.OrchestratorError, "not needs_pick"):
            orc.pick(t, "B", "human", self.arena_dir, self.tel)
        self.assertEqual(len(self.rows()), 2, "no double record")

    def test_salvage_re_judges_the_edited_answer_against_the_locked_contract(self) -> None:
        t = self.open()
        self.drop(t, "arena-ai", "gpt-x", BAD)
        self.drop(t, "human", "carlos", FUZZY)
        self.ingest(t)
        t = self.close(t)
        self.assertEqual(t.status, "salvage")
        self.assertEqual(orc.salvage_queue(t), ["A", "B"])
        self.assertEqual(len(self.rows()), 2)

        with contextlib.redirect_stderr(self.err):
            t = orc.salvage(t, "A", "human", BAD, self.arena_dir, self.tel)
        self.assertEqual(t.status, "salvage")
        self.assertEqual(self.entrant(t, "A").salvage["attempts"], 1)
        self.assertFalse(self.entrant(t, "A").salvage["oracle_pass"])
        self.assertEqual(len(self.rows()), 2, "a failed attempt is not a run")

        with contextlib.redirect_stderr(self.err):
            t = orc.salvage(t, "A", "human", GOOD, self.arena_dir, self.tel)
        self.assertEqual((t.status, t.winner_label, t.picked_by, t.salvaged), ("decided", "A", "human", True))
        self.assertEqual(self.entrant(t, "A").answer, GOOD)
        row = next(r for r in self.rows() if r["run_id"] == "t1-A-salvage")
        self.assertEqual((row["salvage_pick"], row["oracle_pass"], row["lost_battle"], row["hardware_tier"]),
                         (True, True, False, "arena-ai"))
        with self.assertRaisesRegex(orc.OrchestratorError, "not salvage"):
            orc.salvage(t, "B", "human", GOOD, self.arena_dir, self.tel)

    def test_salvage_refuses_drift_empty_and_path_touching_edits(self) -> None:
        t = self.open()
        self.drop(t, "arena-ai", "gpt-x", BAD)
        self.ingest(t)
        t = self.close(t)
        with self.assertRaisesRegex(orc.OrchestratorError, "empty"):
            orc.salvage(t, "A", "human", "   ", self.arena_dir, self.tel)
        with contextlib.redirect_stderr(self.err):
            t = orc.salvage(t, "A", "human", ESCAPE, self.arena_dir, self.tel)
        self.assertTrue(self.entrant(t, "A").salvage["discarded"])
        self.assertEqual(t.status, "salvage")
        (self.workdir / "src/example.ts").write_text("export const oldName = 2;\n")
        with self.assertRaises(orc.ContractDrift):
            orc.salvage(t, "A", "human", GOOD, self.arena_dir, self.tel)

    # -- critic pass

    def critic_tournament(self, command: str, guard: str = "hash", tournament_id: str = "t1") -> orc.Tournament:
        return self.open(tracks({"arena-ai": {"name": "arena-ai", "kind": "external", "deadline": FUTURE}}),
                         critic={"command": command, "timeout": 20, "guard": guard}, tournament_id=tournament_id)

    def test_hash_guard_flags_a_critic_that_modifies_the_copy(self) -> None:
        t = self.critic_tournament("echo b >> src/example.ts && echo APPROVED")
        self.drop(t, "arena-ai", "gpt-x", GOOD)
        t = self.ingest(t)
        entrant = self.entrant(t, "A")
        self.assertTrue(entrant.oracle_pass)
        self.assertTrue(entrant.critic_modified)
        self.assertFalse(entrant.critic_pass)
        self.assertEqual(entrant.critic_guard, "hash")
        self.assertIn("modified the contestant copy", entrant.critic_tail)
        self.assertIn('"event": "arena_critic_violation"', self.err.getvalue())
        self.assertEqual(self.close(t).status, "salvage", "a critic-violating passer cannot win")
        self.assertEqual((self.workdir / "src/example.ts").read_text(), "export const oldName = 1;\n")

    def test_clean_and_rejecting_critics(self) -> None:
        t = self.critic_tournament("grep -q newName src/example.ts && echo APPROVED")
        self.drop(t, "arena-ai", "gpt-x", GOOD)
        self.drop(t, "human", "carlos", GOOD2)
        t = self.ingest(t)
        self.assertTrue(all(e.critic_pass and not e.critic_modified for e in t.entrants))
        self.assertIn("APPROVED", self.entrant(t, "A").critic_tail)
        self.assertEqual(self.close(t).status, "needs_pick")

        rejecting = self.critic_tournament("echo REJECTED: naming >&2; exit 1", guard="hash", tournament_id="rej")
        self.drop(rejecting, "arena-ai", "gpt-x", GOOD)
        rejecting = self.ingest(rejecting)
        entrant = self.entrant(rejecting, "A")
        self.assertFalse(entrant.critic_pass)
        self.assertFalse(entrant.critic_modified)
        self.assertIn("REJECTED", entrant.critic_tail)
        self.assertEqual(self.close(rejecting).status, "salvage")

    def test_critic_guard_sh_runs_the_critic_inside_the_read_only_window(self) -> None:
        if shutil.which("git") is None or not orc.CRITIC_GUARD.is_file():
            self.skipTest("git or bin/critic-guard.sh not available")
        isolated = self.tmp / "guard-side-effects"
        env = {"ORACFIT_GUARD_DIR": str(isolated / "guard"), "ORACFIT_ROOT": str(isolated),
               "ORACFIT_CENTRAL_LEDGER": str(isolated / "ledger.jsonl"),
               "INCIDENTS_DIR": str(isolated / "incidents"), "ORACFIT_GUARD_POLL_S": "0.2"}
        (isolated / "incidents").mkdir(parents=True)
        real_incidents = len(list((ROOT / "incidents").glob("*.md")))

        clean = self.critic_tournament("grep -q newName src/example.ts && echo APPROVED", guard="critic-guard")
        self.drop(clean, "arena-ai", "gpt-x", GOOD)
        with mock.patch.dict(os.environ, env), contextlib.redirect_stderr(self.err):
            clean = self.ingest(clean)
        entrant = self.entrant(clean, "A")
        self.assertEqual((entrant.critic_guard, entrant.critic_pass, entrant.critic_modified), ("critic-guard", True, False))
        self.assertIn("LIMPO", entrant.critic_tail)
        self.assertEqual(list((isolated / "incidents").glob("*.md")), [])

        rogue = self.open(tournament_id="rogue",
                          track_list=tracks({"arena-ai": {"name": "arena-ai", "kind": "external", "deadline": FUTURE}}),
                          critic={"command": "echo b >> src/example.ts && echo APPROVED", "timeout": 20,
                                  "guard": "critic-guard"})
        self.drop(rogue, "arena-ai", "gpt-x", GOOD)
        with mock.patch.dict(os.environ, env), contextlib.redirect_stderr(self.err):
            rogue = self.ingest(rogue)
        entrant = self.entrant(rogue, "A")
        self.assertEqual(entrant.critic_guard, "critic-guard")
        self.assertTrue(entrant.critic_modified)
        self.assertFalse(entrant.critic_pass)
        self.assertEqual(len(list((isolated / "incidents").glob("*.md"))), 1, "the guard quarantined the copy")
        self.assertIn('"event": "guard_quarantine"', (isolated / "ledger.jsonl").read_text())
        self.assertEqual(self.close(rogue).status, "salvage")
        self.assertEqual(len(list((ROOT / "incidents").glob("*.md"))), real_incidents, "the real incidents/ is untouched")

    # -- gateway track

    def test_gateway_track_reuses_arena_battle_and_records_the_track_name(self) -> None:
        t = self.open()
        with contextlib.redirect_stderr(self.err):
            t = orc.run_track(t, "gateway", self.arena_dir, self.gateway, self.tel)
        # arena_battle labels gateway answers in model-id order: bad-c is A, good-a is B.
        good = next(e for e in t.entrants if e.model == "good-a")
        bad = next(e for e in t.entrants if e.model == "bad-c")
        self.assertEqual(([e.label for e in t.entrants], good.oracle_pass, bad.oracle_pass), (["A", "B"], True, False))
        self.assertEqual((good.track, bad.track), ("gateway", "gateway"))
        self.assertEqual(CALLS, {"good-a": 1, "bad-c": 1})
        blind = json.loads((self.arena_dir / "t1.json").read_text())
        self.assertNotIn("bad-c", json.dumps(blind["entrants"]))
        self.assertEqual(blind["tracks"][0]["models"], ["good-a", "bad-c"], "the candidate set stays public")
        self.assertEqual(self.close(t).status, "decided")
        rows = {r["run_id"]: r for r in self.rows()}
        self.assertEqual((rows["t1-A"]["hardware_tier"], rows["t1-A"]["lost_battle"]), ("gateway", True))
        self.assertEqual((rows["t1-B"]["hardware_tier"], rows["t1-B"]["oracle_pass"]), ("gateway", True))

    def test_run_track_after_the_deadline_is_late_and_needs_no_gateway_for_local(self) -> None:
        t = self.open(tracks({"gateway": {"name": "gateway", "kind": "gateway", "models": ["good-a"],
                                          "deadline": PAST}}))
        with self.assertRaisesRegex(orc.OrchestratorError, "needs a gateway"):
            orc.run_track(t, "gateway", self.arena_dir)
        with contextlib.redirect_stderr(self.err):
            t = orc.run_track(t, "gateway", self.arena_dir, self.gateway, self.tel)
        self.assertTrue(self.entrant(t, "A").late)
        self.assertEqual(next(tr.status for tr in t.tracks if tr.name == "gateway"), "late")

    # -- CLI

    def cli(self, *args: str) -> tuple[int, dict]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = orc.main(["--arena-dir", str(self.arena_dir), "--telemetry-dir", str(self.tel), *args])
        return code, json.loads(out.getvalue().strip().splitlines()[-1])

    def test_cli_json_outputs_and_errors(self) -> None:
        code, out = self.cli("open", str(self.tournament_file()), "--id", "cli1")
        self.assertEqual((code, out["event"], out["tournament_id"]), (0, "arena_tournament_opened", "cli1"))
        code, out = self.cli("status", "cli1")
        self.assertEqual((code, out["event"], out["status"]), (0, "arena_tournament_status", "open"))
        self.drop(orc.load("cli1", self.arena_dir), "arena-ai", "gpt-x", GOOD)
        self.drop(orc.load("cli1", self.arena_dir), "human", "carlos", GOOD2)
        code, out = self.cli("ingest", "cli1")
        self.assertEqual((code, out["event"], len(out["entrants"])), (0, "arena_ingested", 2))
        code, out = self.cli("close", "cli1")
        self.assertEqual((code, out["event"], out["status"]), (0, "arena_tournament_closed", "needs_pick"))
        self.assertNotIn("model", out["entrants"][0])
        code, out = self.cli("pick", "cli1", "B", "--by", "human")
        self.assertEqual((code, out["event"], out["status"], out["winner_label"]), (0, "arena_pick", "decided", "B"))
        self.assertEqual(out["entrants"][1]["model"], "carlos")

        code, out = self.cli("status", "nope")
        self.assertEqual((code, out["event"], out["kind"]), (1, "arena_orchestrator_error", "OrchestratorError"))
        code, out = self.cli("ingest", "cli1")
        self.assertEqual(code, 1)
        self.assertIn("not open", out["error"])
        (self.tmp / "edited.txt").write_text(GOOD)
        code, out = self.cli("salvage", "cli1", "A", "--answer-file", str(self.tmp / "edited.txt"), "--by", "human")
        self.assertEqual(code, 1)
        self.assertIn("not salvage", out["error"])

    def test_cli_salvage_records_salvage_pick(self) -> None:
        self.cli("open", str(self.tournament_file()), "--id", "cli2")
        t = orc.load("cli2", self.arena_dir)
        self.drop(t, "arena-ai", "gpt-x", BAD)
        self.cli("ingest", "cli2")
        code, out = self.cli("close", "cli2")
        self.assertEqual(out["status"], "salvage")
        (self.tmp / "edited.txt").write_text(GOOD)
        code, out = self.cli("salvage", "cli2", "A", "--answer-file", str(self.tmp / "edited.txt"), "--by", "opus")
        self.assertEqual((code, out["event"], out["status"], out["salvaged"]), (0, "arena_salvage", "decided", True))
        row = next(r for r in self.rows() if r["run_id"] == "cli2-A-salvage")
        self.assertEqual((row["salvage_pick"], row["hardware_tier"]), (True, "arena-ai"))

    def test_contract_drift_is_a_typed_error_on_the_cli(self) -> None:
        self.cli("open", str(self.tournament_file()), "--id", "cli3")
        t = orc.load("cli3", self.arena_dir)
        self.drop(t, "arena-ai", "gpt-x", GOOD)
        (self.hidden / "check.sh").write_text("true\n")
        code, out = self.cli("ingest", "cli3")
        self.assertEqual((code, out["kind"]), (1, "ContractDrift"))
        self.assertIn("hidden:check.sh", out["error"])
        self.assertEqual(len(orc.load("cli3", self.arena_dir).entrants), 0)

    def test_list_tournaments_summarizes_and_declares_unreadable_states(self) -> None:
        self.cli("open", str(self.tournament_file()), "--id", "cli4")
        listed = orc.list_tournaments(self.arena_dir)
        self.assertEqual([(item["id"], item["status"], len(item["tracks"])) for item in listed], [("cli4", "open", 4)])
        (self.arena_dir / "broken.key.json").write_text("{not json")
        listed = orc.list_tournaments(self.arena_dir)
        self.assertIn("error", next(item for item in listed if item["id"] == "broken"))


# ---------------------------------------------------------------- panel routes (no socket)

class _Headers(dict):
    """Just enough of http.server's headers for the handler: case-insensitive get."""


def load_panel_module():
    spec = importlib.util.spec_from_file_location("oracfit_panel_server", ROOT / "bin" / "oracfit-panel-server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PanelArenaRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.panel = load_panel_module()

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="test-arena-panel."))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.workdir = self.tmp / "repo"
        (self.workdir / "src").mkdir(parents=True)
        (self.workdir / "src/example.ts").write_text("export const oldName = 1;\n")
        spec_file = self.tmp / "spec.json"
        spec_file.write_text(json.dumps({
            "id": "rename", "task_class": "MECANICO_TRANSFORM",
            "backend_contract": {"files": ["src/example.ts"]},
            "oracle": {"command": "grep -q newName src/example.ts"},
        }))
        self.arena_dir = self.tmp / "arena"
        self.tournament_file = self.tmp / "t.json"
        self.tournament_file.write_text(json.dumps({
            "id": "p1", "spec": "spec.json", "workdir": "repo",
            "tracks": [{"name": "arena-ai", "kind": "external", "deadline": FUTURE},
                       {"name": "human", "kind": "human", "deadline": FUTURE}],
        }))
        self.quiet = contextlib.redirect_stderr(io.StringIO())
        self.quiet.__enter__()
        self.addCleanup(self.quiet.__exit__, None, None, None)
        self.t = orc.open_tournament(self.tournament_file, self.arena_dir)

    def drop(self, track: str, stem: str, text: str) -> None:
        (self.arena_dir / "p1/inbox" / track / f"{stem}.txt").write_text(text)

    def handler(self, client: str = "127.0.0.1", headers: dict | None = None, body: dict | None = None):
        handler = object.__new__(self.panel.OracfitPanelHandler)
        handler.client_address = (client, 4242)
        handler.headers = _Headers({"Host": "127.0.0.1:8080", **(headers or {})})
        raw = json.dumps(body).encode() if body is not None else b""
        handler.headers["Content-Length"] = str(len(raw))
        handler.rfile = io.BytesIO(raw)
        handler.wfile = io.BytesIO()
        handler.logs_dir = self.tmp / "logs"
        handler.oracfit_root = ROOT
        handler.statuses: list[int] = []
        handler.send_response = lambda status, message=None: handler.statuses.append(status)
        handler.send_error = lambda status, message=None, explain=None: handler.statuses.append(status)
        handler.send_header = lambda *args, **kwargs: None
        handler.end_headers = lambda: None
        return handler

    def reply(self, handler) -> dict:
        return json.loads(handler.wfile.getvalue() or b"{}")

    # -- pure guard functions

    def test_same_origin_rules(self) -> None:
        same = self.panel.same_origin
        self.assertTrue(same({"Host": "127.0.0.1:8080", "Origin": "http://127.0.0.1:8080"}))
        self.assertTrue(same({"Host": "127.0.0.1:8080", "Referer": "http://127.0.0.1:8080/arena.html#p1"}))
        self.assertFalse(same({"Host": "127.0.0.1:8080"}), "no Origin/Referer")
        self.assertFalse(same({"Host": "127.0.0.1:8080", "Origin": "https://evil.example"}))
        self.assertFalse(same({"Host": "127.0.0.1:8080", "Origin": "null"}))
        self.assertFalse(same({"Host": "127.0.0.1:8080", "Origin": "http://127.0.0.1:9999"}))
        self.assertFalse(same({"Host": "127.0.0.1:8080", "Referer": "javascript:alert(1)"}))
        self.assertFalse(same({"Origin": "http://127.0.0.1:8080"}), "no Host")

    def test_write_guard_matrix(self) -> None:
        allowed = self.panel.arena_write_allowed
        good = {"Host": "127.0.0.1:8080", "Origin": "http://127.0.0.1:8080"}
        token = self.panel.ARENA_TOKEN
        self.assertEqual(allowed("10.0.0.5", good, token), (False, "arena writes are local-only"))
        self.assertEqual(allowed("::1", {}, token)[0], False, "cross-site or absent origin")
        self.assertEqual(allowed("::1", {"Host": "127.0.0.1:8080", "Origin": "http://evil.example"}, token)[0], False)
        self.assertEqual(allowed("127.0.0.1", good, None)[0], False, "missing token")
        self.assertEqual(allowed("127.0.0.1", good, "wrong")[0], False, "wrong token")
        self.assertEqual(allowed("127.0.0.1", good, token), (True, ""))
        self.assertEqual(allowed("127.0.0.1", {"Host": "localhost:8765", "Origin": "http://localhost:8765"}, token)[0], True)
        self.assertEqual(allowed("::1", {"Host": "[::1]:8765", "Origin": "http://[::1]:8765"}, token)[0], True)
        self.assertEqual(len(token), 43)

    def test_dns_rebinding_is_refused(self) -> None:
        # A hostile domain resolved to 127.0.0.1: socket is local and Host/Origin match each other.
        rebound = {"Host": "evil.example:8765", "Origin": "http://evil.example:8765"}
        ok, why = self.panel.arena_write_allowed("127.0.0.1", rebound, self.panel.ARENA_TOKEN)
        self.assertFalse(ok)
        self.assertIn("rebinding", why)
        self.assertFalse(self.panel.host_is_loopback(rebound))
        self.assertFalse(self.panel.host_is_loopback({}))
        self.assertTrue(self.panel.host_is_loopback({"Host": "127.0.0.1"}))

    # -- handler methods, no socket

    def test_token_route_refuses_a_rebound_host(self) -> None:
        rebound = self.handler(headers={"Host": "evil.example:8765"})
        rebound._handle_gui_arena_token()
        self.assertEqual(rebound.statuses, [403])
        self.assertNotIn(self.panel.ARENA_TOKEN, json.dumps(self.reply(rebound)))
        local = self.handler()
        local._handle_gui_arena_token()
        self.assertEqual(local.statuses, [200])

    def test_read_routes_are_local_only_and_blind_until_decided(self) -> None:
        remote = self.handler(client="192.168.1.9")
        remote._handle_gui_arena_list()
        self.assertEqual(remote.statuses, [403])
        self.assertFalse(self.reply(remote)["ok"])

        local = self.handler()
        local._handle_gui_arena_list()
        self.assertEqual(local.statuses, [200])
        self.assertEqual([item["id"] for item in self.reply(local)["tournaments"]], ["p1"])

        local = self.handler()
        local._handle_gui_arena_token()
        self.assertEqual(self.reply(local)["token"], self.panel.ARENA_TOKEN)
        remote = self.handler(client="192.168.1.9")
        remote._handle_gui_arena_token()
        self.assertEqual(remote.statuses, [403])

        self.drop("arena-ai", "gpt-x", GOOD)
        orc.ingest(self.t, self.arena_dir)
        local = self.handler()
        local._handle_gui_arena_detail("p1")
        self.assertEqual(local.statuses, [200])
        detail = self.reply(local)["tournament"]
        self.assertNotIn("gpt-x", json.dumps(detail))
        self.assertEqual(detail["entrants"][0]["label"], "A")
        local = self.handler()
        local._handle_gui_arena_detail("bad id")
        self.assertEqual(local.statuses, [400])
        local = self.handler()
        local._handle_gui_arena_detail("ghost")
        self.assertEqual(local.statuses, [404])

    def test_write_routes_refuse_non_local_cross_origin_and_missing_token(self) -> None:
        self.drop("arena-ai", "gpt-x", GOOD)
        self.drop("human", "carlos", GOOD2)
        orc.ingest(self.t, self.arena_dir)
        self.t = orc.close(self.t, self.arena_dir, self.tmp / "telemetry")
        self.assertEqual(self.t.status, "needs_pick")
        payload = {"label": "A", "by": "human"}

        remote = self.handler(client="192.168.1.9", body=payload)
        remote._handle_gui_arena_write("p1", "pick")
        self.assertEqual(remote.statuses, [403])
        self.assertIn("local-only", self.reply(remote)["error"])
        self.assertTrue(remote.close_connection)

        cross = self.handler(headers={"Origin": "https://evil.example", "X-Arena-Token": self.panel.ARENA_TOKEN}, body=payload)
        cross._handle_gui_arena_write("p1", "pick")
        self.assertEqual(cross.statuses, [403])
        self.assertIn("cross-site", self.reply(cross)["error"])

        absent = self.handler(headers={"Origin": "http://127.0.0.1:8080"}, body=payload)
        absent._handle_gui_arena_write("p1", "pick")
        self.assertEqual(absent.statuses, [403])
        self.assertIn("token", self.reply(absent)["error"])

        self.assertEqual(orc.load("p1", self.arena_dir).status, "needs_pick", "refused writes change nothing")

        valid = self.handler(headers={"Origin": "http://127.0.0.1:8080", "X-Arena-Token": self.panel.ARENA_TOKEN},
                             body=payload)
        valid._handle_gui_arena_write("p1", "pick")
        self.assertEqual(valid.statuses, [200])
        out = self.reply(valid)["tournament"]
        self.assertEqual((out["status"], out["winner_label"], out["picked_by"]), ("decided", "A", "human"))
        self.assertEqual(out["entrants"][0]["model"], "gpt-x", "models are revealed once decided")

        again = self.handler(headers={"Origin": "http://127.0.0.1:8080", "X-Arena-Token": self.panel.ARENA_TOKEN},
                             body=payload)
        again._handle_gui_arena_write("p1", "pick")
        self.assertEqual(again.statuses, [409])

    def test_salvage_route_re_judges_the_edited_text_through_the_oracle(self) -> None:
        self.drop("arena-ai", "gpt-x", BAD)
        orc.ingest(self.t, self.arena_dir)
        self.t = orc.close(self.t, self.arena_dir, self.tmp / "telemetry")
        self.assertEqual(self.t.status, "salvage")
        origin = {"Origin": "http://127.0.0.1:8080", "X-Arena-Token": self.panel.ARENA_TOKEN}

        missing = self.handler(headers=origin, body={"label": "A", "by": "human"})
        missing._handle_gui_arena_write("p1", "salvage")
        self.assertEqual(missing.statuses, [400])

        still_bad = self.handler(headers=origin, body={"label": "A", "by": "human", "answer": FUZZY})
        still_bad._handle_gui_arena_write("p1", "salvage")
        self.assertEqual(still_bad.statuses, [200])
        self.assertEqual(self.reply(still_bad)["tournament"]["status"], "salvage")

        fixed = self.handler(headers=origin, body={"label": "A", "by": "opus", "answer": GOOD})
        fixed._handle_gui_arena_write("p1", "salvage")
        self.assertEqual(fixed.statuses, [200])
        out = self.reply(fixed)["tournament"]
        self.assertEqual((out["status"], out["winner_label"], out["salvaged"]), ("decided", "A", True))
        rows = telemetry.read_runs(self.tmp / "telemetry")
        self.assertEqual([r["run_id"] for r in rows if r["salvage_pick"]], ["p1-A-salvage"])
        self.assertEqual((self.workdir / "src/example.ts").read_text(), "export const oldName = 1;\n",
                         "the workdir itself is never touched by a judge")

        bad_label = self.handler(headers=origin, body={"label": "../x", "by": "human", "answer": GOOD})
        bad_label._handle_gui_arena_write("p1", "salvage")
        self.assertEqual(bad_label.statuses, [400])
        bad_by = self.handler(headers=origin, body={"label": "B", "by": "root", "answer": GOOD})
        bad_by._handle_gui_arena_write("p1", "salvage")
        self.assertEqual(bad_by.statuses, [400])


if __name__ == "__main__":
    unittest.main(verbosity=1)
