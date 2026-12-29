#!/usr/bin/env python3
"""Recorded sounds: cleaning, private files, and nothing reachable except by a known id."""
import array
import io
import json
import math
import os
import stat
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
import lib_sounds  # noqa: E402
import lib_votes  # noqa: E402

RATE = lib_sounds.RATE


def wav(seconds=0.6, level=9000, lead=0.8, tail=0.8) -> bytes:
    body = [int(level * math.sin(2 * math.pi * 220 * i / RATE)) for i in range(int(RATE * seconds))]
    data = array.array("h", [0] * int(RATE * lead) + body + [0] * int(RATE * tail))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(data.tobytes())
    return buf.getvalue()


class Sounds(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        (self.base / "examples").mkdir()
        (self.base / "examples" / "engine.mp3").write_bytes(b"x")
        (self.base / "secret.mp3").write_bytes(b"x")
        (self.base / "sounds.json").write_text(json.dumps([
            {"id": "engine", "say": "Vroom", "example": "engine.mp3"},
            {"id": "laugh", "say": "Ho", "example": "../secret.mp3"},
            {"id": "../bad", "say": "x"}, {"id": "empty", "say": " "}]))
        patcher = mock.patch.dict(os.environ, {lib_sounds.SOUNDS_DIR_ENV: str(self.base)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_take_is_kept_and_silence_is_cut(self):
        out = lib_sounds.record("engine", "audio/wav", wav())
        self.assertTrue(0.6 <= out["seconds"] <= 0.8, out)
        self.assertEqual(out["warnings"], [])
        self.assertTrue(out["sound"]["ready_url"])
        lib_sounds.record("engine", "audio/wav", wav())
        takes = list((self.base / "takes" / "engine").iterdir())
        self.assertEqual(len(takes), 2)
        for f in [*takes, self.base / "ready" / "engine.wav"]:
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertEqual(lib_sounds.payload()["pending"], 1)

    def test_quiet_and_clipped_takes_warn(self):
        self.assertIn("quiet", lib_sounds.record("engine", "audio/wav", wav(level=700))["warnings"])
        self.assertIn("clipped", lib_sounds.clean(array.array("h", [32767, -32768] * 24000))[1])

    def test_refusals_keep_the_previous_sound(self):
        lib_sounds.record("engine", "audio/wav", wav())
        before = (self.base / "ready" / "engine.wav").read_bytes()
        for args in (("engine", "audio/wav", wav(level=0)), ("engine", "audio/webm", b"not audio"),
                     ("engine", "text/html", b"x"), ("engine", "audio/wav", b""),
                     ("nope", "audio/wav", wav()), ("../bad", "audio/wav", wav())):
            with self.assertRaises(lib_sounds.SoundError):
                lib_sounds.record(*args)
        self.assertEqual((self.base / "ready" / "engine.wav").read_bytes(), before)

    def test_only_known_ids_inside_the_folders(self):
        self.assertIsNotNone(lib_sounds.locate("engine", "example"))
        self.assertIsNone(lib_sounds.locate("laugh", "example"))
        self.assertIsNone(lib_sounds.locate("engine", "../secret.mp3"))
        self.assertEqual([s["id"] for s in lib_sounds.payload()["sounds"]], ["engine", "laugh"])


class Captions(unittest.TestCase):
    def test_broken_caption_is_no_caption(self):
        good = lib_votes._caption({"heard": "a", "words": [{"w": "Ho", "t0": 0, "t1": 1, "p": 0.1}]})
        self.assertTrue(good["words"][0]["weak"])
        for bad in (None, {}, {"words": []}, {"words": [{"w": "x"}]}, {"words": "x"}):
            self.assertIsNone(lib_votes._caption(bad))


if __name__ == "__main__":
    unittest.main()
