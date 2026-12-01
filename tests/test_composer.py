#!/usr/bin/env python3
"""Deterministic unit tests for Milestone 3: the triple-path local injection composer.

Run: python3 tests/test_composer.py   (or bash tests/test-composer.sh)

No network. Every test builds its own corpus, telemetry and registry in a
temporary directory, so the real .dispatch/, docs/ and library/ of this
checkout are never read or touched. The composition is checked to be
byte-identical across runs.
"""
from __future__ import annotations

import ast
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

import arena_battle as arena  # noqa: E402
import lib_composer as composer  # noqa: E402
import lib_mam as mam  # noqa: E402
import lib_rag as rag  # noqa: E402
import lib_vaccines as vaccines  # noqa: E402
from lib_spec_library import is_quarantine_path  # noqa: E402
from lib_local_telemetry import RunRecord, record_run  # noqa: E402
from lib_spec_schema import validate_blueprint  # noqa: E402


def make_tmp(testcase: unittest.TestCase) -> Path:
    directory = Path(tempfile.mkdtemp()).resolve()
    testcase.addCleanup(shutil.rmtree, directory, ignore_errors=True)
    return directory


def write_spec(directory: Path, name: str, **fields: object) -> Path:
    data = {"id": name, "task_class": "MECANICO_TRANSFORM", **fields}
    path = directory / f"{name}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


# ---------------------------------------------------------------- path 1: BM25

class RagTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = make_tmp(self)
        self.work = self.tmp / "work"
        self.work.mkdir()
        (self.work / "src").mkdir()
        (self.work / "src" / "example.ts").write_text("export const oldName = 1;\n", encoding="utf-8")
        self.docs = self.tmp / "docs"
        self.docs.mkdir()
        self.lib = self.tmp / "library"

    def spec(self) -> object:
        return validate_blueprint({"id": "rename", "task_class": "MECANICO_TRANSFORM",
                                   "backend_contract": {"files": ["src/example.ts"], "interface": "rename oldName everywhere"},
                                   "constraints": ["no new dependencies"]})

    def test_chunk_ids_are_stable_and_line_based(self) -> None:
        text = "\n".join(f"line {i}" for i in range(45))
        first = rag.chunk_text("a.txt", text, "docs")
        second = rag.chunk_text("a.txt", text, "docs")
        self.assertEqual([c.id for c in first], [c.id for c in second])
        self.assertEqual([c.id for c in first], ["a.txt:1-20", "a.txt:21-40", "a.txt:41-45"])
        self.assertEqual(rag.chunk_text("empty.txt", "", "docs"), [])

    def test_bm25_ranks_the_relevant_chunk_first_and_ties_break_by_id(self) -> None:
        (self.docs / "alpha.md").write_text("zebra zebra zebra\nother words here\n", encoding="utf-8")
        (self.docs / "beta.md").write_text("nothing relevant at all\n", encoding="utf-8")
        (self.docs / "gamma.md").write_text("zebra\n", encoding="utf-8")
        hits = rag.search(rag.build_index(rag.docs_chunks(self.docs)), "zebra")
        ids = [h.chunk.id for h in hits]
        self.assertEqual(sorted(ids), ["docs/alpha.md:1-2", "docs/gamma.md:1-1"])  # beta matches nothing: never returned
        self.assertEqual(rag.search(rag.build_index(rag.docs_chunks(self.docs)), "absent"), [])
        # term frequency saturates (k1) and a shorter document is favoured (b): gamma (1 token) beats
        # alpha (6 tokens, 3 hits). That is the ranking, so the test pins it instead of a hunch.
        self.assertEqual(ids, ["docs/gamma.md:1-1", "docs/alpha.md:1-2"])
        self.assertGreater(hits[0].score, hits[1].score)
        # identical content -> identical score -> the tie is broken by id, not by directory order
        (self.docs / "aaa.md").write_text("zebra\n", encoding="utf-8")
        hits = rag.search(rag.build_index(rag.docs_chunks(self.docs)), "zebra")
        ids = [h.chunk.id for h in hits]
        scores = {h.chunk.id: h.score for h in hits}
        self.assertEqual(scores["docs/aaa.md:1-1"], scores["docs/gamma.md:1-1"])  # a real tie
        self.assertEqual(ids, sorted(ids, key=lambda i: (-scores[i], i)))
        self.assertLess(ids.index("docs/aaa.md:1-1"), ids.index("docs/gamma.md:1-1"))
        # and the ranking is reproducible: the same index queried twice gives the same order
        again = rag.search(rag.build_index(rag.docs_chunks(self.docs)), "zebra")
        self.assertEqual([h.chunk.id for h in again], ids)
        self.assertEqual([h.score for h in again], [h.score for h in hits])

    def test_corpus_covers_contract_library_and_docs(self) -> None:
        spec = self.spec()
        (self.lib / "local").mkdir(parents=True)
        (self.lib / "local" / "tips.yaml").write_text("id: tips\ntask_class: COPY\nconstraints: [\"rename oldName\"]\n",
                                                      encoding="utf-8")
        (self.docs / "guide.md").write_text("how to rename oldName safely\n", encoding="utf-8")
        with mock.patch.object(rag, "community_entries", return_value=[]):
            corpus = rag.build_corpus(spec, self.work, self.lib, self.docs)
        sources = sorted({c.source for c in corpus})
        self.assertEqual(sources, ["contract", "docs", "library"])
        self.assertTrue(any(c.id.startswith("src/example.ts:") for c in corpus))
        self.assertTrue(any(c.id.startswith("library/local/tips.yaml:") for c in corpus))
        self.assertTrue(any(c.id.startswith("docs/guide.md:") for c in corpus))

    def test_quarantine_is_never_retrieved(self) -> None:
        quarantine = self.lib / "quarantine" / "evil"
        quarantine.mkdir(parents=True)
        (quarantine / "spec.yaml").write_text("id: evil\ntask_class: COPY\nconstraints: [\"rename oldName everywhere zebra\"]\n",
                                              encoding="utf-8")
        with mock.patch.object(rag, "community_entries", return_value=[]):
            corpus = rag.build_corpus(self.spec(), self.work, self.lib, self.docs)
        self.assertFalse(any("quarantine" in c.id or "evil" in c.id for c in corpus))
        hits = rag.search(rag.build_index(corpus), "rename oldName everywhere zebracorn")
        self.assertFalse(any("evil" in h.chunk.id for h in hits))
        self.assertTrue(is_quarantine_path(quarantine / "spec.yaml", self.lib))

    def test_contract_chunks_only_read_existing_files(self) -> None:
        spec = validate_blueprint({"id": "rename", "task_class": "MECANICO_TRANSFORM",
                                   "backend_contract": {"files": ["src/example.ts", "src/missing.ts"], "interface": "x"}})
        chunks = rag.contract_chunks(spec, self.work)
        self.assertEqual([c.id for c in chunks], ["src/example.ts:1-1"])

    def test_contract_files_outside_the_workdir_are_refused(self) -> None:
        secret = Path(self.tmp) / "outside-secret.txt"
        secret.write_text("PRIVATE KEY MATERIAL\n", encoding="utf-8")
        for bad in (str(secret), "../outside-secret.txt", "src/../../outside-secret.txt"):
            spec = validate_blueprint({"id": "escape", "task_class": "MECANICO_TRANSFORM",
                                       "backend_contract": {"files": [bad], "interface": "x"}})
            with self.assertRaises(rag.RagError):
                rag.contract_chunks(spec, self.work)

    def test_cli_emits_json(self) -> None:
        spec_path = write_spec(self.tmp, "cli", backend_contract={"files": ["src/example.ts"], "interface": "rename oldName"})
        (self.docs / "guide.md").write_text("rename oldName\n", encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(rag, "community_entries", return_value=[]):
            rc = rag.main(["search", "--spec", str(spec_path), "--workdir", str(self.work), "--top", "1",
                           "--library-dir", str(self.lib), "--docs-dir", str(self.docs)])
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["event"], "rag_search")
        self.assertLessEqual(len(payload["hits"]), 1)


# ---------------------------------------------------------------- path 2: MAM

class MamTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = make_tmp(self)
        self.tel = self.tmp / "telemetry"

    def record(self, model: str, reason: str, passed: bool = False, task_class: str = "MECANICO_TRANSFORM") -> None:
        record_run(RunRecord(run_id=f"{model}-{reason[:8]}-{self.n}", task_class=task_class, model=model,
                             oracle_pass=passed, failure_trace={} if passed else {"reason": reason, "oracle_tail": ""}), self.tel)
        self.n += 1
    n = 0

    def test_cold_start_is_empty_never_invented(self) -> None:
        self.assertEqual(mam.mam_notes("ghost-model", "MECANICO_TRANSFORM", self.tel), [])
        self.assertEqual(mam.render_notes([]), "")
        self.record("solo", "oracle_fail")
        self.assertEqual(mam.mam_notes("solo", "MECANICO_TRANSFORM", self.tel), [])  # 1 run is below MIN_SAMPLE

    def test_infra_errors_are_excluded_and_other_models_are_ignored(self) -> None:
        for i in range(4):
            self.record("m1", "gateway_error:503")
            self.record("m1", "rerouted_to:other")
            self.record("m1", "oracle_timeout")
        self.assertEqual(mam.mam_notes("m1", "MECANICO_TRANSFORM", self.tel), [])  # only infra: nothing to learn
        self.record("m2", "search_matched_0_times:src/a.ts")
        self.assertEqual(mam.mam_notes("m1", "MECANICO_TRANSFORM", self.tel), [])  # m2's failure is not m1's
        self.assertEqual(len(mam.mam_notes("m2", "MECANICO_TRANSFORM", self.tel)), 0)  # still below MIN_SAMPLE
        self.assertEqual(mam.is_infra_reason("gateway_error:503"), True)
        self.assertEqual(mam.is_infra_reason("search_matched_0_times:src/a.ts"), False)

    def test_notes_carry_counts_and_cluster_by_prefix(self) -> None:
        self.n = 0
        for _ in range(3):
            self.record("m", "search_matched_0_times:src/a.ts")
        self.record("m", "search_matched_2_times:src/b.ts")
        self.record("m", "oracle_fail")
        self.record("m", "search_matched_3_times:src/c.ts")
        notes = mam.mam_notes("m", "MECANICO_TRANSFORM", self.tel)
        reasons = [n.reason for n in notes]
        self.assertEqual(reasons[0], "search_matched_0_times")  # most frequent first
        self.assertEqual(reasons.count("search_matched_many"), 1)  # 2_times and 3_times clustered together
        zero = notes[0]
        self.assertEqual((zero.count, zero.of), (3, 6))
        self.assertIn("3 of your last 6 attempts on MECANICO_TRANSFORM", zero.text)
        self.assertIn("copy it exactly", zero.text)
        many = next(n for n in notes if n.reason == "search_matched_many")
        self.assertEqual(many.count, 2)
        rendered = mam.render_notes(notes)
        self.assertTrue(rendered.startswith("Known pitfalls for you on this task class"))
        self.assertIn("- 3 of your last 6", rendered)

    def test_window_limits_the_sample(self) -> None:
        self.n = 0
        for _ in range(10):
            self.record("w", "oracle_fail")
        notes = mam.mam_notes("w", "MECANICO_TRANSFORM", self.tel, window=4)
        self.assertEqual((notes[0].count, notes[0].of, notes[0].window), (4, 4, 4))


# ---------------------------------------------------------------- path 3: vaccines

class VaccineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = make_tmp(self)
        self.tel = self.tmp / "telemetry"
        self.vac = self.tmp / "vaccines"

    def record(self, model: str, reason: str, task_class: str = "MECANICO_TRANSFORM") -> None:
        self.n += 1
        record_run(RunRecord(run_id=f"{model}-{self.n}", task_class=task_class, model=model, oracle_pass=False,
                             failure_trace={"reason": reason, "oracle_tail": ""}), self.tel)
    n = 0

    def test_collect_proposes_candidates_from_synthetic_traces(self) -> None:
        for _ in range(3):
            self.record("m1", "search_matched_0_times:src/a.ts")
        self.record("m2", "search_matched_0_times:src/b.ts")
        self.record("m1", "oracle_fail")
        self.record("m1", "gateway_error:503")  # infra: never a candidate
        self.record("m1", "search_matched_0_times:src/a.ts", task_class="COPY")
        candidates = vaccines.collect(self.tel, self.vac, min_evidence=2)
        self.assertEqual([c.id for c in candidates], ["vac-mecanico_transform-search-matched-0-times"])
        self.assertTrue(all(vaccines.ID_OK.match(c.id) for c in candidates))
        top = candidates[0]
        self.assertEqual((top.task_class, top.pattern, top.evidence_n, top.status),
                         ("MECANICO_TRANSFORM", "search_matched_0_times", 4, "candidate"))
        self.assertEqual(top.models, ["m1", "m2"])
        path = vaccines.candidates_path(self.vac)
        self.assertTrue(path.is_file())
        rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(rows[0]["id"], top.id)
        self.assertEqual(rows[0]["status"], "candidate")

    def test_collect_with_no_evidence_writes_an_empty_file(self) -> None:
        self.assertEqual(vaccines.collect(self.tel, self.vac), [])
        self.assertEqual(vaccines.read_candidates(self.vac), [])
        self.assertEqual(vaccines.load_registry(self.vac), [])  # no registry yet: cold start

    def test_registry_validation_refuses_missing_adapter_file(self) -> None:
        adapter = {"id": "vac-adapter-x", "task_class": "COPY", "kind": "adapter",
                   "path": str(self.tmp / "missing.safetensors"), "runner_flag": "--lora {path}"}
        with self.assertRaisesRegex(vaccines.VaccineError, "adapter file not found"):
            vaccines.validate_registry([adapter])
        real = self.tmp / "real.bin"
        real.write_bytes(b"weights")
        good = {**adapter, "path": str(real)}
        self.assertEqual(vaccines.validate_registry([good]), [good])
        with self.assertRaisesRegex(vaccines.VaccineError, "runner_flag"):
            vaccines.validate_registry([{**good, "runner_flag": "--lora"}])

    def test_registry_validation_refuses_duplicate_ids_and_unknown_task_class(self) -> None:
        prompt = {"id": "vac-dup", "task_class": "COPY", "kind": "prompt", "instruction": "copy SEARCH verbatim"}
        with self.assertRaisesRegex(vaccines.VaccineError, "duplicate vaccine id"):
            vaccines.validate_registry([prompt, prompt])
        with self.assertRaisesRegex(vaccines.VaccineError, "task_class"):
            vaccines.validate_registry([{**prompt, "task_class": "NOPE"}])
        with self.assertRaisesRegex(vaccines.VaccineError, "instruction"):
            vaccines.validate_registry([{**prompt, "instruction": "  "}])
        with self.assertRaisesRegex(vaccines.VaccineError, "JSON list"):
            vaccines.validate_registry({"id": "x"})
        for bad in ("Bad Id", "", "../x"):
            with self.subTest(bad=bad), self.assertRaises(vaccines.VaccineError):
                vaccines.validate_registry([{**prompt, "id": bad}])

    def test_matching_honours_task_class_and_models(self) -> None:
        prompt = {"id": "vac-p", "task_class": "COPY", "kind": "prompt", "instruction": "x", "models": ["m1"]}
        every = {"id": "vac-all", "task_class": "COPY", "kind": "prompt", "instruction": "y"}
        registry = [prompt, every]
        self.assertEqual([v["id"] for v in vaccines.matching(registry, "COPY", "m1")], ["vac-p", "vac-all"])
        self.assertEqual([v["id"] for v in vaccines.matching(registry, "COPY", "m2")], ["vac-all"])
        self.assertEqual(vaccines.matching(registry, "T0", "m1"), [])

    def test_promote_writes_a_validated_entry_and_refuses_before_writing(self) -> None:
        for _ in range(2):
            self.record("m1", "oracle_fail")
        candidates = vaccines.collect(self.tel, self.vac)
        self.assertEqual(len(candidates), 1)
        cid = candidates[0].id
        with self.assertRaises(vaccines.VaccineError):
            vaccines.promote(cid, "adapter", self.vac, path=str(self.tmp / "nope.bin"))  # file missing
        self.assertFalse(vaccines.registry_path(self.vac).exists())  # nothing written
        entry = vaccines.promote(cid, "prompt", self.vac, instruction="Re-read the constraints before answering.")
        self.assertEqual((entry["kind"], entry["id"]), ("prompt", cid))
        registry = vaccines.load_registry(self.vac)
        self.assertEqual(registry[0]["instruction"], "Re-read the constraints before answering.")
        with self.assertRaisesRegex(vaccines.VaccineError, "duplicate"):
            vaccines.promote(cid, "prompt", self.vac, instruction="again")
        with self.assertRaisesRegex(vaccines.VaccineError, "unknown candidate"):
            vaccines.promote("vac-nope", "prompt", self.vac, instruction="x")

    def test_cli_collect_and_validate(self) -> None:
        for _ in range(2):
            self.record("m1", "no_file_blocks")
        out = io.StringIO()
        with redirect_stdout(out):
            rc = vaccines.main(["collect", "--telemetry-dir", str(self.tel), "--vaccines-dir", str(self.vac)])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["count"], 1)
        out = io.StringIO()
        with redirect_stdout(out):
            rc = vaccines.main(["validate", "--vaccines-dir", str(self.vac)])
        self.assertEqual((rc, json.loads(out.getvalue())["count"]), (0, 0))
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            rc = vaccines.main(["promote", "--candidate", "nope", "--kind", "prompt", "--vaccines-dir", str(self.vac)])
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(err.getvalue())["event"], "vaccine_error")


# ---------------------------------------------------------------- composer

class ComposerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = make_tmp(self)
        self.work = self.tmp / "work"
        (self.work / "src").mkdir(parents=True)
        (self.work / "src" / "example.ts").write_text("export const oldName = 1;\n", encoding="utf-8")
        self.docs = self.tmp / "docs"
        self.docs.mkdir()
        self.lib = self.tmp / "library"
        self.tel = self.tmp / "telemetry"
        self.vac = self.tmp / "vaccines"
        self.spec = validate_blueprint({"id": "rename", "task_class": "MECANICO_TRANSFORM",
                                        "backend_contract": {"files": ["src/example.ts"], "interface": "rename oldName everywhere"},
                                        "constraints": ["no new dependencies"]})
        self.n = 0

    def compose(self, model: str = "m1", budget: int = 100000) -> composer.ComposedContext:
        with mock.patch.object(rag, "community_entries", return_value=[]), \
             mock.patch.object(rag, "local_entries", return_value=[]):
            return composer.compose(self.spec, model, budget, workdir=self.work, telemetry_dir=self.tel,
                                    vaccines_dir=self.vac, library_root=self.lib, docs_dir=self.docs)

    def doc(self, name: str, text: str) -> None:
        (self.docs / name).write_text(text, encoding="utf-8")

    def record_failure(self, model: str, reason: str) -> None:
        self.n += 1
        record_run(RunRecord(run_id=f"{model}-{self.n}", task_class="MECANICO_TRANSFORM", model=model, oracle_pass=False,
                             failure_trace={"reason": reason, "oracle_tail": ""}), self.tel)

    def register(self, *entries: dict) -> None:
        self.vac.mkdir(parents=True, exist_ok=True)
        (self.vac / "registry.json").write_text(json.dumps(list(entries)), encoding="utf-8")

    # -- section order and provenance

    def test_sections_are_ordered_vaccines_mam_rag_with_provenance(self) -> None:
        self.doc("guide.md", "rename oldName everywhere\n")
        self.register({"id": "vac-p", "task_class": "MECANICO_TRANSFORM", "kind": "prompt", "instruction": "copy SEARCH verbatim"})
        for _ in range(3):
            self.record_failure("m1", "search_matched_0_times:src/example.ts")
        context = self.compose()
        self.assertEqual([s for s in composer.SECTION_ORDER if context.sections[s]], ["vaccines", "mam", "rag"])
        sections = [i.section for i in context.items]
        self.assertEqual(sections, sorted(sections, key=composer.SECTION_ORDER.index))  # never interleaved
        vac, mam_head = context.items[0], context.items[1]
        self.assertEqual((vac.source, vac.id), ("vaccine:vac-p", "vac-p"))
        self.assertTrue(vac.why.startswith("reviewed"))
        self.assertIn("Vaccine vac-p", vac.text)
        self.assertEqual(mam_head.source, "mam:m1")
        rag_items = context.sections["rag"]
        self.assertEqual({i.source for i in rag_items}, {"rag:docs", "rag:contract"})  # both corpus parts retrieved
        guide = next(i for i in rag_items if i.id.startswith("docs/guide.md:"))
        self.assertTrue(guide.why.startswith("BM25 rank"))       # every item says why it is here
        self.assertTrue(rag_items[0].why.startswith("BM25 rank 1"))  # ranks are reported in order
        for item in context.items:
            self.assertGreaterEqual(item.tokens_est, 1)
            self.assertEqual(item.tokens_est, max(1, -(-len(item.text) // 4)))  # chars/4, rounded up

    def test_render_puts_every_item_under_its_section_header(self) -> None:
        self.doc("guide.md", "rename oldName everywhere\n")
        context = self.compose()
        self.assertTrue(context.render.startswith("=== COMPOSED LOCAL CONTEXT"))
        self.assertTrue(context.render.rstrip().endswith("=== END COMPOSED CONTEXT ==="))
        for item in context.items:
            self.assertIn(item.text, context.render)
        self.assertEqual(self.compose(budget=1).render, "")  # nothing fits: nothing rendered, no empty headers

    # -- budget

    def test_budget_is_respected_and_chunks_are_never_cut(self) -> None:
        # 60 short lines -> 3 chunks of ~120 est. tokens each (20 lines per chunk); the budget fits two of them
        self.doc("a.md", "".join("rename oldName here\n" for _ in range(60)))
        context = self.compose(budget=250)
        self.assertEqual(len(context.decisions), 4)  # 3 doc chunks + the contract file: every candidate is logged
        self.assertEqual(len(context.sections["rag"]), 2)
        self.assertLessEqual(context.tokens_est, 250)
        injected = [d for d in context.decisions if d.status == "injected"]
        dropped = [d for d in context.decisions if d.status == "dropped"]
        self.assertTrue(injected and dropped)
        self.assertEqual(sum(d.tokens_est for d in injected), context.tokens_est)
        # every injected item appears whole; nothing after the first drop is pulled forward
        self.assertEqual([d.id for d in injected], [i.id for i in context.items])
        statuses = [d.status for d in context.decisions]
        self.assertNotIn("injected", statuses[statuses.index("dropped"):])
        self.assertEqual(dropped[0].reason, "no_fit")
        self.assertTrue(all(d.reason == "budget_exhausted" for d in dropped[1:]))
        # the chunk text is byte-identical to the indexed chunk, never a prefix
        for item in context.items:
            if item.section == "rag":
                self.assertTrue(item.text.split("\n", 1)[1].rstrip().startswith("rename oldName"))

    def test_priority_fills_vaccines_before_rag_even_when_rag_ranks_high(self) -> None:
        self.doc("a.md", "".join("rename oldName everywhere " * 16 + "\n" for _ in range(60)))
        self.register({"id": "vac-p", "task_class": "MECANICO_TRANSFORM", "kind": "prompt", "instruction": "x" * 400})
        big = self.compose(budget=100000)
        vaccine_cost = big.items[0].tokens_est
        tight = self.compose(budget=vaccine_cost + 5)
        self.assertEqual([i.section for i in tight.items], ["vaccines"])
        self.assertEqual(tight.decisions[-1].status, "dropped")

    def test_zero_or_negative_budget_is_an_error(self) -> None:
        for bad in (0, -5):
            with self.subTest(bad=bad), self.assertRaises(composer.ComposeError):
                self.compose(budget=bad)
        with self.assertRaises(composer.ComposeError):
            composer.compose(self.spec, "  ", 10)

    # -- determinism

    def test_output_is_byte_identical_across_runs(self) -> None:
        self.doc("a.md", "".join("rename oldName everywhere " * 8 + "\n" for _ in range(30)))
        self.doc("b.md", "".join("other content " * 8 + "\n" for _ in range(30)))
        self.register({"id": "vac-p", "task_class": "MECANICO_TRANSFORM", "kind": "prompt", "instruction": "copy SEARCH verbatim"})
        for _ in range(3):
            self.record_failure("m1", "search_matched_0_times:src/example.ts")
        first = self.compose(budget=600)
        second = self.compose(budget=600)
        third = self.compose(budget=600)
        self.assertEqual(first.render.encode(), second.render.encode())
        self.assertEqual(second.render.encode(), third.render.encode())
        self.assertEqual(json.dumps(first.to_dict(), sort_keys=True), json.dumps(second.to_dict(), sort_keys=True))
        self.assertEqual(first.decisions, second.decisions)
        self.assertEqual(first.runner_args, second.runner_args)

    # -- runner args

    def test_adapter_vaccine_becomes_runner_args_only_for_local_models(self) -> None:
        adapter_file = self.tmp / "fix.safetensors"
        adapter_file.write_bytes(b"declared, not trained here")
        self.register({"id": "vac-a", "task_class": "MECANICO_TRANSFORM", "kind": "adapter",
                       "path": str(adapter_file), "runner_flag": "--lora {path}"})
        local = self.compose(model="qwen2.5-coder-7b-local")
        self.assertEqual(local.runner_args, [f"--lora {adapter_file}"])
        self.assertTrue(composer.is_local_model("llama-3-8b-q4"))
        self.assertFalse(composer.is_local_model("remote-model-x"))
        remote = self.compose(model="claude-sonnet-x")
        self.assertEqual(remote.runner_args, [])
        self.assertFalse(any(i.section == "vaccines" for i in local.items))  # adapters are declared, not injected as text
        self.assertFalse(any(i.section == "vaccines" for i in remote.items))

    def test_mam_is_empty_on_cold_start_and_present_after_failures(self) -> None:
        self.doc("guide.md", "rename oldName\n")
        cold = self.compose(model="new-model")
        self.assertFalse(cold.sections["mam"])
        for _ in range(3):
            self.record_failure("m1", "search_matched_0_times:src/example.ts")
        warm = self.compose(model="m1")
        self.assertTrue(warm.sections["mam"])
        self.assertIn("Known pitfalls", warm.sections["mam"][0].text)
        self.assertIn("3 of your last 3", warm.sections["mam"][1].text)
        self.assertFalse(self.compose(model="m2").sections["mam"])  # m2 has no history: nothing invented

    def test_an_invalid_registry_is_a_compose_error_not_a_silent_skip(self) -> None:
        adapter = self.tmp / "gone.bin"
        self.register({"id": "vac-a", "task_class": "MECANICO_TRANSFORM", "kind": "adapter",
                       "path": str(adapter), "runner_flag": "--lora {path}"})
        adapter.write_bytes(b"x")
        self.assertEqual(self.compose(model="llama-x").runner_args, [f"--lora {adapter}"])
        adapter.unlink()
        with self.assertRaisesRegex(composer.ComposeError, "adapter file not found"):
            self.compose(model="llama-x")

    # -- CLI

    def test_compose_cli_prints_context_and_decision_log(self) -> None:
        spec_path = write_spec(self.tmp, "cli", backend_contract={"files": ["src/example.ts"], "interface": "rename oldName"},
                               constraints=["no new dependencies"])
        self.doc("guide.md", "rename oldName\n")
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(rag, "community_entries", return_value=[]), \
             mock.patch.object(rag, "local_entries", return_value=[]):
            rc = composer.main(["--spec", str(spec_path), "--model", "m1", "--budget", "120", "--workdir", str(self.work),
                                "--telemetry-dir", str(self.tel), "--vaccines-dir", str(self.vac),
                                "--library-dir", str(self.lib), "--docs-dir", str(self.docs)])
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["event"], "composed_context")
        self.assertEqual((payload["spec_id"], payload["model"], payload["budget_tokens"]), ("cli", "m1", 120))
        self.assertLessEqual(payload["tokens_est"], 120)
        self.assertTrue(all({"id", "section", "status", "reason", "tokens_est"} <= set(d) for d in payload["decisions"]))
        self.assertTrue(all({"section", "source", "id", "tokens_est", "why", "text"} <= set(i) for i in payload["items"]))

    def test_compose_cli_error_is_json_on_stderr(self) -> None:
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            rc = composer.main(["--spec", str(self.tmp / "missing.json"), "--model", "m1"])
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(err.getvalue())["event"], "compose_error")

    def test_compose_sh_wrapper(self) -> None:
        spec_path = write_spec(self.tmp, "wrapped", backend_contract={"files": ["src/example.ts"], "interface": "rename oldName"})
        self.doc("guide.md", "rename oldName\n")
        empty_lib = self.tmp / "emptylib"
        proc = subprocess.run(["bash", str(ROOT / "bin" / "compose.sh"), "--spec", str(spec_path), "--model", "m1",
                               "--budget", "200", "--workdir", str(self.work), "--telemetry-dir", str(self.tel),
                               "--vaccines-dir", str(self.vac), "--library-dir", str(empty_lib), "--docs-dir", str(self.docs)],
                              capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual((payload["event"], payload["spec_id"]), ("composed_context", "wrapped"))


# ---------------------------------------------------------------- arena integration

class ArenaComposeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = make_tmp(self)
        self.work = self.tmp / "work"
        (self.work / "src").mkdir(parents=True)
        (self.work / "src" / "example.ts").write_text("export const oldName = 1;\n", encoding="utf-8")
        self.docs = self.tmp / "docs"
        self.docs.mkdir()
        self.spec = validate_blueprint({"id": "rename", "task_class": "MECANICO_TRANSFORM",
                                        "backend_contract": {"files": ["src/example.ts"], "interface": "Rename oldName"},
                                        "oracle": {"command": "grep -q newName src/example.ts"}})

    def test_compose_budget_is_off_by_default(self) -> None:
        plain = arena.build_prompt(self.spec, self.work)
        self.assertEqual(plain[0]["content"], "You edit code. Output only edit blocks.")
        self.assertNotIn("COMPOSED", json.dumps(plain))
        parser = arena.build_parser()
        run_defaults = {a.dest: a.default for a in parser._subparsers._group_actions[0].choices["run"]._actions}
        prompt_defaults = {a.dest: a.default for a in parser._subparsers._group_actions[0].choices["prompt"]._actions}
        self.assertEqual((run_defaults["compose_budget"], prompt_defaults["compose_budget"]), (0, 0))
        with mock.patch.object(rag, "DOCS_DIR", self.docs), mock.patch.object(rag, "community_entries", return_value=[]):
            self.assertEqual(arena.prompt_text(self.spec, self.work), arena.prompt_text(self.spec, self.work))
            self.assertNotIn("COMPOSED", arena.prompt_text(self.spec, self.work))

    def test_compose_budget_prepends_context_to_the_system_prompt(self) -> None:
        (self.docs / "guide.md").write_text("Rename oldName safely\n", encoding="utf-8")
        with mock.patch.object(rag, "DOCS_DIR", self.docs), mock.patch.object(rag, "community_entries", return_value=[]):
            composed = arena.compose_for(self.spec, "m1", 300, self.work, str(self.tmp / "tel"))
            messages = arena.build_prompt(self.spec, self.work, composed)
        self.assertTrue(messages[0]["content"].startswith("=== COMPOSED LOCAL CONTEXT"))
        self.assertTrue(messages[0]["content"].endswith("You edit code. Output only edit blocks."))
        self.assertIn("Rename oldName", messages[1]["content"])  # the task itself is untouched
        self.assertIn("Allowed paths: src/example.ts", messages[1]["content"])
        self.assertNotIn("COMPOSED", messages[1]["content"])

    def test_run_battle_gives_each_model_its_own_prompt_when_composing(self) -> None:
        tel = self.tmp / "tel"
        for i in range(3):
            record_run(RunRecord(run_id=f"fuzzy-{i}", task_class="MECANICO_TRANSFORM", model="fuzzy",
                                 oracle_pass=False, failure_trace={"reason": "search_matched_0_times:src/example.ts", "oracle_tail": ""}), tel)
        seen: dict[str, list[dict[str, str]]] = {}

        class FakeGateway:
            def catalog_entries(self) -> dict:
                return {m: {"id": m, "execution_status": "ready"} for m in ("fuzzy", "other")}

            def chat(self, model: str, messages: list[dict[str, str]]) -> object:
                seen[model] = messages
                from lib_freellmapi import ChatResult
                text = "=== FILE: src/example.ts ===\nexport const newName = 1;\n=== END ==="
                return ChatResult(model=model, text=text, routed_via=model, latency_ms=1, rerouted=False)

        with mock.patch.object(rag, "DOCS_DIR", self.docs), mock.patch.object(rag, "community_entries", return_value=[]):
            battle = arena.run_battle(self.spec, self.work, ["fuzzy", "other"], FakeGateway(), "c1",
                                      self.tmp / "arena", str(tel), 10, compose_budget=500)
        self.assertEqual(battle.status, "needs_pick")
        self.assertIn("COMPOSED", seen["fuzzy"][0]["content"])
        self.assertIn("Known pitfalls", seen["fuzzy"][0]["content"])   # memory is per model
        self.assertNotIn("Known pitfalls", seen["other"][0]["content"])  # the other model has no history

    # -- privacy / no network

    def test_sources_never_read_the_environment_or_the_network(self) -> None:
        for module in (rag, mam, vaccines, composer):
            tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
            names = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
            names |= {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
            self.assertFalse(names & {"environ", "getenv", "urlopen", "socket"}, f"{module.__name__} touches env or network")
            imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
            imported |= {(node.module or "").split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
            self.assertFalse(imported & {"socket", "urllib", "http", "requests", "ssl"}, f"{module.__name__} imports network code")
        text = Path(vaccines.__file__).read_text(encoding="utf-8")
        self.assertIn("Nothing in this module trains", text)  # the no-training claim is stated where the code lives


if __name__ == "__main__":
    unittest.main(verbosity=1)
