#!/usr/bin/env python3
"""Deterministic unit tests for Milestone 2: spec libraries, encrypted relay, review gate.

Run: python3 tests/test_spec_library.py   (or bash tests/test-spec-library.sh)

No network: the relay is local openssl; the oracle check runs bin/check-oracle.py
on a temporary workdir. Every test uses a temporary library root, so the real
.dispatch/library of this checkout is never touched.
"""
from __future__ import annotations

import ast
import hashlib
import io
import json
import os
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

import classify_auto  # noqa: E402
import lib_spec_library as lib  # noqa: E402
import lib_spec_relay as relay  # noqa: E402
from lib_spec_schema import SpecError  # noqa: E402

PASSPHRASE = "correct horse battery staple"
ITERATIONS = relay.MIN_ITERATIONS  # the floor: the fastest bundle the relay agrees to open
REGISTRY = {"models": [{"id": "free-small", "tier": "free", "accuracy": 0.6},
                       {"id": "local-coder-30b", "tier": "local", "accuracy": 0.7}]}
SPEC_ORACLE = 'command: "grep -q \'newName\' src/example.ts"'
SPEC = f"""id: relay-rename
task_class: COPY
library_source: relay
oracle:
  {SPEC_ORACLE}
"""
COMMUNITY_RENAME = "rename-exported-symbol"


def make_tmp(testcase: unittest.TestCase) -> Path:
    """A resolved temporary directory, removed when the test ends."""
    directory = Path(tempfile.mkdtemp()).resolve()
    testcase.addCleanup(shutil.rmtree, directory, ignore_errors=True)
    return directory


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = make_tmp(self)
        self.lib = self.tmp / "library"
        self.work = self.tmp / "work"
        (self.work / "src").mkdir(parents=True)
        (self.work / "src" / "example.ts").write_text("export const oldName = 1;\n")

    def seal(self, text: str, name: str = "spec.yaml", **kwargs: object) -> bytes:
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return relay.seal(path, PASSPHRASE, iterations=ITERATIONS, **kwargs)  # type: ignore[arg-type]

    def receive(self, text: str, **kwargs: object) -> lib.LibraryEntry:
        entry, _ = lib.receive(self.seal(text, **kwargs), PASSPHRASE, self.lib)
        return entry

    def classify(self, spec_path: Path) -> tuple[int, dict]:
        registry = self.tmp / "registry.json"
        registry.write_text(json.dumps(REGISTRY), encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = classify_auto.main(["--spec", str(spec_path), "--library-dir", str(self.lib),
                                     "--registry", str(registry), "--telemetry-dir", str(self.tmp / "telemetry")])
        return rc, json.loads(buf.getvalue())

    def cli(self, *args: str) -> tuple[int, dict, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = lib.main([*args, "--library-dir", str(self.lib)])
        return rc, json.loads(out.getvalue() or "null"), err.getvalue()


# ---------------------------------------------------------------- relay format

class RelayFormatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp()).resolve()
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.spec = cls.tmp / "spec.yaml"
        cls.spec.write_text(SPEC, encoding="utf-8")
        cls.bundle = relay.seal(cls.spec, PASSPHRASE, sender="alice", iterations=ITERATIONS)

    def test_roundtrip_and_header(self) -> None:
        text, header = relay.unpack(self.bundle, PASSPHRASE)
        self.assertEqual(text, SPEC)
        self.assertEqual(header.version, 1)
        self.assertGreaterEqual(header.iterations, 200_000)
        self.assertEqual((len(header.salt), len(header.iv)), (16, 16))
        self.assertEqual((header.sender, header.spec_name), ("alice", "spec.yaml"))
        self.assertEqual(header.spec_sha256, hashlib.sha256(SPEC.encode()).hexdigest())
        lines = self.bundle.split(b"\n")
        self.assertEqual(lines[0], b"llms-spec-relay-v1")
        self.assertEqual([len(l) for l in lines], [18, len(lines[1]), len(lines[2]), 44, 0])  # 4 lines + final LF
        self.assertEqual(relay.open_bundle(self.bundle, PASSPHRASE), SPEC)

    def test_default_iterations_are_above_the_floor(self) -> None:
        self.assertGreaterEqual(relay.DEFAULT_ITERATIONS, 200_000)

    def test_salt_and_iv_are_random_per_bundle(self) -> None:
        second = relay.seal(self.spec, PASSPHRASE, iterations=ITERATIONS)
        first_lines, second_lines = self.bundle.splitlines(), second.splitlines()
        self.assertNotEqual(first_lines[1], second_lines[1])  # header: salt + iv
        self.assertNotEqual(first_lines[2], second_lines[2])  # ciphertext
        self.assertEqual(relay.open_bundle(second, PASSPHRASE), SPEC)

    def test_wrong_passphrase_fails_typed(self) -> None:
        with self.assertRaises(relay.RelayAuthError):
            relay.open_bundle(self.bundle, "wrong passphrase")

    def test_tampered_byte_fails_typed(self) -> None:
        lines = self.bundle.split(b"\n")
        header = json.loads(lines[1])
        header["sender"] = "mallory"  # still valid JSON: only the tag can catch it
        other = lambda raw: (b"A" if raw[:1] != b"A" else b"B") + raw[1:]  # stays valid base64
        cases = {
            "header": json.dumps(header, sort_keys=True, separators=(",", ":")).encode(),
            "ciphertext": other(lines[2]),
            "tag": other(lines[3]),
        }
        for name, replacement in cases.items():
            with self.subTest(part=name):
                tampered = list(lines)
                tampered[{"header": 1, "ciphertext": 2, "tag": 3}[name]] = replacement
                with self.assertRaises(relay.RelayAuthError):
                    relay.open_bundle(b"\n".join(tampered), PASSPHRASE)
        with self.assertRaises(relay.RelayError):
            relay.open_bundle(self.bundle[: len(self.bundle) // 2], PASSPHRASE)  # truncation

    def test_wrong_version_fails_typed(self) -> None:
        lines = self.bundle.split(b"\n")
        with self.assertRaises(relay.UnsupportedVersionError):
            relay.open_bundle(b"\n".join([b"llms-spec-relay-v2", *lines[1:]]), PASSPHRASE)
        header = json.loads(lines[1])
        header["version"] = 2
        with self.assertRaises(relay.UnsupportedVersionError):
            relay.open_bundle(b"\n".join([lines[0], json.dumps(header).encode(), *lines[2:]]), PASSPHRASE)

    def test_kdf_floor_is_enforced_on_both_sides(self) -> None:
        with self.assertRaises(relay.WeakKdfError):
            relay.seal(self.spec, PASSPHRASE, iterations=1000)
        lines = self.bundle.split(b"\n")
        header = json.loads(lines[1])
        header["kdf"]["iterations"] = 1000
        downgraded = b"\n".join([lines[0], json.dumps(header, sort_keys=True, separators=(",", ":")).encode(), *lines[2:]])
        with self.assertRaises(relay.WeakKdfError):
            relay.open_bundle(downgraded, PASSPHRASE)

    def test_kdf_ceiling_refuses_a_cpu_pinning_header(self) -> None:
        lines = self.bundle.split(b"\n")
        header = json.loads(lines[1])
        header["kdf"]["iterations"] = 10**12
        hostile = b"\n".join([lines[0], json.dumps(header, sort_keys=True, separators=(",", ":")).encode(), *lines[2:]])
        with self.assertRaises(relay.WeakKdfError):
            relay.open_bundle(hostile, PASSPHRASE)

    def test_garbage_is_a_typed_format_error(self) -> None:
        good_header = self.bundle.split(b"\n")[1]
        for garbage in (b"", b"hello\n", b"not-a-bundle\n{}\nAAAA\nAAAA\n", self.bundle + b"trailing\n",
                        b"llms-spec-relay-v1\n{not json}\nAAAA\nAAAA\n",
                        b"llms-spec-relay-v1\n" + good_header + b"\n!!!!\nAAAA\n"):
            with self.subTest(bundle=garbage[:30]), self.assertRaises(relay.BundleFormatError):
                relay.open_bundle(garbage, PASSPHRASE)
        with self.assertRaises(relay.UnsupportedVersionError):  # a header without a version is no version we know
            relay.open_bundle(b"llms-spec-relay-v1\n{}\nAAAA\nAAAA\n", PASSPHRASE)

    def test_crlf_transport_is_tolerated(self) -> None:
        self.assertEqual(relay.open_bundle(self.bundle.replace(b"\n", b"\r\n"), PASSPHRASE), SPEC)


# ---------------------------------------------------------------- secrets

class RelaySecretTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = make_tmp(self)
        self.spec = self.tmp / "spec.yaml"
        self.spec.write_text(SPEC, encoding="utf-8")

    def test_passphrase_never_reaches_openssl_argv(self) -> None:
        seen: list[list[str]] = []
        real_run = relay.subprocess.run

        def spy(command, **kwargs):
            seen.append(command)
            return real_run(command, **kwargs)

        with mock.patch.object(relay.subprocess, "run", side_effect=spy):
            bundle = relay.seal(self.spec, PASSPHRASE, iterations=ITERATIONS)
            relay.open_bundle(bundle, PASSPHRASE)
        self.assertEqual(len(seen), 2)  # seal encrypts once; open decrypts once after the tag verifies
        for command in seen:
            joined = " ".join(command)
            self.assertNotIn(PASSPHRASE, joined)
            self.assertNotIn(PASSPHRASE.split()[0], joined)
            self.assertEqual(command[:3], ["openssl", "enc", "-aes-256-ctr"])
            key, iv = command[command.index("-K") + 1], command[command.index("-iv") + 1]
            self.assertEqual((len(bytearray.fromhex(key)), len(bytearray.fromhex(iv))), (32, 16))

    def test_passphrase_file_strips_only_the_trailing_newline(self) -> None:
        path = self.tmp / "pass"
        path.write_text("  spaced secret \n", encoding="utf-8")
        self.assertEqual(relay.read_passphrase(path), "  spaced secret ")
        path.write_text("\n", encoding="utf-8")
        with self.assertRaises(relay.RelayError):
            relay.read_passphrase(path)
        with self.assertRaises(relay.RelayError):
            relay.read_passphrase(self.tmp / "missing")

    def test_prompt_is_refused_without_a_terminal(self) -> None:
        with mock.patch.object(sys, "stdin", io.StringIO()):
            with self.assertRaises(relay.RelayError):
                relay.read_passphrase(None)

    def test_prompt_confirms_on_seal(self) -> None:
        fake_tty = mock.Mock()
        fake_tty.isatty.return_value = True
        with mock.patch.object(sys, "stdin", fake_tty), \
             mock.patch.object(relay, "PROMPT", side_effect=["one", "two"]) as prompt:
            with self.assertRaises(relay.RelayError):
                relay.read_passphrase(None, confirm=True)
        self.assertEqual(prompt.call_count, 2)

    def test_sources_never_read_the_environment(self) -> None:
        for module in (relay, lib):
            tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
            names = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
            names |= {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
            names |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for alias in node.names}
            self.assertFalse(names & {"environ", "getenv"}, f"{module.__name__} reads the environment")

    def test_cli_seal_ignores_an_env_passphrase_and_writes_nothing(self) -> None:
        out = self.tmp / "bundle.b"
        env = {**os.environ, "LLMS_RELAY_PASSPHRASE": PASSPHRASE, "SPEC_RELAY_PASSPHRASE": PASSPHRASE}
        proc = subprocess.run(["bash", str(ROOT / "bin" / "spec-library.sh"), "seal", str(self.spec), "--out", str(out)],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False, env=env)
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(out.exists())
        error = json.loads(proc.stderr)
        self.assertEqual(error["event"], "spec_library_error")
        self.assertNotIn(PASSPHRASE, proc.stderr + proc.stdout)

    def test_relay_needs_no_network(self) -> None:
        def refuse(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("relay attempted a network call")
        with mock.patch("socket.socket", side_effect=refuse):
            bundle = relay.seal(self.spec, PASSPHRASE, iterations=ITERATIONS)
            self.assertEqual(relay.open_bundle(bundle, PASSPHRASE), SPEC)
        tree = ast.parse(Path(relay.__file__).read_text(encoding="utf-8"))
        imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {(node.module or "").split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertFalse(imported & {"socket", "urllib", "http", "requests", "ssl"})


# ---------------------------------------------------------------- library

class LibraryTests(Base):
    def test_community_specs_are_valid_and_read_only(self) -> None:
        entries = lib.list_specs("community")
        self.assertEqual(sorted(e.id for e in entries), [COMMUNITY_RENAME, "replace-console-log-with-logger"])
        for entry in entries:
            self.assertEqual(entry.spec.library_source, "community")
            self.assertEqual(entry.path.parent, lib.COMMUNITY_DIR)
            self.assertEqual(entry.path.stem, entry.id)
            self.assertEqual(entry.spec.task_class, "MECANICO_TRANSFORM")
        self.assertTrue(all(e.source == "community" for e in lib.list_specs("community")))

    def test_every_loaded_spec_is_validated(self) -> None:
        (self.lib / "local").mkdir(parents=True)
        (self.lib / "local" / "broken.yaml").write_text("task_class: COPY\n", encoding="utf-8")  # no id
        with self.assertRaisesRegex(lib.LibraryError, "invalid spec"):
            lib.list_specs(None, self.lib)

    def test_precedence_local_over_community(self) -> None:
        self.assertEqual(lib.resolve(COMMUNITY_RENAME, self.lib).source, "community")
        mine = self.tmp / "mine.yaml"
        mine.write_text(f"id: {COMMUNITY_RENAME}\ntask_class: COPY\nconstraints: [\"mine\"]\n", encoding="utf-8")
        added = lib.add_local(mine, self.lib)
        self.assertEqual((added.source, added.path.name), ("local", f"{COMMUNITY_RENAME}.yaml"))
        self.assertEqual(added.path.read_bytes(), mine.read_bytes())
        resolved = lib.resolve(COMMUNITY_RENAME, self.lib)
        self.assertEqual((resolved.source, resolved.spec.task_class, resolved.spec.constraints), ("local", "COPY", ("mine",)))
        listed = [e.source for e in lib.list_specs(None, self.lib) if e.id == COMMUNITY_RENAME]
        self.assertEqual(listed, ["community", "local"])  # both stay visible

    def test_get_spec_falls_back_to_quarantine_but_resolve_does_not(self) -> None:
        entry = self.receive(SPEC)
        self.assertEqual(lib.get_spec(entry.id, self.lib).source, "quarantine")
        with self.assertRaises(lib.LibraryError):
            lib.resolve(entry.id, self.lib)
        with self.assertRaises(lib.LibraryError):
            lib.get_spec("no-such-spec", self.lib)
        with self.assertRaises(lib.LibraryError):
            lib.list_specs("github", self.lib)

    def test_add_local_validates_and_refuses_quarantine(self) -> None:
        bad = self.tmp / "bad.yaml"
        bad.write_text("id: ok\ntask_class: NOPE\n", encoding="utf-8")
        with self.assertRaises(lib.LibraryError) as caught:
            lib.add_local(bad, self.lib)
        self.assertIsInstance(caught.exception.__cause__, SpecError)  # the schema error is chained, not hidden
        self.assertFalse((self.lib / "local").exists())
        entry = self.receive(SPEC)
        with self.assertRaises(lib.ReviewRefused):
            lib.add_local(entry.path, self.lib)
        self.assertFalse((self.lib / "local").exists())
        with self.assertRaises(lib.LibraryError):
            lib.add_local(self.tmp / "missing.yaml", self.lib)

    def test_add_local_keeps_legacy_markdown(self) -> None:
        legacy = self.tmp / "Legacy Spec.md"
        legacy.write_text("# Legacy\n\n## Oracle\n\n```bash\ngrep -q done out.txt\n```\n", encoding="utf-8")
        entry = lib.add_local(legacy, self.lib)
        self.assertEqual((entry.id, entry.path.name, entry.spec.legacy_markdown), ("legacy-spec", "legacy-spec.md", True))


# ---------------------------------------------------------------- quarantine and dispatch gate

class QuarantineTests(Base):
    def test_receive_writes_only_quarantine_with_required_metadata(self) -> None:
        entry = self.receive(SPEC, sender="alice")
        directory = self.lib / "quarantine" / "relay-rename"
        self.assertEqual(entry.path, directory / "spec.yaml")
        self.assertEqual(entry.path.read_text(encoding="utf-8"), SPEC)
        self.assertEqual(sorted(p.name for p in directory.iterdir()), ["metadata.json", "spec.yaml"])
        metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["status"], "quarantined")
        self.assertEqual(metadata["sender"], "alice")
        self.assertEqual(metadata["sha256"], hashlib.sha256(SPEC.encode()).hexdigest())
        self.assertEqual(metadata["received_at"][:2], "20")
        self.assertEqual(metadata["source"], "relay")
        self.assertEqual(sorted(p.name for p in self.lib.iterdir()), ["quarantine"])  # nothing in local or approvals

    def test_receive_failure_writes_nothing(self) -> None:
        bundle = self.seal("this is not a spec\n")
        with self.assertRaises(lib.LibraryError):
            lib.receive(bundle, PASSPHRASE, self.lib)
        with self.assertRaises(relay.RelayAuthError):
            lib.receive(self.seal(SPEC), "wrong", self.lib)
        self.assertFalse(self.lib.exists())

    def test_receive_twice_is_refused(self) -> None:
        self.receive(SPEC)
        with self.assertRaisesRegex(lib.LibraryError, "already in quarantine"):
            self.receive(SPEC)

    def test_quarantine_is_never_dispatchable_via_classify_auto(self) -> None:
        entry = self.receive(SPEC)
        rc, payload = self.classify(entry.path)
        self.assertEqual((rc, payload["event"], payload["reason"]), (3, "classify_auto_refused", "quarantined_spec"))
        self.assertEqual(payload["spec_id"], entry.id)
        self.assertFalse((self.lib / "local").exists())

    def test_quarantine_is_never_dispatchable_via_the_shell_entry_point(self) -> None:
        entry = self.receive(SPEC)
        registry = self.tmp / "registry.json"
        registry.write_text(json.dumps(REGISTRY), encoding="utf-8")
        proc = subprocess.run(["bash", str(ROOT / "bin" / "classify-dispatch.sh"), "--auto", "--spec", str(entry.path),
                               "--library-dir", str(self.lib), "--registry", str(registry)],
                              capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 3)
        payload = json.loads(proc.stdout)
        self.assertEqual((payload["event"], payload["reason"]), ("classify_dispatch_refused", "quarantined_spec"))

    def test_shell_guard_covers_the_default_library_location(self) -> None:
        repo = self.tmp / "repo"  # a relocated copy of the entry point: the real .dispatch/ is never touched
        (repo / "bin").mkdir(parents=True)
        (repo / "bin" / "classify-dispatch.sh").write_bytes((ROOT / "bin" / "classify-dispatch.sh").read_bytes())
        spec = repo / ".dispatch" / "library" / "quarantine" / "x" / "spec.yaml"
        spec.parent.mkdir(parents=True)
        spec.write_text("id: x\ntask_class: COPY\n", encoding="utf-8")
        proc = subprocess.run(["bash", str(repo / "bin" / "classify-dispatch.sh"), "--auto", "--spec", str(spec)],
                              capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(json.loads(proc.stdout)["event"], "classify_dispatch_refused")

    def test_relay_source_without_approval_is_refused(self) -> None:
        plain = self.tmp / "plain.yaml"
        plain.write_text(SPEC, encoding="utf-8")
        rc, payload = self.classify(plain)
        self.assertEqual((rc, payload["reason"]), (3, "unapproved_relay_spec"))
        plain.write_text(SPEC.replace("library_source: relay", "library_source: local"), encoding="utf-8")
        rc, payload = self.classify(plain)
        self.assertEqual((rc, payload["event"]), (0, "classify_auto_decision"))
        self.assertEqual(lib.read_approval("relay-rename", self.lib), None)

    def test_unreadable_approval_record_fails_closed(self) -> None:
        lib.approvals_dir(self.lib).mkdir(parents=True)
        (lib.approvals_dir(self.lib) / "relay-rename.json").write_text("{not json", encoding="utf-8")
        self.assertIsNone(lib.read_approval("relay-rename", self.lib))
        plain = self.tmp / "plain.yaml"
        plain.write_text(SPEC, encoding="utf-8")
        rc, _ = self.classify(plain)
        self.assertEqual(rc, 3)

    def test_is_quarantine_path_resolves_symlinks(self) -> None:
        entry = self.receive(SPEC)
        link = self.tmp / "link.yaml"
        link.symlink_to(entry.path)
        self.assertTrue(lib.is_quarantine_path(link, self.lib))
        self.assertTrue(lib.is_quarantine_path(entry.path, self.lib))
        self.assertFalse(lib.is_quarantine_path(self.tmp / "plain.yaml", self.lib))


# ---------------------------------------------------------------- review gate

class ReviewGateTests(Base):
    def test_approve_before_review_is_refused(self) -> None:
        entry = self.receive(SPEC)
        with self.assertRaises(lib.ReviewRefused):
            lib.approve(entry.id, self.lib)
        rc, payload, err = self.cli("approve", entry.id)
        self.assertEqual(rc, 3)
        self.assertEqual(json.loads(err)["error_type"], "ReviewRefused")
        self.assertTrue(entry.path.parent.is_dir())
        self.assertFalse((self.lib / "local").exists())

    def test_review_shows_new_spec_diff_and_runs_the_oracle(self) -> None:
        entry = self.receive(SPEC, sender="alice")
        rc, payload, err = self.cli("review", entry.id, "--workdir", str(self.work))
        self.assertEqual(rc, 0)
        self.assertEqual((payload["event"], payload["oracle_ok"], payload["oracle_exit"]), ("spec_review", True, 0))
        self.assertEqual((payload["baseline"], payload["sha256"]), ("new", hashlib.sha256(SPEC.encode()).hexdigest()))
        self.assertEqual(payload["next"], "approve relay-rename")
        self.assertIn("+id: relay-rename", err)  # the diff goes to stderr for a human to read
        metadata = json.loads((entry.path.parent / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["review"]["sha256"], payload["sha256"])
        self.assertEqual(metadata["review"]["oracle_ok"], True)
        self.assertTrue(metadata["review"]["reviewed_at"])

    def test_review_diffs_against_the_community_spec(self) -> None:
        community = (lib.COMMUNITY_DIR / f"{COMMUNITY_RENAME}.yaml").read_text(encoding="utf-8")
        changed = community.replace("  - no new dependencies", "  - no new runtime dependencies")
        entry = self.receive(changed)
        result = lib.review(entry.id, self.lib, self.work)
        self.assertEqual((result.baseline, result.oracle_ok), ("community", True))
        self.assertIn("-  - no new dependencies\n", result.diff)
        self.assertIn("+  - no new runtime dependencies\n", result.diff)
        self.assertIn(f"library/community/{COMMUNITY_RENAME}.yaml", result.diff)

    def test_review_rejects_an_oracle_that_already_passes(self) -> None:
        entry = self.receive(SPEC.replace("grep -q 'newName'", "grep -q 'oldName'"))
        result = lib.review(entry.id, self.lib, self.work)
        self.assertEqual((result.oracle_ok, result.oracle_exit), (False, 1))
        with self.assertRaisesRegex(lib.ReviewRefused, "did not pass the oracle check"):
            lib.approve(entry.id, self.lib)

    def test_review_rejects_a_broken_oracle(self) -> None:
        broken = SPEC.replace(SPEC_ORACLE, 'command: \'grep -qE "(const\\|let) x" src/example.ts\'')
        self.assertNotEqual(broken, SPEC)
        entry = self.receive(broken)
        result = lib.review(entry.id, self.lib, self.work)
        self.assertEqual((result.oracle_ok, result.oracle_exit), (False, 2))

    def test_review_rejects_a_spec_without_an_oracle(self) -> None:
        entry = self.receive("id: relay-no-oracle\ntask_class: COPY\n")
        result = lib.review(entry.id, self.lib, self.work)
        self.assertFalse(result.oracle_ok)
        self.assertIn("no oracle command", result.oracle_output)
        with self.assertRaises(lib.ReviewRefused):
            lib.approve(entry.id, self.lib)

    def test_approve_after_review_moves_the_spec_to_local_and_unblocks_dispatch(self) -> None:
        entry = self.receive(SPEC, sender="alice")
        rc, _ = self.classify(entry.path)
        self.assertEqual(rc, 3)
        lib.review(entry.id, self.lib, self.work)
        approved = lib.approve(entry.id, self.lib)
        self.assertEqual((approved.source, approved.path), ("local", self.lib / "local" / "relay-rename.yaml"))
        self.assertEqual(approved.path.read_text(encoding="utf-8"), SPEC)  # byte for byte as reviewed
        self.assertFalse(entry.path.parent.exists())  # gone from quarantine
        record = json.loads((self.lib / "approvals" / "relay-rename.json").read_text(encoding="utf-8"))
        self.assertEqual((record["sha256"], record["sender"], record["review"]["oracle_ok"]),
                         (hashlib.sha256(SPEC.encode()).hexdigest(), "alice", True))
        self.assertEqual(lib.resolve(entry.id, self.lib).source, "local")
        self.assertEqual(lib.list_specs("quarantine", self.lib), [])
        rc, payload = self.classify(approved.path)
        self.assertEqual((rc, payload["event"]), (0, "classify_auto_decision"))

    def test_approve_is_refused_when_the_quarantined_bytes_changed_after_review(self) -> None:
        entry = self.receive(SPEC)
        lib.review(entry.id, self.lib, self.work)
        entry.path.write_text(SPEC + "# edited after review\n", encoding="utf-8")
        with self.assertRaisesRegex(lib.LibraryError, "changed since it was received"):
            lib.approve(entry.id, self.lib)
        self.assertFalse((self.lib / "local").exists())

    def test_hand_edit_after_approval_is_refused_by_the_gate(self) -> None:
        entry = self.receive(SPEC)
        lib.review(entry.id, self.lib, self.work)
        approved = lib.approve(entry.id, self.lib)
        approved.path.write_text(SPEC + "# edited after approval\n", encoding="utf-8")
        rc, payload = self.classify(approved.path)
        self.assertEqual((rc, payload["reason"]), (3, "approved_spec_changed"))

    def test_reject_deletes_the_quarantine_entry(self) -> None:
        entry = self.receive(SPEC)
        metadata = lib.reject(entry.id, self.lib)
        self.assertEqual((metadata["id"], metadata["status"]), ("relay-rename", "quarantined"))
        self.assertFalse(entry.path.parent.exists())
        with self.assertRaises(lib.LibraryError):
            lib.reject(entry.id, self.lib)
        rc, payload, _ = self.cli("reject", "nope")
        self.assertEqual(rc, 1)

    def test_reject_works_when_the_bytes_no_longer_match(self) -> None:
        entry = self.receive(SPEC)
        entry.path.write_text("tampered\n", encoding="utf-8")
        with self.assertRaisesRegex(lib.LibraryError, "changed since it was received"):
            lib.review(entry.id, self.lib, self.work)
        lib.reject(entry.id, self.lib)
        self.assertFalse(entry.path.parent.exists())

    def test_ids_are_validated_before_use_as_paths(self) -> None:
        for bad in ("../../etc", "Bad Id", ""):
            with self.subTest(spec_id=bad), self.assertRaises(lib.LibraryError):
                lib.review(bad, self.lib, self.work)


# ---------------------------------------------------------------- CLI surface

class CliTests(Base):
    def test_list_and_show_emit_json(self) -> None:
        rc, payload, _ = self.cli("list")
        self.assertEqual((rc, payload["event"], payload["count"]), (0, "spec_library_list", 2))
        self.assertEqual({s["source"] for s in payload["specs"]}, {"community"})
        self.assertTrue(all({"id", "source", "path", "task_class"} <= set(s) for s in payload["specs"]))
        rc, payload, _ = self.cli("list", "--source", "quarantine")
        self.assertEqual((rc, payload["count"]), (0, 0))
        rc, payload, _ = self.cli("show", COMMUNITY_RENAME)
        self.assertEqual((rc, payload["event"], payload["spec"]["id"]), (0, "spec_library_show", COMMUNITY_RENAME))

    def test_show_marks_a_quarantined_spec_as_not_dispatchable(self) -> None:
        entry = self.receive(SPEC)
        rc, payload, _ = self.cli("show", entry.id)
        self.assertEqual((rc, payload["status"], payload["dispatchable"]), (0, "quarantined", False))

    def test_seal_and_receive_through_the_cli(self) -> None:
        spec, bundle, passphrase = self.tmp / "s.yaml", self.tmp / "s.bundle", self.tmp / "pass"
        spec.write_text(SPEC, encoding="utf-8")
        passphrase.write_text(PASSPHRASE + "\n", encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            rc = lib.main(["seal", str(spec), "--out", str(bundle), "--passphrase-file", str(passphrase), "--sender", "bob",
                           "--iterations", str(ITERATIONS)])
        self.assertEqual((rc, json.loads(out.getvalue())["event"]), (0, "spec_sealed"))
        self.assertTrue(bundle.is_file())
        rc, payload, _ = self.cli("receive", str(bundle), "--passphrase-file", str(passphrase))
        self.assertEqual((rc, payload["event"], payload["status"], payload["sender"], payload["next"]),
                         (0, "spec_received", "quarantined", "bob", "review relay-rename"))
        self.assertEqual(payload["sha256"], hashlib.sha256(SPEC.encode()).hexdigest())

    def test_seal_refuses_an_invalid_spec_and_writes_no_bundle(self) -> None:
        spec, bundle, passphrase = self.tmp / "bad.yaml", self.tmp / "bad.bundle", self.tmp / "pass"
        spec.write_text("task_class: NOPE\n", encoding="utf-8")
        passphrase.write_text(PASSPHRASE, encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = lib.main(["seal", str(spec), "--out", str(bundle), "--passphrase-file", str(passphrase)])
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(err.getvalue())["event"], "spec_library_error")
        self.assertFalse(bundle.exists())
        self.assertEqual(out.getvalue(), "")

    def test_errors_are_json_on_stderr_with_an_empty_stdout(self) -> None:
        rc, payload, err = self.cli("approve", "nope")
        self.assertEqual(rc, 1)
        self.assertIsNone(payload)
        error = json.loads(err)
        self.assertEqual((error["event"], error["command"], error["error_type"]), ("spec_library_error", "approve", "LibraryError"))

    def test_add_through_the_cli(self) -> None:
        spec = self.tmp / "mine.yaml"
        spec.write_text("id: mine\ntask_class: COPY\n", encoding="utf-8")
        rc, payload, _ = self.cli("add", str(spec))
        self.assertEqual((rc, payload["event"], payload["source"]), (0, "spec_local_added", "local"))
        self.assertEqual(lib.resolve("mine", self.lib).path.name, "mine.yaml")


if __name__ == "__main__":
    unittest.main(verbosity=1)
