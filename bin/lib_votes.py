#!/usr/bin/env python3
"""lib_votes.py — the owner's blind votes on media rounds (video, audio, image) in the panel.

Data lives in ORACFIT_VOTES_DIR (no default; without it the API answers ok with configured=false and
the screen explains). Files, exactly the ones the quiz.christmas site writes (lib/votacao.ts) —
both sites write the same files, so names and formats stay identical, Portuguese keys included:
  rodadas.json        list of {id, pergunta, opcoes:[{id, label, arquivo, origem}]}  # english-ok: the data file's own Portuguese keys
  votos.jsonl         one line per vote {ts, rodada, escolha, notas:{option_id: 0..10}, comentario}
  votos-export.jsonl  the RSI export of every vote, regenerated from votos.jsonl (temp file + rename)
  captions.json       optional, {round: {option: {script, heard, words:[{w, t0, t1, p}]}}}: what should
                      be said, when each word is said, and what a transcriber heard
  media/              the files the rounds point at (the gallery folders are allowed too)

Rules carried over from the old site (votacao.ts): round id /^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$/,
option id /^[A-Za-z0-9]{1,8}$/, 2..6 options per round, question <= 300 chars, label <= 120,
score is an integer 0..10 per existing option, media must be an absolute path inside the allowed
folders. A round that breaks any of these is skipped and counted.

The vote is blind: before the round is voted the API never returns the file path nor the origin of
an option; once the round has a vote, the origin comes along. Votes are append-only: one whole line
per write under a file lock, mode 600, never rewritten.

Read-only functions raise nothing that the callers do not expect; record_vote() raises VoteError
with a user-facing message for every rejected vote.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import lib_media

VOTES_DIR_ENV = "ORACFIT_VOTES_DIR"
HOOK_ENV = "ORACFIT_VOTES_HOOK"
ROUNDS_FILE = "rodadas.json"
VOTES_FILE = "votos.jsonl"
EXPORT_FILE = "votos-export.jsonl"
MEDIA_SUBDIR = "media"
CAPTIONS_FILE = "captions.json"
WEAK_WORD = 0.45  # below this the transcriber did not recognise the script word in the audio
FILE_URL = "/api/gui/votes/file"

ROUND_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,80}$")
OPTION_ID_RE = re.compile(r"^[a-zA-Z0-9]{1,8}$")
MIN_OPTIONS = 2
MAX_OPTIONS = 6
MAX_QUESTION = 300
MAX_LABEL = 120
MAX_ORIGEM_TEXT = 120
MAX_SCORE = 10
# the old site slices the comment to MAX and rejects only when the raw text is 4x longer
MAX_COMMENT = 1000
MAX_COMMENT_RAW = MAX_COMMENT * 4
EXPORT_SOURCE = "llms.surf/votar"

_write_lock = threading.Lock()
_export_lock = threading.Lock()


class VoteError(ValueError):
    """A vote the API refuses: the message goes straight to the screen."""


def votes_dir() -> Path | None:
    """The configured votes folder, or None when ORACFIT_VOTES_DIR is unset or empty."""
    raw = os.environ.get(VOTES_DIR_ENV, "").strip()
    if not raw:
        return None
    try:
        return Path(raw).expanduser()
    except (OSError, ValueError):
        return None


def allowed_roots(agy_queue: Path | None) -> list[dict]:
    """The folders a round file may live in: ORACFIT_VOTES_DIR/media plus the gallery folders."""
    roots: list[dict] = []
    base = votes_dir()
    if base is not None:
        roots.append({"kind": "votes", "machine": None, "path": str(base / MEDIA_SUBDIR)})
    roots.extend(lib_media.media_roots(agy_queue))
    seen: set[str] = set()
    out: list[dict] = []
    for root in roots:
        key = os.path.normcase(os.path.realpath(root["path"]))
        if key in seen:
            continue
        seen.add(key)
        out.append(root)
    return out


def _opt_kind(path: Path) -> str | None:
    return lib_media.MEDIA_TYPES.get(path.suffix.lower(), (None, None))[0]


def _normalize_origem(raw) -> dict:
    """origin {executor, modelo, tarefa}, strings clipped — same keys the old site keeps."""  # english-ok: the file's own keys
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    for key in ("executor", "modelo"):  # english-ok: the file's own keys
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            out[key] = value.strip()[:MAX_ORIGEM_TEXT]
    value = raw.get("tarefa")  # english-ok: the file's own key
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        out["tarefa"] = value  # english-ok: the file's own key
    return out


def load_rounds(agy_queue: Path | None) -> tuple[list[dict], int]:
    """The valid rounds of rodadas.json (internal form, file paths included) and how many were
    skipped. Same acceptance rules as normalizarRodada in the old site."""
    base = votes_dir()
    if base is None:
        return [], 0
    try:
        raw = (base / ROUNDS_FILE).read_text(encoding="utf-8")
    except OSError:
        return [], 0  # no rounds yet, or a folder the owner cannot read: nothing to vote on
    try:
        parsed = json.loads(raw)
    except ValueError:
        return [], 0
    if not isinstance(parsed, list):
        return [], 1
    roots = allowed_roots(agy_queue)
    rounds: list[dict] = []
    skipped = 0
    seen_ids: set[str] = set()
    for entry in parsed:
        if not isinstance(entry, dict):
            skipped += 1
            continue
        rid = entry.get("id").strip() if isinstance(entry.get("id"), str) else ""
        question = entry.get("pergunta").strip()[:MAX_QUESTION] \
            if isinstance(entry.get("pergunta"), str) else ""
        # english-ok: rodada/pergunta/opcoes/arquivo are the file's own Portuguese keys
        if not ROUND_ID_RE.match(rid) or rid in seen_ids or not question \
                or not isinstance(entry.get("opcoes"), list):
            skipped += 1
            continue
        options: list[dict] = []
        seen_opts: set[str] = set()
        for raw_opt in entry["opcoes"]:
            if not isinstance(raw_opt, dict):
                continue
            oid = raw_opt.get("id").strip() if isinstance(raw_opt.get("id"), str) else ""
            label = raw_opt.get("label").strip()[:MAX_LABEL] \
                if isinstance(raw_opt.get("label"), str) else ""
            file_path = raw_opt.get("arquivo").strip() if isinstance(raw_opt.get("arquivo"), str) else ""  # english-ok: "arquivo" is the rodadas.json key
            # english-ok: opcao id/label are the round file's own keys
            if not OPTION_ID_RE.match(oid) or oid in seen_opts or not label or not file_path:
                continue
            verdict, target = lib_media.locate(file_path, roots)
            kind = _opt_kind(target) if isinstance(target, Path) else None
            if verdict != "ok" or target is None or kind is None:
                continue
            seen_opts.add(oid)
            options.append({"id": oid, "label": label, "path": str(target), "kind": kind,
                            "origem": _normalize_origem(raw_opt.get("origem"))})
        if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
            skipped += 1
            continue
        seen_ids.add(rid)
        kinds = {o["kind"] for o in options}
        rounds.append({"id": rid, "question": question,
                       "kind": kinds.pop() if len(kinds) == 1 else "media",
                       "options": options})
    return rounds, skipped


def locate_media(round_id, option_id, agy_queue: Path | None) -> tuple[str, Path | None]:
    """Where the media of one option stands, by ids only — the browser never sends a path.

    ('ok', real path)      a media file inside the allowed folders
    ('missing', None)      the ids are valid but the file is not there / not a media type
    ('outside', None)      anything else: unknown ids, or a file that is not inside the allowed
                           folders (also a link that leaves them — lib_media.locate resolves first)
    """
    rid = str(round_id or "")
    oid = str(option_id or "")
    if not ROUND_ID_RE.match(rid) or not OPTION_ID_RE.match(oid):
        return "outside", None
    rounds, _skipped = load_rounds(agy_queue)
    round_data = next((r for r in rounds if r["id"] == rid), None)
    opt = next((o for o in (round_data or {}).get("options", []) if o["id"] == oid), None) \
        if round_data else None
    if opt is None:
        return "outside", None
    return lib_media.locate(opt["path"], allowed_roots(agy_queue))


def read_votes(base: Path) -> list[dict]:
    """The votes recorded so far, oldest first; torn or invalid lines are skipped."""
    out: list[dict] = []
    try:
        with (base / VOTES_FILE).open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    doc = json.loads(line)
                except ValueError:
                    continue
                if isinstance(doc, dict) and isinstance(doc.get("ts"), str) \
                        and isinstance(doc.get("rodada"), str):
                    out.append(doc)
    except OSError:
        pass
    return out


def _last_vote_by_round(votes: list[dict]) -> dict[str, str]:
    last: dict[str, str] = {}
    for vote in votes:
        last[str(vote.get("rodada"))] = str(vote.get("ts", ""))
    return last


def load_captions(base: Path) -> dict:
    try:
        doc = json.loads((base / CAPTIONS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _caption(raw) -> dict | None:
    """One option's caption, only the fields the screen uses; a broken entry is no caption."""
    if not isinstance(raw, dict) or not isinstance(raw.get("words"), list):
        return None
    words = []
    for item in raw["words"][:400]:
        try:
            words.append({"w": str(item["w"])[:60], "t0": float(item["t0"]), "t1": float(item["t1"]),
                          "weak": float(item.get("p", 1)) < WEAK_WORD})
        except (KeyError, TypeError, ValueError):
            return None
    return {"words": words, "heard": str(raw.get("heard") or "")[:1000]} if words else None


def _round_payload(round_data: dict, voted: bool, last_vote: str | None,
                   captions: dict | None = None) -> dict:
    """One round for the API: file paths never leave the server; the origin only after the vote."""
    options = []
    for number, opt in enumerate(round_data["options"], 1):
        item = {
            # the file's label often names the technique: until the vote the option is only a number
            "id": opt["id"], "label": opt["label"] if voted else f"Opção {number}",  # english-ok: UI text
            "media_url": f"{FILE_URL}?round={quote(round_data['id'], safe='')}"
                         f"&option={quote(opt['id'], safe='')}",
            "kind": opt["kind"],
        }
        caption = _caption(captions.get(opt["id"])) if isinstance(captions, dict) else None
        if caption:
            item["caption"] = caption
        if voted:
            item["origem"] = opt["origem"]
        options.append(item)
    return {"id": round_data["id"], "question": round_data["question"], "kind": round_data["kind"],
            "voted": voted, "last_vote": last_vote, "options": options}


def payload(agy_queue: Path | None, gone=None) -> dict:
    """GET /api/gui/votes: the rounds, what is still pending, no paths, blind until voted."""
    base = votes_dir()
    if base is None:
        return {"ok": True, "configured": False, "pending": 0, "rounds": [], "skipped": 0}
    rounds, skipped = load_rounds(agy_queue)
    last = _last_vote_by_round(read_votes(base))
    captions = load_captions(base)
    out = [_round_payload(r, r["id"] in last, last.get(r["id"]), captions.get(r["id"])) for r in rounds]
    for r in out:
        r["archived"] = bool(gone and not r["voted"] and gone.has(f"vote:{r['id']}"))
    return {"ok": True, "configured": True, "pending": sum(1 for r in out if not r["voted"] and not r["archived"]),
            "rounds": out, "skipped": skipped}


def waiting_count(agy_queue: Path | None = None, gone=None) -> int:
    """How many rounds still wait for a vote; 0 when the folder is not configured."""
    base = votes_dir()
    if base is None:
        return 0
    rounds, _skipped = load_rounds(agy_queue)
    voted = set(_last_vote_by_round(read_votes(base)))
    return sum(1 for r in rounds if r["id"] not in voted and not (gone and gone.has(f"vote:{r['id']}")))


def _export_line(vote: dict, rounds: list[dict]) -> dict:
    """One line of votos-export.jsonl, the exact exportarVotosRsi format."""
    round_data = next((r for r in rounds if r["id"] == str(vote.get("rodada"))), None)
    choice = str(vote.get("escolha", ""))
    opt = next((o for o in (round_data or {}).get("options", []) if o["id"] == choice), None)
    scores = vote.get("notas") if isinstance(vote.get("notas"), dict) else {}
    real = scores.get(choice)
    # english-ok-begin: the export line keeps the old site's Portuguese keys
    return {
        "ts": str(vote.get("ts", "")),
        "schema": "voto-humano-v1",
        "event": "owner_score",
        "source": EXPORT_SOURCE,
        "rodada": str(vote.get("rodada", "")),
        "pergunta": round_data["question"] if round_data else "",
        "escolha": choice,
        "escolha_label": opt["label"] if opt else choice,
        "real": real if isinstance(real, int) and not isinstance(real, bool) else None,
        "notas": scores,
        "comentario": str(vote.get("comentario", "")),
        "origem": opt["origem"] if opt else {},
    }
    # english-ok-end


def export_votes(base: Path, agy_queue: Path | None = None) -> int:
    """Rewrite votos-export.jsonl from votos.jsonl: temp file + rename, mode 600. The lock and the
    unique temp name keep two votes landing together from racing on the same temp file."""
    # The other site exports too, from another process: without a shared lock an older reading of the
    # votes could replace a newer one.
    with _export_lock, open(base / f".{EXPORT_FILE}.lock", "w") as shared:
        fcntl.flock(shared, fcntl.LOCK_EX)
        rounds, _skipped = load_rounds(agy_queue)
        lines = [json.dumps(_export_line(v, rounds), ensure_ascii=False) for v in read_votes(base)]
        dest = base / EXPORT_FILE
        tmp = base / f"{EXPORT_FILE}.tmp-{os.getpid()}-{threading.get_ident()}"
        data = ("\n".join(lines) + "\n").encode("utf-8") if lines else b""
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, data)
            finally:
                os.close(fd)
            os.chmod(tmp, 0o600)
            os.replace(tmp, dest)
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        os.chmod(dest, 0o600)
        return len(lines)


def record_vote(agy_queue: Path | None, round_id, choice, scores, comment) -> dict:
    """Validate and record one vote, then regenerate the export. Raises VoteError when refused."""
    base = votes_dir()
    if base is None:
        raise VoteError("the votes folder is not configured on this panel")
    rid = str(round_id or "").strip()
    if not ROUND_ID_RE.match(rid):
        raise VoteError("invalid round")
    rounds, _skipped = load_rounds(agy_queue)
    round_data = next((r for r in rounds if r["id"] == rid), None)
    if round_data is None:
        raise VoteError("invalid round")
    choice_id = str(choice or "").strip()
    opt = next((o for o in round_data["options"] if o["id"] == choice_id), None)
    if opt is None:
        raise VoteError("choice must be one of the options of the round")
    if scores is None:
        scores = {}
    if not isinstance(scores, dict):
        raise VoteError("scores must be an object of option id -> 0..10")
    valid_ids = {o["id"] for o in round_data["options"]}
    clean_scores: dict[str, int] = {}
    for key, value in scores.items():
        key = str(key)
        if key not in valid_ids:
            raise VoteError(f"scores has a score for '{key}', which is not an option of the round")
        if isinstance(value, bool) or not isinstance(value, int) \
                or not 0 <= value <= MAX_SCORE:
            raise VoteError(f"the score of '{key}' must be an integer from 0 to 10")
        clean_scores[key] = value
    if comment is not None and not isinstance(comment, str):
        raise VoteError("comment must be text")
    text = (comment or "").strip()
    if len(text) > MAX_COMMENT_RAW:
        raise VoteError(f"comment is too long (at most {MAX_COMMENT} characters)")
    text = text[:MAX_COMMENT]
    rec = {
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        # english-ok: the vote line keeps the old site's Portuguese keys
        "rodada": rid, "escolha": choice_id, "notas": clean_scores, "comentario": text,
    }
    line = (json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8")
    base.mkdir(parents=True, exist_ok=True)
    dest = base / VOTES_FILE
    # one whole line per write: the flock serializes writers (also the other site), O_APPEND puts
    # the line at the end, mode 600 keeps the votes private; the file is never rewritten
    with _write_lock:
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                os.write(fd, line)
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
    os.chmod(dest, 0o600)
    try:
        export_votes(base, agy_queue)
    except OSError as err:
        # The vote is already on disk: an error here would make the person vote twice.
        print(f"votes: the vote is saved, the export was not refreshed: {err}", file=sys.stderr)
    return rec
