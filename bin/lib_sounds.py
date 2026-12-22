#!/usr/bin/env python3
"""lib_sounds.py — sounds the owner records on the phone because the AI voice says them badly.

Data lives in ORACFIT_SOUNDS_DIR (no default; without it the API answers configured=false):
  sounds.json          list of {id, say, hint, used_in, example}; `example` is a file name inside
                       examples/, how the AI says it today
  takes/<id>/<ts>.<ext>  every recording exactly as the phone sent it, never overwritten
  ready/<id>.wav       the newest take cleaned: 48 kHz mono, low rumble and hiss reduced, silence cut
                       at both ends, short fades, peak at -3 dB; rebuilt on each new take
Recordings are a person's voice: folders 700, files 600, nothing leaves this machine.
"""
from __future__ import annotations

import array
import json
import math
import os
import re
import subprocess
import tempfile
import threading
import wave
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

SOUNDS_DIR_ENV = "ORACFIT_SOUNDS_DIR"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")
FILE_URL = "/api/gui/sounds/file"
MAX_BYTES = 8 * 1024 * 1024
MAX_SECONDS = 20
RATE = 48000
# what phones record: Chrome/Android sends webm, Safari/iPhone sends mp4
EXTENSIONS = {"audio/webm": ".webm", "audio/mp4": ".m4a", "audio/ogg": ".ogg", "audio/wav": ".wav",
              "audio/x-wav": ".wav", "audio/aac": ".aac", "audio/mpeg": ".mp3"}
_lock = threading.Lock()


class SoundError(ValueError):
    """A recording the API refuses."""


def sounds_dir() -> Path | None:
    raw = os.environ.get(SOUNDS_DIR_ENV, "").strip()
    return Path(raw).expanduser() if raw else None


def load(base: Path) -> list[dict]:
    try:
        rows = json.loads((base / "sounds.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out, seen = [], set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not ID_RE.match(str(row.get("id", ""))) or row["id"] in seen \
                or not str(row.get("say") or "").strip():
            continue
        seen.add(row["id"])
        out.append({k: str(row.get(k) or "").strip()[:300] for k in ("id", "say", "hint", "used_in", "example")})
    return out


def locate(sound_id: str, which: str) -> Path | None:
    """The file behind one id: never a path the browser sent."""
    base = sounds_dir()
    row = next((r for r in load(base) if r["id"] == sound_id), None) if base else None
    if row is None:
        return None
    if which == "ready":
        folder, target = base / "ready", base / "ready" / f"{sound_id}.wav"
    elif which == "example" and row["example"]:
        folder, target = base / "examples", base / "examples" / row["example"]
    else:
        return None
    try:
        real = target.resolve(strict=True)
        real.relative_to(folder.resolve(strict=True))
    except (OSError, ValueError):
        return None
    return real if real.is_file() else None


def _entry(row: dict) -> dict:
    ready = locate(row["id"], "ready")
    url = f"{FILE_URL}?id={quote(row['id'], safe='')}"
    stamp = ready.stat().st_mtime if ready else None
    return {
        "id": row["id"], "say": row["say"], "hint": row["hint"], "used_in": row["used_in"],
        "example_url": f"{url}&which=example" if locate(row["id"], "example") else None,
        "ready_url": f"{url}&which=ready&v={int(stamp)}" if stamp else None,
        "recorded_at": datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if stamp else None,
    }


def payload() -> dict:
    base = sounds_dir()
    if base is None:
        return {"ok": True, "configured": False, "pending": 0, "sounds": []}
    rows = [_entry(r) for r in load(base)]
    return {"ok": True, "configured": True, "pending": sum(1 for r in rows if not r["ready_url"]),
            "sounds": rows}


def clean(samples: array.array) -> tuple[array.array, list[str]]:
    """Cut the silence, fade the ends, set the level. Returns the audio and what to warn about."""
    if not samples:
        raise SoundError("empty recording")
    step = RATE // 100
    levels = [math.sqrt(sum(s * s for s in samples[i:i + step]) / step)
              for i in range(0, max(1, len(samples) - step + 1), step)]
    top = max(levels)
    if top < 60:
        raise SoundError("nothing was heard in this recording")
    floor = sorted(levels)[len(levels) // 10]
    gate = min(max(top * 0.03, floor * 2.5), top * 0.25)
    loud = [i for i, level in enumerate(levels) if level > gate]
    start = max(0, loud[0] - 4) * step
    end = min(len(samples), (loud[-1] + 9) * step)
    warnings = []
    raw_peak = max(max(samples), -min(samples))
    if sum(1 for s in samples if abs(s) >= 32700) > 40:
        warnings.append("clipped")
    if raw_peak < 1600:
        warnings.append("quiet")
    if floor > top * 0.2 and len(levels) > 40:
        warnings.append("noisy")
    out = samples[start:end]
    gain = 0.708 * 32767 / max(1, max(max(out), -min(out)))
    fade_in, fade_out = min(RATE // 100, len(out) // 4), min(RATE // 25, len(out) // 4)
    for i in range(len(out)):
        g = gain * min(1.0, i / fade_in if fade_in else 1.0, (len(out) - 1 - i) / fade_out if fade_out else 1.0)
        out[i] = int(max(-32768, min(32767, out[i] * g)))
    return out, warnings


def _decode(path: Path) -> array.array:
    try:
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file", "-i", str(path), "-vn",
             "-t", str(MAX_SECONDS), "-af", "highpass=f=70,afftdn=nr=10", "-ac", "1", "-ar", str(RATE),
             "-f", "s16le", "pipe:1"], capture_output=True, timeout=40)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SoundError(f"could not read the recording ({type(exc).__name__})") from exc
    if proc.returncode != 0 or len(proc.stdout) < 2:
        raise SoundError("could not read the recording")
    return array.array("h", proc.stdout[:len(proc.stdout) // 2 * 2])


def _private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def record(sound_id: str, content_type: str, data: bytes) -> dict:
    """Keep the take as it came, then rebuild ready/<id>.wav from it."""
    base = sounds_dir()
    if base is None:
        raise SoundError("the sounds folder is not configured on this panel")
    row = next((r for r in load(base) if r["id"] == sound_id), None)
    if row is None:
        raise SoundError("unknown sound")
    ext = EXTENSIONS.get(content_type.split(";")[0].strip().lower())
    if ext is None:
        raise SoundError("this kind of file is not a recording")
    if not 0 < len(data) <= MAX_BYTES:
        raise SoundError("recording is empty or too big")
    with _lock:
        folder = _private_dir(base / "takes" / sound_id)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        take = folder / f"{stamp}{ext}"
        fd = os.open(take, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        audio, warnings = clean(_decode(take))
        ready = _private_dir(base / "ready")
        fd, tmp = tempfile.mkstemp(dir=ready, suffix=".tmp")  # mode 600
        try:
            with os.fdopen(fd, "wb") as f, wave.open(f, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(RATE)
                w.writeframes(audio.tobytes())
            os.replace(tmp, ready / f"{sound_id}.wav")
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    return {"sound": _entry(row), "seconds": round(len(audio) / RATE, 2), "warnings": warnings}
