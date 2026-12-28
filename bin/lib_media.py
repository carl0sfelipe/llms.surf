#!/usr/bin/env python3
"""lib_media.py — the media the queue tasks produce (video, image, audio) and the owner's review.

Sources, each declared by name (rule 38: an absent source shows as absent, it never disappears):
  queue   <queue>/<answers>/midia/ of every machine queue (lib_delegations.agy_queues)
  extra   ORACFIT_MEDIA_DIRS — more folders, separated by ':'

A file belongs to the tasks whose name starts with the same number: 030-chamada-v2.mp4 -> 030-…
Only the extensions in MEDIA_TYPES are media; anything else in these folders is never listed nor served.

The review is append-only, one JSON line per decision in <logs>/media-reviews.jsonl, written by the
panel server (POST /api/gui/media/review) through append_review():
  {"v":1,"ts":"…Z","path":"…","sha256":"…","decision":"approve|reject","note":"…"}
The state of a file is the LAST decision recorded for its sha256. A new or changed file has a sha256
without a decision, so it is "pending" again until the owner looks at it.

Reading never writes and never touches the queue. append_review() writes the logs folder only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import lib_archive
import lib_delegations as dl
import lib_objectives as lo

MEDIA_FOLDER = "midia"  # english-ok: the queue's own folder name
REVIEWS_FILE = "media-reviews.jsonl"
FILE_URL = "/api/gui/media/file"
DECISIONS = ("approve", "reject")
STATES = ("pending", "approved", "rejected", "archived")
STATE_OF = {"approve": "approved", "reject": "rejected"}
MAX_FILES = 2000
MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_NOTE = 2000
MAX_PATH = 4096
NUMBER_RE = re.compile(r"^(\d{1,6})-")
RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")

# extension -> (kind, content type). The same table lists, serves and types a file.
MEDIA_TYPES: dict[str, tuple[str, str]] = {
    ".mp4": ("video", "video/mp4"),
    ".m4v": ("video", "video/mp4"),
    ".webm": ("video", "video/webm"),
    ".mov": ("video", "video/quicktime"),
    ".ogv": ("video", "video/ogg"),
    ".png": ("image", "image/png"),
    ".jpg": ("image", "image/jpeg"),
    ".jpeg": ("image", "image/jpeg"),
    ".gif": ("image", "image/gif"),
    ".webp": ("image", "image/webp"),
    ".bmp": ("image", "image/bmp"),
    ".avif": ("image", "image/avif"),
    ".mp3": ("audio", "audio/mpeg"),
    ".wav": ("audio", "audio/wav"),
    ".ogg": ("audio", "audio/ogg"),
    ".oga": ("audio", "audio/ogg"),
    ".opus": ("audio", "audio/ogg"),
    ".m4a": ("audio", "audio/mp4"),
    ".aac": ("audio", "audio/aac"),
    ".flac": ("audio", "audio/flac"),
}

_lock = threading.Lock()
# real path -> ((size, mtime_ns, ctime_ns, inode), sha256): hashed once per content, not per request
_sha_cache: dict[str, tuple[tuple[int, int, int, int], str]] = {}


def _mtime_iso(st: os.stat_result) -> str:
    return datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def extra_dirs() -> list[Path]:
    """ORACFIT_MEDIA_DIRS split by ':' (empty parts and repeats left out)."""
    out: list[Path] = []
    seen: set[str] = set()
    for part in os.environ.get("ORACFIT_MEDIA_DIRS", "").split(":"):
        text = part.strip()
        if not text:
            continue
        path = Path(text).expanduser()
        key = os.path.normcase(os.path.abspath(path))
        if key in seen:
            continue
        seen.add(key)
        out.append(path)
    return out


def media_roots(agy_queue: Path | None) -> list[dict]:
    """The allowed folders, in order: one per machine queue, then the extra ones.
    A folder that appears twice (an extra that repeats a queue folder) is kept once."""
    roots: list[dict] = []
    if agy_queue is not None:
        for machine, _tasks_dir, answers_dir in dl.agy_queues(Path(agy_queue)):
            roots.append({"kind": "queue", "machine": machine, "path": str(answers_dir / MEDIA_FOLDER)})
    roots.extend({"kind": "extra", "machine": None, "path": str(path)} for path in extra_dirs())
    seen: set[str] = set()
    out: list[dict] = []
    for root in roots:
        key = os.path.normcase(os.path.realpath(root["path"]))
        if key in seen:
            continue
        seen.add(key)
        out.append(root)
    return out


def _inside(full: Path, root: Path) -> bool:
    real_root = os.path.realpath(root)
    if not real_root or Path(real_root) == Path(Path(real_root).anchor):
        return False  # the whole filesystem is never an allowed folder
    try:
        full.relative_to(Path(real_root))
    except ValueError:
        return False
    return True


def locate(raw, roots: list[dict]) -> tuple[str, Path | None]:
    """Where a requested path stands.

    ('ok', real path)      a media file inside one of the allowed folders
    ('missing', real path) inside the folders, but no file there / not a file / not a media type
    ('outside', None)      anything else. The real path is resolved first, so a link that leaves the
                           folders resolves outside and is refused like any other path outside.
    """
    if not isinstance(raw, str) or not raw or "\x00" in raw or len(raw) > MAX_PATH:
        return "outside", None
    try:
        full = Path(os.path.realpath(raw))
    except (OSError, ValueError):
        return "outside", None
    if not any(_inside(full, Path(root["path"])) for root in roots):
        return "outside", None
    if full.suffix.lower() not in MEDIA_TYPES or not full.is_file():
        return "missing", full
    try:
        if full.stat().st_size > MAX_FILE_BYTES:
            return "missing", full  # too big for the panel: the list skips it, so does the file route
    except OSError:
        return "missing", full
    return "ok", full


def number_of(name: str) -> str | None:
    """The task number at the start of a name ('030-chamada-v2.mp4' -> '30'), else None."""
    m = NUMBER_RE.match(name)
    return str(int(m.group(1))) if m else None


def tasks_for(items: list[dict], number: str | None, machine: str | None) -> list[dict]:
    """Queue tasks with that number. A queue folder only matches its own machine's tasks."""
    if number is None:
        return []
    out: list[dict] = []
    for it in items:
        if it.get("source") != "agy-ponte":
            continue
        if machine is not None and it.get("machine") != machine:
            continue
        if number_of(str(it.get("task", ""))) == number:
            out.append({"id": it["id"], "name": it.get("task"), "title": it.get("title", ""),
                        "machine": it.get("machine"), "state": it.get("state")})
    return out


def sha256_of(path: Path) -> str:
    """sha256 of the file, cached by (size, mtime, ctime, inode): changed content is hashed again,
    the rest is free. ctime is in the key because mtime can be set back (`cp -p`, `touch -r`) while
    a write always moves ctime."""
    path = Path(path)
    st = path.stat()
    key = str(path)
    stamp = (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
    hit = _sha_cache.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    value = digest.hexdigest()
    with _lock:
        if len(_sha_cache) > 4096:
            _sha_cache.clear()
        _sha_cache[key] = (stamp, value)
    return value


def scan(roots: list[dict]) -> tuple[list[tuple[dict, Path]], int, bool]:
    """Media files found: [(root, real path)], how many were skipped, and whether MAX_FILES cut it."""
    found: list[tuple[dict, Path]] = []
    seen: set[Path] = set()
    skipped = 0
    cut = False
    for root in roots:
        base = Path(root["path"])
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for fname in sorted(filenames):
                if fname.startswith(".") or Path(fname).suffix.lower() not in MEDIA_TYPES:
                    continue
                real = Path(os.path.realpath(os.path.join(dirpath, fname)))
                if real in seen:
                    continue  # the same file reached through two names or folders
                seen.add(real)
                try:
                    if not _inside(real, base):  # a link that leaves the folder: never listed
                        continue
                    st = real.stat()
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE_BYTES:
                    skipped += 1
                    continue
                if len(found) >= MAX_FILES:
                    cut = True
                    break
                found.append((root, real))
            if cut:
                break
        if cut:
            break
    return found, skipped, cut


def read_jsonl(path: Path) -> list[dict]:
    """Whole JSON objects, one per line; a torn line is skipped, a missing file is an empty list."""
    out: list[dict] = []
    try:
        with path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    doc = json.loads(line)
                except ValueError:
                    continue
                if isinstance(doc, dict):
                    out.append(doc)
    except OSError:
        pass
    return out


def reviews_path(logs_dir: Path) -> Path:
    return Path(logs_dir) / REVIEWS_FILE


def read_reviews(logs_dir: Path) -> list[dict]:
    return read_jsonl(reviews_path(logs_dir))


def review_by_sha(records: list[dict]) -> dict[str, dict]:
    """The last valid decision for each sha256 (the list is in file order, oldest first)."""
    by_sha: dict[str, dict] = {}
    for rec in records:
        sha = str(rec.get("sha256", ""))
        if sha and rec.get("decision") in DECISIONS:
            by_sha[sha] = {"ts": str(rec.get("ts", "")), "decision": rec["decision"],
                           "note": str(rec.get("note") or ""), "path": str(rec.get("path") or "")}
    return by_sha


def append_review(logs_dir: Path, path: Path, sha256: str, decision: str, note: str) -> dict:
    """Write one decision. The server is the only caller; it validates the path and the decision first."""
    if decision not in DECISIONS:
        raise ValueError("decision must be approve or reject")
    rec = {
        "v": 1, "ts": dl.now_iso(), "path": str(path), "sha256": sha256,
        "decision": decision, "note": str(note or "")[:MAX_NOTE],
    }
    dest = reviews_path(logs_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(rec, ensure_ascii=False) + "\n"
    with _lock:
        with dest.open("a", encoding="utf-8") as f:
            f.write(line)
    return rec


def fronts_for(item: dict, plans: list[dict]) -> list[dict]:
    """The plans whose tasks link a task of the file, in the order of objetivos.yml (lib_objectives)."""
    names = {t["name"] for t in item["tasks"]}
    return [{"id": str(p.get("id") or f"plan-{i + 1}"), "title": str(p.get("title") or "")}
            for i, p in enumerate(plans) if lo.linked_names(p) & names]


def build(logs_dir: Path, agy_queue: Path | None = None, items: list[dict] | None = None,
          plans: list[dict] | None = None) -> dict:
    """Every media file, newest first, with its task, its review state and the declared folders.
    With `plans` (the plans of lib_objectives) each file also says which fronts it belongs to."""
    roots = media_roots(agy_queue)
    if items is None:
        items = dl.build(logs_dir, agy_queue)["items"]
    found, skipped, cut = scan(roots)
    by_sha = review_by_sha(read_reviews(logs_dir))
    gone, task_fronts = lib_archive.Archive(logs_dir), lo.task_fronts(agy_queue)
    out: list[dict] = []
    for root, real in found:
        try:
            st = real.stat()
            digest = sha256_of(real)
        except OSError:
            continue  # written or removed between the walk and the read: not there now
        ext = real.suffix.lower()
        kind, mime = MEDIA_TYPES[ext]
        number = number_of(real.name)
        last = by_sha.get(digest)
        item = {
            "path": str(real), "name": real.name, "kind": kind, "mime": mime,
            "folder": root["path"], "machine": root["machine"],
            "size": st.st_size, "updated_at": _mtime_iso(st), "sha256": digest,
            "number": number, "tasks": tasks_for(items, number, root["machine"]),
            "state": STATE_OF[last["decision"]] if last else "pending",
            "review": dict(last) if last else None,
            "url": FILE_URL + "?path=" + quote(str(real), safe=""),
        }
        item["fronts"] = fronts_for(item, plans or [])
        if item["state"] == "pending" and (gone.has(f"media:{item['path']}", item["updated_at"]) or any(
                gone.has(f"front:{f}", item["updated_at"]) for t in item["tasks"] for f in task_fronts.get(t["name"], []))):
            item["state"] = "archived"  # the owner let it go: not waiting, still in the gallery
        out.append(item)
    out.sort(key=lambda m: (m["updated_at"], m["name"]), reverse=True)
    counts = {s: sum(1 for m in out if m["state"] == s) for s in STATES}
    return {
        "ok": True, "items": out, "counts": counts, "total": len(out),
        "roots": [{**r, "present": Path(r["path"]).is_dir()} for r in roots],
        "skipped": skipped, "truncated": cut, "reviews_path": str(reviews_path(logs_dir)),
    }


def parse_range(header: str | None, size: int) -> tuple[int, int] | str | None:
    """One `bytes=` range of a file of `size` bytes.

    (start, end)  inclusive bounds to send with 206
    "unsatisfiable"  the range starts past the end (416)
    None           no Range header, several ranges, another unit or a malformed one: send the whole file
    """
    if not header:
        return None
    m = RANGE_RE.match(header.strip())
    if not m:
        return None
    first, last = m.group(1), m.group(2)
    if first == "" and last == "":
        return None
    if first == "":
        suffix = int(last)
        if suffix == 0 or size == 0:
            return "unsatisfiable"
        return max(0, size - suffix), size - 1
    start = int(first)
    if start >= size:
        return "unsatisfiable"
    end = min(int(last), size - 1) if last else size - 1
    if end < start:
        return None
    return start, end
