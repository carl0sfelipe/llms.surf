#!/usr/bin/env python3
"""Votes ("Votar"): the library rules and the HTTP surface behind them.

Library tests run against a throwaway ORACFIT_VOTES_DIR; the HTTP tests start the real
panel server on 127.0.0.1 (no model, no network, style of tests/test-media.sh) and walk
the routes: 401 without the token, 403 without CSRF, the origin hidden before the vote
and visible after, Range 206, and the refusals (traversal, a symlink that leaves the
folder, an unknown option). Votes are append-only: concurrent writers must land as
whole lines, never half a line.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

import lib_media  # noqa: E402
import lib_votes  # noqa: E402


def make_media(path: Path, size: int = 4096) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00 Deck the halls \xff" * (size // 16))
    return path


def sample_rounds(media: Path) -> list[dict]:
    """One audio round and one video round, the shape the quiz.christmas site writes."""
    # english-ok-begin: the fixtures reproduce the data file's Portuguese keys and values on purpose
    return [
        {"id": "audio-1", "pergunta": "Qual voz soa melhor?", "opcoes": [
            {"id": "A", "label": "Opção 1", "arquivo": str(media / "a1.mp3"),
             "origem": {"modelo": "demo", "executor": "glm", "tarefa": 1}},
            {"id": "B", "label": "Opção 2", "arquivo": str(media / "a2.mp3"), "origem": {}},
        ]},
        {"id": "video-1", "pergunta": "Qual vídeo convence mais?", "opcoes": [
            {"id": "A", "label": "Opção 1", "arquivo": str(media / "v1.mp4"),
             "origem": {"modelo": "demo"}},
            {"id": "B", "label": "Opção 2", "arquivo": str(media / "v2.mp4")},
        ]},
    ]
    # english-ok-end


class VotesLibrary(unittest.TestCase):
    """lib_votes against a temp folder: acceptance, blindness, append-only writes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name) / "votes"
        self.media = self.base / "media"
        self.env = mock.patch.dict(os.environ, {
            "ORACFIT_VOTES_DIR": str(self.base),
            "ORACFIT_MEDIA_DIRS": "",
        })
        self.env.start()
        for name in ("a1.mp3", "a2.mp3", "v1.mp4", "v2.mp4"):
            make_media(self.media / name)
        self.write_rounds(sample_rounds(self.media))

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def write_rounds(self, rounds) -> None:
        (self.base / "rodadas.json").write_text(
            json.dumps(rounds, ensure_ascii=False, indent=1), encoding="utf-8")

    def vote_audio(self, **kw) -> dict:
        return lib_votes.record_vote(None, kw.pop("round", "audio-1"),
                                     kw.pop("choice", "A"),
                                     kw.pop("scores", {"A": 9, "B": 4}),
                                     kw.pop("comment", "primeira impressed"),
                                     **kw)

    # ── configuration ────────────────────────────────────────────────────
    def test_not_configured(self):
        with mock.patch.dict(os.environ, {"ORACFIT_VOTES_DIR": ""}):
            payload = lib_votes.payload(None)
            self.assertTrue(payload["ok"])
            self.assertFalse(payload["configured"])
            self.assertEqual(payload["rounds"], [])
            self.assertEqual(payload["pending"], 0)
            self.assertEqual(lib_votes.waiting_count(), 0)
            with self.assertRaises(lib_votes.VoteError):
                lib_votes.record_vote(None, "audio-1", "A", {"A": 5}, "")

    def test_rounds_without_folder(self):
        (self.base / "rodadas.json").unlink()
        rounds, skipped = lib_votes.load_rounds(None)
        self.assertEqual((rounds, skipped), ([], 0))

    # ── round acceptance ─────────────────────────────────────────────────
    def test_invalid_rounds_are_skipped(self):
        outside = make_media(Path(self.tmp.name + "-outside") / "x.mp4")
        # english-ok-begin: the fixtures reproduce the data file's Portuguese keys on purpose
        self.write_rounds(sample_rounds(self.media) + [
            {"id": "bad id!", "pergunta": "x", "opcoes": [  # id breaks the charset
                {"id": "A", "label": "a", "arquivo": str(self.media / "a1.mp3")},
                {"id": "B", "label": "b", "arquivo": str(self.media / "a2.mp3")}]},
            {"id": "dup", "pergunta": "x", "opcoes": [
                {"id": "A", "label": "a", "arquivo": str(self.media / "a1.mp3")},
                {"id": "B", "label": "b", "arquivo": str(self.media / "a2.mp3")}]},
            {"id": "dup", "pergunta": "y", "opcoes": [  # the id appears twice
                {"id": "A", "label": "a", "arquivo": str(self.media / "a1.mp3")},
                {"id": "B", "label": "b", "arquivo": str(self.media / "a2.mp3")}]},
            {"id": "noq", "pergunta": "  ", "opcoes": [  # no question
                {"id": "A", "label": "a", "arquivo": str(self.media / "a1.mp3")},
                {"id": "B", "label": "b", "arquivo": str(self.media / "a2.mp3")}]},
            "not-a-round",
            {"id": "oneopt", "pergunta": "x", "opcoes": [  # a label missing -> 1 option
                {"id": "A", "label": "a", "arquivo": str(self.media / "a1.mp3")},
                {"id": "B", "label": "", "arquivo": str(self.media / "a2.mp3")}]},
            {"id": "outside", "pergunta": "x", "opcoes": [  # both files outside the folders
                {"id": "A", "label": "a", "arquivo": str(outside)},
                {"id": "B", "label": "b", "arquivo": str(outside)}]},
        ])
        # english-ok-end
        rounds, skipped = lib_votes.load_rounds(None)
        self.assertEqual([r["id"] for r in rounds], ["audio-1", "video-1", "dup"])
        self.assertEqual(skipped, 6)
        self.assertEqual(lib_votes.payload(None)["skipped"], 6)

    def test_symlink_out_of_the_folder_is_refused(self):
        outside = make_media(Path(self.tmp.name + "-outside") / "escape.mp4")
        link = self.media / "evil.mp4"
        link.symlink_to(outside)
        # english-ok-begin: the fixture reproduces the data file's Portuguese keys on purpose
        self.write_rounds([
            {"id": "evil", "pergunta": "x", "opcoes": [
                {"id": "A", "label": "a", "arquivo": str(link)},
                {"id": "B", "label": "b", "arquivo": str(link)}]},
        ])
        # english-ok-end
        rounds, _skipped = lib_votes.load_rounds(None)
        self.assertEqual(rounds, [])  # the link leaves the folder, so the round never loads
        self.assertEqual(lib_votes.locate_media("evil", "A", None), ("outside", None))

    def test_locate_media_by_ids_only(self):
        self.assertEqual(lib_votes.locate_media("audio-1", "A", None)[0], "ok")
        self.assertEqual(lib_votes.locate_media("audio-1", "Z", None)[0], "outside")
        self.assertEqual(lib_votes.locate_media("nope", "A", None)[0], "outside")
        self.assertEqual(lib_votes.locate_media("../../etc", "passwd", None)[0], "outside")
        self.assertEqual(lib_votes.locate_media("audio-1", "../../x", None)[0], "outside")

    # ── blindness ────────────────────────────────────────────────────────
    def test_origin_hidden_before_vote_and_visible_after(self):
        before = lib_votes.payload(None)
        audio = next(r for r in before["rounds"] if r["id"] == "audio-1")
        self.assertFalse(audio["voted"])
        for opt in audio["options"]:
            self.assertNotIn("origem", opt)
            self.assertNotIn(str(self.media), opt["media_url"])
            self.assertTrue(opt["media_url"].startswith(lib_votes.FILE_URL))
        blob = json.dumps(before)
        self.assertNotIn(str(self.base), blob)  # no file path ever leaves the server
        self.assertNotIn("origem", blob)

        rec = self.vote_audio()
        after = lib_votes.payload(None)
        audio = next(r for r in after["rounds"] if r["id"] == "audio-1")
        self.assertTrue(audio["voted"])
        self.assertEqual(audio["last_vote"], rec["ts"])
        self.assertEqual(audio["options"][0]["origem"],  # english-ok: the file's own keys
                         {"modelo": "demo", "executor": "glm", "tarefa": 1})  # english-ok: the file's own keys
        video = next(r for r in after["rounds"] if r["id"] == "video-1")
        self.assertFalse(video["voted"])  # the other round stays blind
        for opt in video["options"]:
            self.assertNotIn("origem", opt)

    def test_waiting_count(self):
        self.assertEqual(lib_votes.waiting_count(), 2)
        self.vote_audio()
        self.assertEqual(lib_votes.waiting_count(), 1)
        self.vote_audio(round="video-1", choice="B", scores={"A": 1, "B": 10}, comment="")
        self.assertEqual(lib_votes.waiting_count(), 0)

    def test_waiting_count_sees_rounds_whose_media_is_in_the_queue(self):
        queue = Path(self.tmp.name) / "queue"
        answers = queue / "respostas-beelink" / "midia"  # english-ok: queue dir name
        (queue / "tarefas-beelink").mkdir(parents=True)  # english-ok: queue dir name
        for name in ("a1.mp3", "a2.mp3", "v1.mp4", "v2.mp4"):
            make_media(answers / name)
        self.write_rounds(sample_rounds(answers))
        self.assertEqual(lib_votes.waiting_count(queue), 2)

    def test_label_that_names_the_technique_is_hidden_until_the_vote(self):
        rounds = sample_rounds(self.media)
        rounds[0]["opcoes"][0]["label"] = "Model X"  # english-ok: data file key
        self.write_rounds(rounds)
        self.assertNotIn("Model X", json.dumps(lib_votes.payload(None)))
        self.vote_audio()
        self.assertIn("Model X", json.dumps(lib_votes.payload(None)))

    # ── vote validation ──────────────────────────────────────────────────
    def test_valid_vote_shape(self):
        rec = self.vote_audio()
        self.assertEqual(rec["rodada"], "audio-1")
        self.assertEqual(rec["escolha"], "A")
        self.assertEqual(rec["notas"], {"A": 9, "B": 4})
        self.assertEqual(rec["comentario"], "primeira impressed")
        self.assertRegex(rec["ts"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        lines = (self.base / "votos.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0]), rec)
        mode = (self.base / "votos.jsonl").stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_score_out_of_range_and_non_integers(self):
        for bad in ({"A": 11, "B": 4}, {"A": -1, "B": 4}, {"A": 10.5, "B": 4},
                    {"A": "7", "B": 4}, {"A": True, "B": 4}):
            with self.assertRaises(lib_votes.VoteError, msg=str(bad)):
                self.vote_audio(scores=bad)
        with self.assertRaises(lib_votes.VoteError):
            self.vote_audio(scores={"C": 5})  # C is not an option of the round

    def test_choice_and_round_rejections(self):
        with self.assertRaises(lib_votes.VoteError):
            self.vote_audio(choice="Z")
        with self.assertRaises(lib_votes.VoteError):
            self.vote_audio(round="nope")
        with self.assertRaises(lib_votes.VoteError):
            self.vote_audio(round="bad id!")

    def test_comment_limits(self):
        rec = self.vote_audio(comment="x" * 1500)
        self.assertEqual(len(rec["comentario"]), 1000)  # clipped, like the old site
        with self.assertRaises(lib_votes.VoteError):
            self.vote_audio(comment="x" * 4001)
        self.assertEqual(self.vote_audio(comment=None)["comentario"], "")
        with self.assertRaises(lib_votes.VoteError):  # a comment that is not text is refused
            self.vote_audio(comment=7)

    def test_votes_never_rewrite(self):
        first = self.vote_audio(comment="um")
        second = self.vote_audio(comment="dois")  # the same round twice: the last one wins
        lines = (self.base / "votos.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual([json.loads(l)["comentario"] for l in lines], ["um", "dois"])
        payload = lib_votes.payload(None)
        audio = next(r for r in payload["rounds"] if r["id"] == "audio-1")
        self.assertEqual(audio["last_vote"], second["ts"])

    def test_concurrent_votes_are_whole_lines(self):
        barrier = threading.Barrier(8)
        errors: list[Exception] = []

        def vote(n: int) -> None:
            try:
                barrier.wait(timeout=10)
                lib_votes.record_vote(None, "audio-1", "A" if n % 2 else "B",
                                      {"A": n, "B": 10 - n}, f"voto {n}")
            except Exception as exc:  # noqa: BLE001 — the test asserts on the list
                errors.append(exc)

        threads = [threading.Thread(target=vote, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(errors, [])
        lines = (self.base / "votos.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 8)
        comments = [json.loads(line)["comentario"] for line in lines]
        self.assertEqual(sorted(comments), sorted(f"voto {n}" for n in range(8)))
        exported = (self.base / "votos-export.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(exported), 8)
        for line in exported:
            json.loads(line)

    # ── export (exportarVotosRsi format) ─────────────────────────────────
    def test_export_line_format(self):
        rec = self.vote_audio()
        lines = (self.base / "votos-export.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        doc = json.loads(lines[0])
        self.assertEqual(list(doc), ["ts", "schema", "event", "source", "rodada", "pergunta",
                                     "escolha", "escolha_label", "real", "notas",
                                     "comentario", "origem"])
        self.assertEqual(doc["schema"], "voto-humano-v1")
        self.assertEqual(doc["event"], "owner_score")
        self.assertEqual(doc["source"], lib_votes.EXPORT_SOURCE)
        self.assertEqual(doc["rodada"], "audio-1")
        self.assertEqual(doc["pergunta"], "Qual voz soa melhor?")
        self.assertEqual(doc["escolha"], "A")
        self.assertEqual(doc["escolha_label"], "Opção 1")  # english-ok: the export's own value
        self.assertEqual(doc["real"], 9)
        self.assertEqual(doc["origem"], {"modelo": "demo", "executor": "glm", "tarefa": 1})  # english-ok: the file's own keys
        mode = (self.base / "votos-export.jsonl").stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)
        self.assertFalse(list(self.base.glob("votos-export.jsonl.tmp*")))  # rename, no leftovers


class VotesHttp(unittest.TestCase):
    """The real server on 127.0.0.1: auth, CSRF, blind payload, Range, refusals."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        cls.base = tmp / "votes"
        cls.media = cls.base / "media"
        queue = tmp / "queue"
        (queue / "tarefas-beelink").mkdir(parents=True)  # english-ok: the queue's own folder name
        (tmp / "home").mkdir()
        (tmp / "logs").mkdir()
        outside = make_media(tmp / "outside" / "escape.mp4")
        for name in ("a1.mp3", "a2.mp3", "v1.mp4", "v2.mp4"):
            make_media(cls.media / name)
        link = cls.media / "evil.mp4"
        link.symlink_to(outside)
        rounds = sample_rounds(cls.media) + [
            # english-ok-begin: the fixture reproduces the data file's Portuguese keys on purpose
            {"id": "evil", "pergunta": "x", "opcoes": [
                {"id": "A", "label": "a", "arquivo": str(link)},
                {"id": "B", "label": "b", "arquivo": str(link)}]},
        ]
        # english-ok-end
        (cls.base / "rodadas.json").write_text(
            json.dumps(rounds, ensure_ascii=False, indent=1), encoding="utf-8")
        cls.token = "tok-" + os.urandom(12).hex()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        env = dict(os.environ)
        env["ORACFIT_VOTES_DIR"] = str(cls.base)
        env["ORACFIT_MEDIA_DIRS"] = ""
        env["HOME"] = str(tmp / "home")
        env.pop("ORACFIT_VOTES_HOOK", None)
        cls.server = subprocess.Popen(
            [sys.executable, str(ROOT / "bin" / "oracfit-panel-server.py"),
             "--panel-dir", str(ROOT / "panel"), "--logs-dir", str(tmp / "logs"),
             "--port", str(cls.port), "--bind", "127.0.0.1", "--auth-token", cls.token,
             "--agy-queue", str(queue)],
            env=env, stdout=open(tmp / "server.log", "wb"), stderr=subprocess.STDOUT)
        cls.url = f"http://127.0.0.1:{cls.port}"
        for _ in range(100):
            try:
                code, _body, _headers = cls.req("GET", "/login")
                if code == 200:
                    break
            except (urllib.error.URLError, OSError):
                pass
            time.sleep(0.1)
        else:
            raise RuntimeError("server did not come up: " + (tmp / "server.log").read_text()[-2000:])

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        try:
            cls.server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            cls.server.kill()
        cls.tmp.cleanup()

    @classmethod
    def req(cls, method, path, token=None, csrf=None, body=None, headers=None) -> tuple:
        request = urllib.request.Request(cls.url + path, method=method)
        if token:
            request.add_header("Authorization", "Bearer " + token)
        if csrf:
            request.add_header("X-CSRF-Token", csrf)
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            request.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, data=data, timeout=15) as res:
                return res.status, res.read(), dict(res.headers)
        except urllib.error.HTTPError as err:
            return err.code, err.read(), dict(err.headers)

    @classmethod
    def get(cls, path, **kw):
        return cls.req("GET", path, token=kw.pop("token", cls.token), **kw)

    @classmethod
    def csrf(cls) -> str:
        _code, body, _headers = cls.get("/api/gui/csrf")
        return json.loads(body)["token"]

    @classmethod
    def post_vote(cls, body, csrf_token=None, origin=None) -> tuple:
        return cls.req("POST", "/api/gui/votes", token=cls.token,
                       csrf=csrf_token, body=body) if origin is None else \
            cls.req("POST", "/api/gui/votes", token=cls.token, csrf=csrf_token,
                    body=body, headers={"Origin": origin})

    def file_url(self, rid: str, oid: str) -> str:
        from urllib.parse import quote
        return f"/api/gui/votes/file?round={quote(rid, safe='')}&option={quote(oid, safe='')}"

    # ── auth ─────────────────────────────────────────────────────────────
    def test_no_token_is_401(self):
        self.assertEqual(self.req("GET", "/api/gui/votes")[0], 401)
        self.assertEqual(self.req("GET", self.file_url("audio-1", "A"))[0], 401)
        self.assertEqual(self.req("HEAD", self.file_url("audio-1", "A"))[0], 401)
        self.assertEqual(self.req("POST", "/api/gui/votes",
                                  body={"round": "audio-1", "choice": "A",
                                        "scores": {"A": 5, "B": 5}})[0], 401)

    # ── GET payload ──────────────────────────────────────────────────────
    def test_get_votes_blind(self):
        code, body, _headers = self.get("/api/gui/votes")
        self.assertEqual(code, 200)
        doc = json.loads(body)
        self.assertTrue(doc["ok"] and doc["configured"])
        self.assertEqual([r["id"] for r in doc["rounds"]], ["audio-1", "video-1"])
        self.assertEqual(doc["pending"], 2)
        self.assertEqual(doc["skipped"], 1)  # the evil round (symlink) never loads
        for rnd in doc["rounds"]:
            self.assertIn(rnd["kind"], ("audio", "video"))
            self.assertFalse(rnd["voted"])
            self.assertIsNone(rnd["last_vote"])
            for opt in rnd["options"]:
                self.assertNotIn("origem", opt)
                self.assertEqual(opt["media_url"],
                                 f"{lib_votes.FILE_URL}?round={rnd['id']}&option={opt['id']}")
        self.assertNotIn(str(self.base), body.decode("utf-8"))

    # ── file route ───────────────────────────────────────────────────────
    def test_file_route_200_and_head(self):
        target = self.media / "a1.mp3"
        code, body, headers = self.get(self.file_url("audio-1", "A"))
        self.assertEqual(code, 200)
        self.assertEqual(body, target.read_bytes())
        self.assertEqual(headers["Content-Type"], lib_media.MEDIA_TYPES[".mp3"][1])
        self.assertEqual(int(headers["Content-Length"]), target.stat().st_size)
        code, _body, headers = self.req("HEAD", self.file_url("audio-1", "A"), token=self.token)
        self.assertEqual(code, 200)
        self.assertEqual(int(headers["Content-Length"]), target.stat().st_size)

    def test_file_route_range_206(self):
        target = self.media / "v1.mp4"
        data = target.read_bytes()
        code, body, headers = self.get(self.file_url("video-1", "A"),
                                       headers={"Range": "bytes=10-19"})
        self.assertEqual(code, 206)
        self.assertEqual(headers["Content-Range"], f"bytes 10-19/{len(data)}")
        self.assertEqual(body, data[10:20])
        code, body, _headers = self.get(self.file_url("video-1", "A"),
                                        headers={"Range": "bytes=-4"})
        self.assertEqual(code, 206)
        self.assertEqual(body, data[-4:])

    def test_file_route_refusals(self):
        self.assertEqual(self.get(self.file_url("video-1", "../v2"))[0], 403)  # not an option id
        self.assertEqual(self.get(self.file_url("evil", "A"))[0], 403)  # symlink leaves the folder
        self.assertEqual(self.get(self.file_url("nope", "A"))[0], 403)  # unknown round
        self.assertEqual(self.get(self.file_url("video-1", "Z"))[0], 403)  # unknown option
        self.assertEqual(self.get("/api/gui/votes/file")[0], 403)  # no ids at all

    # ── POST vote ────────────────────────────────────────────────────────
    def test_post_needs_csrf(self):
        vote = {"round": "audio-1", "choice": "A", "scores": {"A": 8, "B": 3}, "comment": ""}
        self.assertEqual(self.post_vote(vote)[0], 403)  # no token at all
        self.assertEqual(self.post_vote(vote, csrf_token="nope")[0], 403)
        self.assertEqual(self.post_vote(vote, csrf_token=self.csrf(),
                                        origin="https://evil.example")[0], 403)

    def test_post_invalid_bodies_are_400(self):
        good = lambda **over: {**{"round": "audio-1", "choice": "A",  # noqa: E731
                                  "scores": {"A": 8, "B": 3}, "comment": ""}, **over}
        token = self.csrf()
        for body in (good(round="nope"), good(choice="Z"), good(scores={"A": 11, "B": 3}),
                     good(scores={"A": "9", "B": 3}), good(scores={"C": 9, "A": 1, "B": 2}),
                     good(scores={"A": True, "B": 3}), good(comment="x" * 4001),
                     good(scores="all-10")):
            code, body_out, _headers = self.post_vote(body, csrf_token=token)
            self.assertEqual(code, 400, msg=str(body))
            self.assertFalse(json.loads(body_out)["ok"])

    def test_post_vote_roundtrip(self):
        token = self.csrf()
        vote = {"round": "audio-1", "choice": "A", "scores": {"A": 9, "B": 4},
                "comment": "primeira"}
        code, body, _headers = self.post_vote(vote, csrf_token=token)
        self.assertEqual(code, 200)
        doc = json.loads(body)
        self.assertTrue(doc["ok"])
        self.assertTrue(doc["ts"])
        rnd = doc["round"]
        self.assertTrue(rnd["voted"])
        self.assertEqual(rnd["last_vote"], doc["ts"])
        self.assertEqual(rnd["options"][0]["origem"]["modelo"], "demo")  # english-ok: the file's own key
        self.assertNotIn(str(self.base), body.decode("utf-8"))
        lines = (self.base / "votos.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        # a second vote on the same round appends: the last one is the one that counts
        vote2 = {"round": "audio-1", "choice": "B", "scores": {"A": 2, "B": 10},
                 "comment": "mudei de ideia"}
        code, body, _headers = self.post_vote(vote2, csrf_token=token)
        self.assertEqual(code, 200)
        lines = (self.base / "votos.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        code, body, _headers = self.get("/api/gui/votes")
        doc = json.loads(body)
        audio = next(r for r in doc["rounds"] if r["id"] == "audio-1")
        self.assertEqual(audio["last_vote"], json.loads(lines[-1])["ts"])
        exported = (self.base / "votos-export.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(exported), 2)


if __name__ == "__main__":
    unittest.main()
