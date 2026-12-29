#!/usr/bin/env python3
"""oracfit-panel-server.py — static panel/GUI + read-only logs mount (AD-8).

Usage:
  oracfit-panel-server.py --panel-dir DIR --logs-dir DIR [--port N] [--bind ADDR]
                          [--oracfit-root DIR] [--ring-target DIR]
                          [--owner-actions PATH]

Serves:
  /           -> passos.html (Passo a passo); index.html = run ao vivo; *.html = GUI
  /logs/      -> workdir .dispatch/logs/ (events.jsonl etc.) read-only
  /runtime-config.json -> path metadata (no write into panel/)
  /api/message (POST) -> HITL v1 (AD-8 amendment 2026-08-01): escreve
    mensagem do humano na fila do run (.dispatch/logs/inbox/<run_id>.jsonl)
    e, se pedido, toca o arquivo de interrupt que o runner watchdog ja
    checa (adapters/*/runner.sh). Nunca chama modelo diretamente daqui —
    so escreve arquivo; quem consome e o dispatch-mode.sh do proximo attempt.

REMOTE (2026-08-22 — celular/túnel, ver docs/gui-remote.md):
  --auth-token SEGREDO -> TODO pedido exige token (cookie oracfit_auth via
    POST /login, ou header Authorization: Bearer). Fail-closed: --bind fora
    do loopback SEM token recusa subir (exit 3). Token < 16 chars recusa.
  /login (GET form + POST JSON {"token": ...}) -> cookie HttpOnly
    SameSite=Strict (+Secure atrás de proxy https).
  /api/gui/modes (GET) -> modes (workdir overlay + root) e adapters com
    env.sh — alimenta o formulário de dispatch (regra 38: dispatch
    desligado aparece como desligado, nunca some).
  /api/dispatch (POST, SÓ com --enable-dispatch) -> inicia um dispatch DE
    VERDADE pelo mesmo caminho do terminal: oracfit daemon start (double-
    fork+setsid, imune à morte da GUI) + bin/oracfit-dispatch-gui.sh, que
    sourceia o adapter (zcode, opencode, …) e exec `oracfit run`. Sem
    --enable-dispatch o POST recusa 404 — o default da GUI continua
    read-only + HITL. Validação fail-closed ANTES do subprocess: mode tem
    que existir, spec resolve DENTRO do workdir e é .md, adapter tem
    env.sh, task casa [a-z0-9._-]. argv explícito, nunca shell=True.

GUI (2026-08-13) — endpoints READ-ONLY, exceto /api/ring-score:
  /api/rings           -> aneis do --ring-target (HITL de calibracao).
    ANTI-ANCORA: anel sem nota real NAO carrega a previsao do critic no
    payload — a previsao so volta na RESPOSTA do POST de score, senao ela
    vira ancora e a calibracao nao mede nada.
    Por anel fechado tambem: delivered (frase mecanica do close), screens
    (ring/screens/<RING>/ do alvo), note (ring/notes/<RING>.md filtrada) e
    how_to_test (linha "como testar" das notas/DO-DONO, se existir).
  /ring-file/<rel>     -> arquivo estatico RESTRITO ao ring/ do --ring-target
    (imagens de gate visual, notas). Path traversal bloqueado por
    os.path.realpath dentro da raiz permitida + whitelist de extensao.
  /api/ring-score (POST) -> unico write da GUI: executa
    `oracfit ring score RING-N --real N` de verdade (subprocess com argv
    explicito, nunca shell=True/eval; N inteiro 0-10; anel fechado e sem
    nota — validado ANTES do subprocess).
  /api/gui/home        -> agora: runs vivos, aneis abertos, disco, audit
  /api/gui/steps       -> próximo passo (uma coisa por vez) a partir do
    estado real: modelos, dono, falhas, notas, despachar, pronto
  /api/gui/decide (POST) -> grava 1 decisão sobre uma falha em
    <logs-dir>/decisions.jsonl; não despacha sozinho
  /api/gui/acao (POST) -> {id, choice:feito|depois} grava done/snooze no
    jsonl de ações do dono (--owner-actions / ORACFIT_OWNER_ACTIONS)
  /api/gui/ajuda (POST) -> {id, image data-url, note?} "Não tô achando":
    manda o print ao modelo de visão (ORACFIT_VISION_URL) e grava evidência
    em <logs-dir>/ajuda/ mesmo se o modelo estiver fora
  /api/gui/dispatches  -> 3 ledgers DECLARADOS (regra 38: fonte ausente
    aparece como ausente, nunca some em silencio)
  /api/gui/rings       -> ring-v1 do ledger central agrupado por run
  /api/gui/incidents   -> incidents/ + saida do incident.sh audit
  /api/gui/registry    -> model-registry.json + core/usage-limits.json
  /api/gui/corte       -> payload do corte-review.py (revisão do corte público)
  /api/gui/delegations -> the one list of dispatches every page reads (bin/lib_dispatches.py): queue,
                          connector, runs, ledgers and agent sessions, each once, with its board card
  /api/gui/delegations/<id> -> one of them with its timeline: thoughts, calls, plan, files, answer;
                          ?rev= answers {unchanged:true} while nothing changed
  /api/gui/pace        -> "too fast here": hold, save, wait or spend, per plan (bin/lib_pace_alerts.py)
  /api/gui/open        -> everything that waits for the owner, from every source, and what was let go
  /api/gui/archive (POST) -> {op: archive|restore, keys} + X-CSRF-Token: "let it go", valid on every page
                          (bin/lib_archive.py); nothing is deleted
  /api/gui/boards, /api/gui/board?id= (GET) -> the Kanban boards kept on this machine (bin/lib_board.py); id=all joins them
  /api/gui/board/marks (GET) -> per board, what was changed here since the last import, for whoever keeps the original
  /api/gui/projects (GET, POST) -> the owner's projects: what moves and waits in each, what belongs to none (bin/lib_projects.py)
  /api/gui/board (POST) -> {board, op: create|update|delete|link|unlink, id, set, dispatch} + X-CSRF-Token
  /api/gui/board/dispatch (POST) -> hand a card to a queue executor (needs ORACFIT_AGY_ACTIONS=1)
  /api/agent/session (POST) -> a session, or the quotas ({machine, quotas}: bin/lib_quota_relay.py), reported by bin/session-report.py on another machine; Bearer only
  /api/gui/cockpit     -> one read-only aggregate: quotas, balances, no-meter plans, activity, GPU,
                          objectives and wastes, with freshness/error per source (bin/lib_cockpit.py)
  /api/gui/fronts      -> one card per plan of objetivos.yml: running queue tasks (last live event),
                          latest answers and media, how many items wait for the owner (bin/lib_fronts.py)
  /api/gui/media       -> every media file of <queue>/respostas*/midia/ and ORACFIT_MEDIA_DIRS, with
                          its task (number at the start of the name) and review state (bin/lib_media.py)
  /api/gui/media/file  -> a media file, only from those folders (real path checked; a link that
                          leaves them is refused), single `Range` supported (206), type by extension
  /api/gui/media/review (POST) -> {path, decision: approve|reject, note} appends one line to
                          <logs-dir>/media-reviews.jsonl; the state of a file is the last decision
                          for its sha256, so a new or changed file is pending again

SOUNDS (2026-12 — the "Gravar sons" screen, bin/lib_sounds.py) — sounds the AI voice says badly, recorded  # english-ok: screen name
  by the owner on the phone. ORACFIT_SOUNDS_DIR; voices never leave the machine:
  /api/gui/sounds       (GET)  {ok, configured, pending, sounds:[{id, say, hint, used_in, example_url,
                               ready_url, recorded_at}]}
  /api/gui/sounds/file  (GET/HEAD) ?id=&which=example|ready, by id only
  /api/gui/sounds?id=   (POST) the raw audio body + X-CSRF-Token; the take is kept as it came and a
                               cleaned copy is rebuilt

VOTES (2026-12 — the "Votar" screen, bin/lib_votes.py) — the owner scores the videos, the voices and
  the images, one round at a time, blind (no path, no origin before the vote; the origin comes after):
  /api/gui/votes       (GET)  {ok, configured, pending, rounds:[{id, question, kind, voted,
                               last_vote, options:[{id, label, media_url, kind}]}], skipped};
                               reads ORACFIT_VOTES_DIR (rodadas.json), skipped counts invalid rounds
  /api/gui/votes/file  (GET/HEAD) the media of one option, by round+option id only (never a browser
                               path), only inside ORACFIT_VOTES_DIR/media or the gallery folders,
                               same `Range` handling as the gallery (shared _send_media_file)
  /api/gui/votes       (POST) {round, choice, scores:{option: 0..10}, comment<=1000} with
                               X-CSRF-Token appends one line to votos.jsonl (file lock, mode 600,
                               same file and format the quiz.christmas site writes) and regenerates
                               votos-export.jsonl; ORACFIT_VOTES_HOOK, when set, runs afterwards in
                               the background (parsed with shlex, no shell, 60s cap; a hook failure
                               is logged and never drops the vote)

ARENA (Milestone 4, docs/arena.md) — tournaments from bin/arena_orchestrator.py:
  /api/gui/arena            (GET)  list; local viewers only
  /api/gui/arena/token      (GET)  per-process random token; local viewers only
  /api/gui/arena/<id>       (GET)  blind view (no model names until decided); local only
  /api/gui/arena/<id>/pick  (POST) {label, by}; the only two writes, allowed ONLY
  /api/gui/arena/<id>/salvage (POST {label, by, answer}
  /api/gui/arena/<id>/atoms (GET)  atomic salvage slot board (blind); local only
  /api/gui/arena/<id>/compose        (POST {choices, by})  judge one atom composition
  /api/gui/arena/<id>/auto-salvage   (POST {budget})       judge the best compositions
  /api/gui/arena/<id>/compose-accept (POST {composite, by}) decide with an eligible one
       Every write is allowed ONLY when the viewer is local AND the Host is a loopback
       name AND Origin/Referer is same-origin AND X-Arena-Token matches the per-process
       token. Nothing from the request is executed: answers and compositions go through
       the same apply/oracle path as the CLI (path-checked edit blocks + the spec oracle).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import importlib.util
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
LOG_FILE_RE = re.compile(r"^[A-Za-z0-9._-]+\.log$")
RING_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
REAL_SCORE_RE = re.compile(r"^(10|[0-9])$")
MODE_ID_RE = re.compile(r"^[a-z0-9_]{1,64}$")
TASK_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
ADAPTER_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

# --auth-token: token curto é token quebrado — força estourar na subida
MIN_TOKEN_LEN = 16
AUTH_COOKIE = "oracfit_auth"
AUTH_COOKIE_MAX_AGE = 30 * 24 * 3600
# A session cookie older than this many seconds is renewed on the next request, so a panel used
# at least once a month never asks for the password again.
AUTH_COOKIE_RENEW_AFTER = 24 * 3600


def _session_key(token: str) -> bytes:
    """Derived from the panel token: sessions survive a restart, and changing the token ends them."""
    return hashlib.sha256(b"llms-surf-session:" + token.encode("utf-8")).digest()


lib_session_key = _session_key


def make_session(token: str, now: float | None = None) -> str:
    """Signed session value: v1.<expiry>.<hmac>. The token itself never goes into the cookie."""
    exp = int(now if now is not None else time.time()) + AUTH_COOKIE_MAX_AGE
    mac = hmac.new(_session_key(token), f"v1.{exp}".encode(), hashlib.sha256).hexdigest()
    return f"v1.{exp}.{mac}"


def check_session(token: str, value: str, now: float | None = None) -> int | None:
    """Expiry of a valid, unexpired session value, else None."""
    parts = value.split(".")
    if len(parts) != 3 or parts[0] != "v1" or not parts[1].isdigit():
        return None
    exp = int(parts[1])
    if exp < (now if now is not None else time.time()):
        return None
    want = hmac.new(_session_key(token), f"v1.{exp}".encode(), hashlib.sha256).hexdigest()
    return exp if secrets.compare_digest(parts[2], want) else None

NEXT_PATH_RE = re.compile(r"^/(?![/\\])[A-Za-z0-9._~/-]*(\?[A-Za-z0-9._~=&%+-]*)?$")


def safe_next(raw) -> str:
    """Where to go after login: a local path of this panel, or /home.html. Never another host:
    no scheme, no '//', no backslash, no '..', not the login page itself (open redirect guard)."""
    if not isinstance(raw, str) or len(raw) > 512 or not NEXT_PATH_RE.match(raw):
        return "/home.html"
    path = raw.split("?", 1)[0]
    if ".." in path or path.rstrip("/") in ("/login", ""):
        return "/home.html"
    return raw


def active_delegations(root: Path, logs_dir: Path, agy_queue: Path | None, active_runs: list[dict]) -> list[dict]:
    """Running and queued delegations for the home page (agents on every machine), minus the ones
    whose dispatch run is already listed among the live runs. Never raises: home must load."""
    try:
        items = lib_dispatches.build(root, logs_dir, agy_queue)["items"]
    except Exception:  # noqa: BLE001
        return []
    live = {str(r.get("run_id", "")) for r in active_runs}
    out = []
    for it in items:
        if it.get("state") not in ("running", "queued"):
            continue
        if it.get("run_id") and it["run_id"] in live:
            continue
        out.append({k: it.get(k) for k in ("id", "title", "agent", "machine", "model", "state",
                                           "updated_at", "live_tail", "card")})
    return out


def waiting_payload(logs_dir: Path, agy_queue: Path | None) -> dict:
    """What waits for the owner, for the home page. Never raises: when the check fails it says so
    instead of counting zero (a wrong 'nothing waits' is worse than a visible failure)."""
    try:
        return lib_fronts.waiting(logs_dir, agy_queue)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def login_location(path: str, query: str = "") -> str:
    """/login?next=<the page that was asked for>, only when that page is a safe local path."""
    target = path + (f"?{query}" if query else "")
    nxt = safe_next(target)
    if nxt == "/home.html" and target != "/home.html":
        return "/login"
    return "/login?next=" + quote(nxt, safe="")


LOGIN_PAGE = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Oracfit — entrar</title>
<style>
body{margin:0;font-family:system-ui,sans-serif;background:#0B1120;color:#E8F0FE;
     display:flex;min-height:100vh;align-items:center;justify-content:center}
form{background:#111827;padding:32px;border-radius:12px;width:min(92vw,360px);
     display:flex;flex-direction:column;gap:12px}
h1{font-size:18px;margin:0}p{font-size:13px;color:#8BA3C7;margin:0}
input{padding:12px;border-radius:8px;border:1px solid #4A6080;background:#0B1120;
      color:#E8F0FE;font-size:16px}
button{padding:12px;border-radius:8px;border:0;background:#FFB800;color:#0B1120;
       font-size:15px;font-weight:600;cursor:pointer}
#err{color:#FF4757;font-size:13px;min-height:1em}
</style>
</head>
<body>
<form id="f" method="post" action="/login">
  <h1>ORACFIT</h1>
  <p>Esta GUI está protegida por token.</p>
  <label for="u" style="font-size:12px;color:#8BA3C7">user</label>
  <input type="text" id="u" name="username" value="painel" autocomplete="username" readonly>
  <label for="t" style="font-size:12px;color:#8BA3C7">password</label>
  <input type="password" id="t" name="password" autocomplete="current-password" required autofocus>
  <input type="hidden" id="n" name="next" value="">
  <div id="err"></div>
  <button type="submit">entrar</button>
</form>
<script>
// A real form POST (no fetch): that is what makes phone browsers offer to save the password.
const params = new URLSearchParams(location.search);
document.getElementById("n").value = params.get("next") || "";
if (params.get("error")) document.getElementById("err").textContent = "wrong password";
</script>
</body>
</html>
""".encode("utf-8")


def enforce_bind_guard(bind: str, token: str | None) -> str | None:
    """Fail-closed do acesso remoto: bind fora do loopback exige token.

    Retorna a mensagem de erro (e o chamador sai 3) ou None se passou.
    Usado pelo main daqui E pelo main do oracfit-todo-server (a GUI real).
    """
    loopback = bind.startswith("127.") or bind in ("::1", "localhost")
    if loopback:
        return None
    if not token:
        return ("ERROR: --bind fora do loopback exige --auth-token — "
                "GUI sem autenticação não sobe em rede (fail-closed; docs/gui-remote.md)")
    if len(token) < MIN_TOKEN_LEN:
        return f"ERROR: --auth-token precisa de >= {MIN_TOKEN_LEN} caracteres"
    return None

# /ring-file/: só o que a página de calibração precisa (imagem de gate visual,
# render de terminal, nota do executor). Nada de .sh/.jsonl/.json por aqui.
RING_FILE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
}
IMG_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}

BIN_DIR = Path(__file__).resolve().parent
USAGE_HUB = BIN_DIR / "usage-hub.py"
RING_SCRIPT = BIN_DIR / "oracfit-ring.sh"
INCIDENT_SCRIPT = BIN_DIR / "incident.sh"


def _load_acao_lib():
    spec = importlib.util.spec_from_file_location(
        "oracfit_acao", BIN_DIR / "oracfit-acao.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("bin/oracfit-acao.py não encontrado")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


acao_lib = _load_acao_lib()

# Delegations to-do list + the llms.surf MCP connector (bin/lib_delegations.py, bin/lib_mcp.py).
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))
import lib_agy_actions  # noqa: E402
import lib_archive  # noqa: E402
import lib_board  # noqa: E402
import lib_cockpit  # noqa: E402
import lib_delegations  # noqa: E402
import lib_dispatches  # noqa: E402
import lib_fronts  # noqa: E402
import lib_media  # noqa: E402
import lib_objectives  # noqa: E402
import lib_memory  # noqa: E402
import lib_pace_alerts  # noqa: E402
import lib_pacing_sources  # noqa: E402
import lib_secrets  # noqa: E402
import lib_sessions  # noqa: E402
import lib_health  # noqa: E402
import lib_mcp  # noqa: E402
import lib_sounds  # noqa: E402
import lib_projects  # noqa: E402
import lib_quota_relay  # noqa: E402
import lib_votes  # noqa: E402

MCP_PATH = "/mcp"
MCP_BODY_MAX = 256 * 1024
MODEL_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,120}$")


def default_agy_queue() -> Path | None:
    """ORACFIT_AGY_QUEUE, else ~/agy-ponte when it exists, else None (declared as absent)."""
    env = os.environ.get("ORACFIT_AGY_QUEUE")
    if env:
        return Path(env).expanduser()
    home_queue = Path.home() / "agy-ponte"
    return home_queue if (home_queue / "tarefas").is_dir() else None  # english-ok: queue dir name
_USAGE_CACHE: tuple[float, dict] | None = None
_USAGE_CACHE_TTL = 15.0
_AUDIT_CACHE: tuple[float, dict] | None = None
_AUDIT_CACHE_TTL = 60.0


# ── leitura de fontes (tudo read-only) ───────────────────────────────────────

def read_jsonl(path: Path) -> list[dict]:
    """Linhas JSON validas de um .jsonl; linha quebrada e pulada, nunca mata."""
    out: list[dict] = []
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(e, dict):
            out.append(e)
    return out


def waste_report(usage_dir: Path, days: int) -> dict:
    """Failures from usage.jsonl grouped by executor and cause, for the cockpit waste block.

    Only delegate/queue failure rows inside the `days` window count. `repeat` is set when the same
    (executor, cause) failed at least three times — the threshold at which a repeat earns a rule.
    """
    from datetime import datetime

    path = Path(usage_dir) / "usage.jsonl"
    rows = read_jsonl(path)
    window_days = max(1, int(days))
    cutoff = time.time() - window_days * 86400
    groups: dict[tuple[str, str], dict] = {}
    for row in rows:
        if row.get("result") != "failure":
            continue
        if row.get("source") not in ("delegate", "queue"):
            continue
        ts = row.get("ts")
        if isinstance(ts, str) and ts:
            try:
                stamp = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                if stamp.timestamp() < cutoff:
                    continue
            except ValueError:
                pass
        extra = row.get("extra")
        extra = extra if isinstance(extra, dict) else {}
        executor = str(extra.get("engine") or "unknown")
        cause = str(extra.get("cause") or "other")
        seconds = extra.get("seconds")
        if not isinstance(seconds, (int, float)):
            seconds = 0
        group = groups.setdefault((executor, cause), {
            "executor": executor, "cause": cause,
            "failures": 0, "minutes_lost": 0.0, "fix": "",
        })
        group["failures"] += 1
        group["minutes_lost"] = round(group["minutes_lost"] + float(seconds) / 60.0, 1)
        if not group["fix"]:
            fix = extra.get("fix")
            if isinstance(fix, str) and fix:
                group["fix"] = fix
    items = list(groups.values())
    for group in items:
        group["repeat"] = group["failures"] >= 3
    items.sort(key=lambda g: (-g["failures"], g["executor"], g["cause"]))
    return {"ok": True, "days": window_days, "waste": items}


def checkpoint_sections(path: Path, hide_patterns: list[str]) -> dict[str, str]:
    """Secoes '## <ring> — …' do CHECKPOINTS.md, por ring.

    hide_patterns: linhas contendo qualquer padrao sao removidas do excerpt —
    e por aqui que a previsao do critic (owner_score_pred) vazaria para a
    tela antes da nota do dono (anti-ancora).
    """
    sections: dict[str, str] = {}
    if not path.is_file():
        return sections
    current: str | None = None
    buf: list[str] = []
    header = re.compile(r"^##\s+(\S+)\s+—")
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = header.match(line)
        if m:
            if current:
                sections[current] = "\n".join(buf).strip()
            current = m.group(1)
            buf = []
            continue
        if current is None:
            continue
        if any(pat in line for pat in hide_patterns):
            continue
        buf.append(line)
    if current:
        sections[current] = "\n".join(buf).strip()
    return sections


def extract_target_rings(target: Path) -> dict:
    """Aneis do run atual de um alvo com ring/ (state.json + ledger.jsonl)."""
    state_file = target / "ring" / "state.json"
    if not state_file.is_file():
        raise FileNotFoundError(f"{state_file} não existe — alvo sem ring init")
    state = json.loads(state_file.read_text(encoding="utf-8"))
    run = state.get("run") or ""
    score_field = state.get("score_field") or "owner_score_pred"
    # nas notas do executor so a previsao precisa sumir; no checkpoint tambem
    # a linha de biggest_gap — a opiniao do revisor so aparece DEPOIS da nota
    hide_note = [score_field, "owner_score_pred"]
    hide_ckpt = hide_note + ["**Critic:**", "biggest_gap"]
    events = [
        e for e in read_jsonl(target / "ring" / "ledger.jsonl")
        if e.get("schema") == "ring-v1" and e.get("run") == run
    ]
    rings = merge_ring_events(events, score_field)
    # excerpt do checkpoint sem a linha do critic (previsao vazaria — anti-ancora)
    excerpts = checkpoint_sections(target / "CHECKPOINTS.md", hide_ckpt)
    closed, open_rings = [], []
    for r in rings:
        if r.get("status") == "fechado":
            ex = excerpts.get(r["ring"], "")
            if ex:
                r["checkpoint_excerpt"] = ex[:900]
            r["plain"] = plain_summary(r)
            r["delivered"] = delivered_summary(r)
            r["screens"] = ring_screens(target, r["ring"])
            note = ring_note(target, r["ring"], hide_note)
            if note:
                r["note"] = note
            htt = extract_how_to_test(
                target / "ring" / "notes" / f"{r['ring']}.md",
                target / "DO-DONO.md",
            )
            if htt:
                r["how_to_test"] = htt
            if not r.get("scored"):
                # ANTI-ANCORA: previsao fica fora do payload ate a nota existir
                r.pop("pred", None)
                r.pop("delta", None)
            else:
                # nota ja dada — o veredito completo do critic pode aparecer
                critic = critic_verdict(target, r["ring"])
                if critic:
                    r["critic"] = critic
            closed.append(r)
        elif r.get("status") == "aberto":
            open_rings.append(r)
    # worktrees da casa chamam-se wt-<projeto>; o dono conhece o projeto
    name = target.name
    project = name[3:] if name.startswith("wt-") else name
    return {
        "target": str(target),
        "project": project,
        "run": run,
        "mode": state.get("mode"),
        "rings": closed,
        "open_rings": open_rings,
        "to_score": sum(1 for r in closed if not r.get("scored")),
    }


def delivered_summary(r: dict) -> str:
    """"O que foi entregue" — frase-template dos dados MECANICOS do close.
    Nunca usa previsao/veredito do critic (anti-ancora, aparece antes da nota)."""
    files = r.get("files_staged") or 0
    tests = r.get("test_files") or 0
    runs = (r.get("oracle") or {}).get("runs") or 0
    commit = r.get("build_commit")
    attempts = len(r.get("close_attempts") or [])
    bits = []
    if files:
        arq = "arquivo" if files == 1 else "arquivos"
        bits.append(f"Mexeu em {files} {arq}" + (f" ({tests} de teste)" if tests else ""))
    else:
        bits.append("Não mexeu em código — trabalho de organização ou documentação")
    if runs:
        vez = "vez" if runs == 1 else "vezes"
        bits.append(f"passou os testes automáticos {runs} {vez}")
    if commit:
        bits.append(f"commit {commit}")
    s = ", ".join(bits) + "."
    if attempts:
        vez = "vez" if attempts == 1 else "vezes"
        s += f" O sistema recusou a entrega {attempts} {vez} antes de aceitar."
    return s


def ring_screens(target: Path, ring: str) -> list[dict]:
    """Evidencias visuais de ring/screens/<RING>/ do alvo: imagem vira URL do
    /ring-file/; render de terminal (.txt pequeno) vai inline no payload."""
    d = target / "ring" / "screens" / ring
    out: list[dict] = []
    if not d.is_dir():
        return out
    for f in sorted(d.iterdir()):
        if not f.is_file():
            continue
        ext = f.suffix.lower()
        if ext in IMG_EXTS:
            out.append({"name": f.name, "kind": "img",
                        "url": f"/ring-file/screens/{quote(ring)}/{quote(f.name)}"})
        elif ext == ".txt" and f.stat().st_size <= 8192:
            try:
                content = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            out.append({"name": f.name, "kind": "text", "content": content})
    return out


def ring_note(target: Path, ring: str, hide_patterns: list[str]) -> str:
    """Nota completa do executor (ring/notes/<RING>.md), com as linhas que
    citariam a previsao do critic removidas (anti-ancora)."""
    f = target / "ring" / "notes" / f"{ring}.md"
    if not f.is_file():
        return ""
    try:
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    kept = [ln for ln in lines if not any(p in ln for p in hide_patterns)]
    return "\n".join(kept).strip()[:6000]


def extract_how_to_test(*paths: Path) -> str:
    """Primeira linha de "como testar" achada nas notas do anel ou DO-DONO.md.
    Se o rotulo tiver comando inline (apos ':'), usa; senao, a proxima linha
    nao-vazia. Sem match -> "" (a secao some, nunca placeholder)."""
    pat = re.compile(r"como testar|para testar", re.IGNORECASE)
    for p in paths:
        if not p.is_file():
            continue
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for i, line in enumerate(lines):
            if not pat.search(line):
                continue
            inline = line.split(":", 1)[1].strip() if ":" in line else ""
            if inline:
                return inline.strip("`").strip()[:400]
            for nxt in lines[i + 1:i + 6]:
                t = nxt.strip()
                if t and not t.startswith("```"):
                    return t.lstrip("$ ").strip("`").strip()[:400]
    return ""


def critic_verdict(target: Path, ring: str) -> dict | None:
    """Resumo util de ring/verdicts/<RING>.json — SO entra no payload depois
    da nota do dono. owner_score_pred nunca sai daqui (ja vai no campo pred)."""
    f = target / "ring" / "verdicts" / f"{ring}.json"
    if not f.is_file():
        return None
    try:
        v = json.loads(f.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(v, dict):
        return None
    claims = [c for c in (v.get("claims") or []) if isinstance(c, dict)]
    findings = [
        {"severity": x.get("severity"), "description": x.get("description")}
        for x in (v.get("findings") or []) if isinstance(x, dict)
    ]
    return {
        "verdict": v.get("verdict"),
        "biggest_gap": v.get("biggest_gap"),
        "claims_total": len(claims),
        "claims_verified": sum(1 for c in claims if c.get("status") == "VERIFIED"),
        "findings": findings[:8],
    }


def merge_ring_events(events: list[dict], score_field: str) -> list[dict]:
    """Funde eventos ring-v1 (open/close_attempt/close/abort/owner_score) por anel."""
    rings: dict[str, dict] = {}
    order: list[str] = []
    for e in events:
        ring = e.get("ring")
        ev = e.get("event")
        if not ring or not ev:
            continue
        if ring not in rings:
            rings[ring] = {"ring": ring, "status": "aberto", "close_attempts": [], "scored": False}
            order.append(ring)
        r = rings[ring]
        if ev == "open":
            r["hypothesis"] = e.get("hypothesis", "")
            r["opened_at"] = e.get("ts")
        elif ev == "close_attempt":
            r["close_attempts"].append(e.get("reason", "?"))
        elif ev == "close":
            r["status"] = "fechado"
            r["closed_at"] = e.get("ts")
            r["oracle"] = e.get("oracle")
            r["files_staged"] = e.get("files_staged")
            r["test_files"] = e.get("test_files")
            r["verdict"] = e.get("verdict")
            r["biggest_gap"] = e.get("biggest_gap")
            r["build_commit"] = e.get("build_commit")
            r["pred"] = e.get(score_field)
        elif ev == "abort":
            r["status"] = "abortado"
            r["abort_reason"] = e.get("reason")
        elif ev == "owner_score":
            r["scored"] = True
            r["real"] = e.get("real")
            r["pred"] = e.get("pred")
            r["delta"] = e.get("delta")
    return [rings[k] for k in order]


def plain_summary(r: dict) -> str:
    """Bloco "Em português claro" — template determinístico (sem LLM) sobre os
    números MEDIDOS do anel. NUNCA usa a previsão/veredito do critic: este
    texto aparece ANTES da nota do dono e não pode ancorar (anti-âncora)."""
    hyp = (r.get("hypothesis") or "um bloco de trabalho").strip().rstrip(".")
    oracle = r.get("oracle") or {}
    runs = oracle.get("runs") or 0
    files = r.get("files_staged") or 0
    tests = r.get("test_files") or 0
    attempts = len(r.get("close_attempts") or [])
    s = [f"Um robô trabalhou neste projeto e entregou: {hyp}."]
    if files:
        if tests:
            s.append(f"Mexeu em {files} arquivo(s), sendo {tests} de teste.")
        else:
            s.append(f"Mexeu em {files} arquivo(s).")
    else:
        s.append("Não mexeu em código — foi trabalho de organização ou documentação.")
    if runs:
        vez = "vez" if runs == 1 else "vezes"
        s.append(f"Os testes automáticos passaram {runs} {vez} antes da entrega.")
    if attempts:
        vez = "vez" if attempts == 1 else "vezes"
        s.append(f"O sistema devolveu o trabalho {attempts} {vez} por falta de requisito antes de aceitar.")
    s.append("Um revisor automático já deu a opinião dele — você vai vê-la depois de dar a sua.")
    return " ".join(s)


def central_ring_groups(root: Path) -> list[dict]:
    """Eventos ring-v1 do ledger central agrupados por run (mais recente 1º)."""
    events = [e for e in read_jsonl(root / "ledger" / "ledger.jsonl")
              if e.get("schema") == "ring-v1"]
    by_run: dict[str, list[dict]] = {}
    run_order: list[str] = []
    for e in events:
        run = e.get("run") or "?"
        if run not in by_run:
            by_run[run] = []
            run_order.append(run)
        by_run[run].append(e)
    groups = []
    for run in reversed(run_order):
        evs = by_run[run]
        rings = merge_ring_events(evs, "owner_score_pred")
        groups.append({
            "run": run,
            "mode": evs[0].get("mode"),
            "first_ts": evs[0].get("ts"),
            "last_ts": evs[-1].get("ts"),
            "rings": rings,
            "closed": sum(1 for r in rings if r["status"] == "fechado"),
            "scored": sum(1 for r in rings if r.get("scored")),
            "refused_attempts": sum(len(r["close_attempts"]) for r in rings),
        })
    return groups


def dispatch_sources(root: Path, logs_dir: Path) -> dict:
    """3 ledgers de dispatch, DECLARADOS (regra 38: fonte ausente aparece)."""
    srcs = [
        ("dispatch", root / "ledger" / "ledger.jsonl"),
        ("escalate", logs_dir / "escalate-ledger.jsonl"),
        ("batch", logs_dir / "batch-ledger.jsonl"),
    ]
    declared, runs = [], []
    for name, path in srcs:
        exists = path.is_file()
        entries = read_jsonl(path) if exists else []
        if name == "dispatch":
            # o ledger central mistura registros de dispatch e eventos ring-v1
            entries = [e for e in entries if e.get("task_name") and "schema" not in e]
        count = 0
        for e in entries:
            row = normalize_dispatch(name, e)
            if row:
                runs.append(row)
                count += 1
        declared.append({"source": name, "path": str(path), "exists": exists, "entries": count})
    runs.sort(key=lambda r: r.get("ts") or "", reverse=True)
    return {"sources": declared, "runs": runs}


def _join_fields(pairs: list[tuple[str, object]]) -> str:
    """Junta chave=valor; None/vazio some — nunca imprime 'tier=None'."""
    parts: list[str] = []
    for key, val in pairs:
        if val is None or val == "":
            continue
        parts.append(f"{key}={val}")
    return " ".join(parts)


def normalize_dispatch(source: str, e: dict) -> dict | None:
    if source == "dispatch":
        model = e.get("model") or {}
        mid = model.get("id") if isinstance(model, dict) else None
        ok = e.get("oracle_status") == "passou" or (
            e.get("oracle_status") == "sem-oraculo" and e.get("runner_exit") == "0")
        return {
            "source": source, "task": e.get("task_name"),
            "model": mid or "",
            "ts": e.get("started_at"), "duration_s": e.get("duration_seconds"),
            "ok": bool(ok),
            "detail": _join_fields([
                ("oracle", e.get("oracle_status")),
                ("runner", e.get("runner_exit")),
            ]),
            "id": lib_dispatches.ledger_id("ledger", e),
            "log_file": e.get("log_file"),
        }
    if source == "escalate":
        return {
            "source": source, "task": e.get("task_name"), "id": lib_dispatches.ledger_id(source, e),
            "model": e.get("model") or e.get("tier") or "",
            "ts": e.get("ts"), "duration_s": e.get("duration_s"),
            "ok": e.get("result") in ("success", "already-passing"),
            "detail": _join_fields([
                ("tier", e.get("tier")),
                ("attempt", e.get("attempt")),
            ]),
        }
    if source == "batch":
        total, okn = e.get("total"), e.get("ok")
        items = e.get("items") or []
        if total is not None and okn is not None:
            detail = f"{okn}/{total} ok"
        else:
            detail = ""
        return {
            "source": source, "task": e.get("run_id"), "id": lib_dispatches.ledger_id(source, e),
            "model": f"{len(items)} itens" if items else "",
            "ts": e.get("ts"), "duration_s": e.get("total_s"),
            "ok": bool(total is not None and okn == total),
            "detail": detail,
            "items": [
                {"task": i.get("task"), "ok": i.get("result") == "success",
                 "duration_s": i.get("duration_s")}
                for i in items
            ],
        }
    return None


STEP_IDS = ("modelos", "dono", "falhas", "notas", "despachar", "pronto")
DECIDE_CHOICES = ("tentar-de-novo", "eu-faco", "descartar")
ACAO_CHOICES = ("feito", "depois")
DONO_SECONDARY = (
    {"id": "feito", "label": "Já fiz"},
    {"id": "depois", "label": "Me lembre amanhã"},
)
AJUDA_IMAGE_RE = re.compile(
    r"^data:image/(png|jpeg);base64,(.+)$", re.DOTALL)
AJUDA_MAX_BYTES = 4 * 1024 * 1024
AJUDA_BODY_MAX = 8 * 1024 * 1024
JSON_BODY_MAX = 65536
# Arena (Milestone 4): one random token per process; the page reads it from a
# local-only GET and sends it back on every write. Never persisted, never logged.
ARENA_TOKEN = secrets.token_urlsafe(32)
ARENA_BODY_MAX = 256 * 1024
ARENA_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
ARENA_LABEL_RE = re.compile(r"^[A-Z]$")
ARENA_JUDGES = ("opus", "human")
ARENA_WRITE_ACTIONS = ("pick", "salvage", "compose", "auto-salvage", "compose-accept")
ARENA_COMPOSITE_RE = re.compile(r"^K\d{1,3}$")
ARENA_MAX_CHOICES = 500
ARENA_PANEL_AUTO_BUDGET = 8  # oracle runs one panel click may spend
ARENA_LOOPBACK = ("127.0.0.1", "::1")
VISION_TIMEOUT_S = 60
VISION_MAX_TOKENS = 300
VISION_URL_DEFAULT = "http://127.0.0.1:8000/v1"
VISION_MODEL_DEFAULT = "gemma-4-12b"
VISION_SYSTEM = (
    "O dono tem TDAH. Responda em pt-BR, no máximo 3 frases numeradas "
    "curtas, dizendo ONDE clicar no print (posição + texto do botão). "
    "Se o print não é a tela certa, diga qual abrir (use o link da ação)."
)


def parse_ajuda_image(image: object) -> tuple[bytes, str] | None:
    if not isinstance(image, str) or not image.strip():
        return None
    m = AJUDA_IMAGE_RE.match(image.strip())
    if not m:
        return None
    kind, b64 = m.group(1), m.group(2)
    try:
        raw = base64.b64decode(b64, validate=False)
    except Exception:
        return None
    if not raw or len(raw) > AJUDA_MAX_BYTES:
        return None
    return raw, ("png" if kind == "png" else "jpg")


def ajuda_messages(rec: dict, note: str, image: str) -> list[dict]:
    action = rec.get("action") if isinstance(rec.get("action"), dict) else {}
    user_text = "\n".join([
        f"título: {rec.get('title') or ''}",
        f"frase: {rec.get('plain') or ''}",
        f"passos: {json.dumps(rec.get('steps') or [], ensure_ascii=False)}",
        f"why: {rec.get('why') or ''}",
        f"href: {action.get('href') or ''}",
        f"nota: {note or ''}",
    ])
    return [
        {"role": "system", "content": VISION_SYSTEM},
        {"role": "user", "content": [
            {"type": "text", "text": user_text},
            {"type": "image_url", "image_url": {"url": image}},
        ]},
    ]


def call_vision(base_url: str, model: str, messages: list) -> tuple[str | None, str | None, float]:
    url = base_url.rstrip("/") + "/chat/completions"
    payload = json.dumps({
        "model": model,
        "max_tokens": VISION_MAX_TOKENS,
        "messages": messages,
    }).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.monotonic()
    fail = (
        "Não consegui falar com o modelo de visão. "
        "Ele pode estar desligado."
    )
    try:
        with urllib.request.urlopen(req, timeout=VISION_TIMEOUT_S) as resp:
            raw = resp.read()
        seconds = round(time.monotonic() - t0, 2)
        data = json.loads(raw.decode("utf-8"))
        answer = ((data.get("choices") or [{}])[0]
                  .get("message") or {}).get("content")
        if not isinstance(answer, str) or not answer.strip():
            return None, "O modelo de visão devolveu uma resposta vazia.", seconds
        return answer, None, seconds
    except Exception:
        seconds = round(time.monotonic() - t0, 2)
        return None, fail, seconds


def _plain(text: str) -> str:
    text = (text or "").strip()
    return text if len(text) <= 140 else text[:137] + "..."


def _run_key(row: dict) -> str:
    return f"{row.get('source')}:{row.get('task')}:{row.get('ts') or ''}"


def _decided_keys(logs_dir: Path) -> set[str]:
    return {str(d["run_key"]) for d in read_jsonl(logs_dir / "decisions.jsonl") if d.get("run_key")}


def _retry_tasks(logs_dir: Path) -> set[str]:
    out: set[str] = set()
    for d in read_jsonl(logs_dir / "decisions.jsonl"):
        if d.get("choice") != "tentar-de-novo":
            continue
        parts = str(d.get("run_key") or "").split(":", 2)
        if len(parts) >= 2 and parts[1]:
            out.add(parts[1])
    return out


def has_live_model(root: Path) -> bool:
    """≥1 modelo não aposentado (sem retired:true e id_status sem APOSENTADO)."""
    reg = root / "model-registry.json"
    if not reg.is_file():
        return False
    try:
        models = json.loads(reg.read_text(encoding="utf-8")).get("models") or []
    except (OSError, json.JSONDecodeError):
        return False
    for m in models:
        if not isinstance(m, dict):
            continue
        if m.get("retired") is True:
            continue
        status = str(m.get("id_status") or "")
        if "APOSENTADO" in status.upper():
            continue
        return True
    return False


def _why_failed(row: dict) -> str:
    src = row.get("source")
    if src == "dispatch":
        return "O teste automático não passou."
    if src == "escalate":
        return "O robô tentou e não conseguiu terminar."
    if src == "batch":
        return "Uma ou mais tarefas do lote não passaram."
    return "Esta tarefa não deu certo."


def failure_runs(root: Path, logs_dir: Path) -> list[dict]:
    """Falhas sem pass mais recente na mesma task e sem linha em decisions.jsonl."""
    runs = dispatch_sources(root, logs_dir)["runs"]
    decided = _decided_keys(logs_dir)
    gone = lib_archive.Archive(logs_dir)
    out: list[dict] = []
    for row in runs:
        if row.get("ok"):
            continue
        task = row.get("task")
        if not task:
            continue
        ts = row.get("ts") or ""
        # A failure without a time cannot be older than anything: keep it in view.
        later_pass = bool(ts) and any(
            r.get("ok") and r.get("task") == task and (r.get("ts") or "") > ts
            for r in runs
        )
        if later_pass:
            continue
        key = _run_key(row)
        if key in decided or gone.has(f"dispatch:{row['id']}"):
            continue
        out.append({
            "run_key": key,
            "id": row["id"],
            "task": task,
            "when": ts,
            "why_failed": _why_failed(row),
        })
    out.sort(key=lambda x: x.get("when") or "", reverse=True)
    return out


def _passed_tasks(runs: list[dict]) -> set[str]:
    return {r["task"] for r in runs if r.get("ok") and r.get("task")}


def pending_specs(workdir: Path | None, runs: list[dict], logs_dir: Path) -> list[dict]:
    """Specs .md em docs/**/specs/ e .dispatch/specs/ sem run passado."""
    if workdir is None:
        return []
    passed = _passed_tasks(runs)
    retries = _retry_tasks(logs_dir)
    found: list[dict] = []
    seen: set[str] = set()
    docs = workdir / "docs"
    if docs.is_dir():
        for p in docs.rglob("*.md"):
            if p.parent.name == "specs" and p.is_file():
                rel = _spec_rel(workdir, p)
                if rel and rel not in seen:
                    seen.add(rel)
                    found.append({"path": rel, "task": p.stem})
    extra = workdir / ".dispatch" / "specs"
    if extra.is_dir():
        for p in extra.glob("*.md"):
            if p.is_file():
                rel = _spec_rel(workdir, p)
                if rel and rel not in seen:
                    seen.add(rel)
                    found.append({"path": rel, "task": p.stem})
    pending = [s for s in found if s["task"] not in passed]
    pending.sort(key=lambda s: (0 if s["task"] in retries else 1, s["path"]))
    return [{"path": s["path"], "task": s["task"]} for s in pending]


def _spec_rel(workdir: Path, path: Path) -> str | None:
    try:
        return path.resolve().relative_to(workdir.resolve()).as_posix()
    except ValueError:
        return None


def build_gui_steps(
    root: Path,
    logs_dir: Path,
    ring_target: Path | None,
    dispatch_enabled: bool,
    workdir: Path | None,
    owner_actions: Path | None = None,
) -> dict:
    """Contrato de GET /api/gui/steps — ordem fixa, um único 'agora'."""
    runs = dispatch_sources(root, logs_dir)["runs"]
    failures = failure_runs(root, logs_dir)
    specs = pending_specs(workdir, runs, logs_dir)
    acoes_path = owner_actions if owner_actions is not None else acao_lib.resolve_path()
    gone = lib_archive.Archive(logs_dir)
    abertas = [a for a in acao_lib.open_list(acoes_path) if not gone.has(f"action:{a['id']}")]  # english-ok: name already in use here

    modelos = {
        "id": "modelos",
        "title": "Falta um modelo",
        "plain": _plain("Ainda não tem nenhum modelo pronto para o robô usar."),
        "why": "Sem um modelo ativo o Oracfit não tem com quem trabalhar. O comando abaixo lista e cadastra modelos.",
        "action": {"kind": "copy", "label": "Copiar comando", "command": "oracfit models"},
    }
    modelos_kind = "feito" if has_live_model(root) else "pending"
    if modelos_kind == "feito":
        modelos["title"] = "Modelos prontos"
        modelos["plain"] = _plain("Já existe pelo menos um modelo ativo.")

    dono = {
        "id": "dono",
        "title": "Nada pedindo você",
        "plain": _plain("Nenhum agente está esperando uma ação sua."),
        "why": "Quando um agente precisa que você faça algo, o pedido aparece aqui.",
        "action": {"kind": "none"},
    }
    if abertas:
        dono_kind = "pending"
        first = abertas[0]
        act = dict(first.get("action") or {"kind": "none"})
        act["secondary"] = [dict(x) for x in DONO_SECONDARY]
        dono["title"] = first["title"]
        dono["plain"] = _plain(first.get("plain") or "")
        if first.get("why"):
            dono["why"] = first["why"]
        dono["item"] = acao_lib.gui_item(first)
        dono["remaining"] = len(abertas) - 1
        dono["action"] = act
    else:
        dono_kind = "feito"

    falhas = {
        "id": "falhas",
        "title": "Uma tarefa falhou",
        "plain": _plain("Uma tarefa não deu certo. Escolha o que fazer com ela."),
        "why": "Quando uma tarefa falha, alguém precisa decidir: tentar de novo, fazer na mão ou deixar pra lá.",
        "action": {"kind": "none"},
    }
    if failures:
        falhas_kind = "pending"
        item = failures[0]
        falhas["item"] = {
            "run_key": item["run_key"],
            "task": item["task"],
            "when": item["when"],
            "why_failed": item["why_failed"],
        }
        falhas["remaining"] = len(failures)
        falhas["plain"] = _plain(
            f"A tarefa {item['task']} não deu certo. O que você quer fazer?"
        )
        falhas["action"] = {
            "kind": "choice",
            "options": [
                {"id": "tentar-de-novo", "label": "Tentar de novo",
                 "hint": "Manda a mesma tarefa outra vez", "recommended": True},
                {"id": "eu-faco", "label": "Eu faço",
                 "hint": "Você resolve isso na mão e segue em frente"},
                {"id": "descartar", "label": "Descartar",
                 "hint": "Deixa pra lá, não tenta de novo"},
            ],
        }
    else:
        falhas_kind = "feito"
        falhas["title"] = "Nenhuma falha esperando"
        falhas["plain"] = _plain("Não tem tarefa falha esperando a sua decisão.")

    notas = {
        "id": "notas",
        "title": "Dar notas",
        "plain": _plain("Tem trabalho pronto esperando a sua nota."),
        "why": "A sua nota ensina o sistema a acertar melhor da próxima vez.",
        "action": {"kind": "link", "label": "Dar notas agora", "href": "hitl.html"},
    }
    if ring_target is None:
        notas_kind = "pulado"
        notas["plain"] = _plain("Sem um projeto alvo, este passo não aparece.")
        notas["action"] = {"kind": "none"}
    else:
        to_score = 0
        try:
            to_score = int(extract_target_rings(ring_target).get("to_score") or 0)
        except Exception:
            to_score = 0
        if to_score > 0:
            notas_kind = "pending"
            n = "1 nota" if to_score == 1 else f"{to_score} notas"
            notas["plain"] = _plain(f"Tem {n} esperando você. Leva cerca de 2 minutos cada.")
        else:
            notas_kind = "feito"
            notas["title"] = "Notas em dia"
            notas["plain"] = _plain("Nenhum trabalho pronto está esperando a sua nota.")
            notas["action"] = {"kind": "none"}

    despachar = {
        "id": "despachar",
        "title": "Entregar uma tarefa",
        "plain": _plain("Tem um trabalho escrito que ainda ninguém começou."),
        "why": "O trabalho só começa quando você entrega a tarefa a um robô — daqui ou pelo terminal.",
        "action": {"kind": "none"},
    }
    if specs:
        despachar_kind = "pending"
        despachar["specs"] = specs
        first = specs[0]
        if dispatch_enabled:
            despachar["action"] = {
                "kind": "post",
                "label": "Despachar",
                "endpoint": "/api/dispatch",
                "payload": {
                    "mode": "normal",
                    "adapter": "opencode",
                    "spec": first["path"],
                    "task": first["task"],
                },
            }
        else:
            despachar["action"] = {
                "kind": "copy",
                "label": "Copiar comando",
                "command": f"oracfit run normal {first['path']} {first['task']}",
            }
    else:
        despachar_kind = "feito"
        despachar["title"] = "Nada para entregar"
        despachar["plain"] = _plain("Não tem trabalho escrito esperando para começar.")

    kinds = {
        "modelos": modelos_kind,
        "dono": dono_kind,
        "falhas": falhas_kind,
        "notas": notas_kind,
        "despachar": despachar_kind,
    }
    data = {
        "modelos": modelos,
        "dono": dono,
        "falhas": falhas,
        "notas": notas,
        "despachar": despachar,
    }
    found_agora = False
    for sid in ("modelos", "dono", "falhas", "notas", "despachar"):
        kind = kinds[sid]
        if kind == "pulado":
            data[sid]["state"] = "pulado"
        elif kind == "feito":
            data[sid]["state"] = "feito"
        elif not found_agora:
            data[sid]["state"] = "agora"
            found_agora = True
        else:
            data[sid]["state"] = "depois"

    pronto = {
        "id": "pronto",
        "title": "Tudo em dia.",
        "plain": _plain("Não tem nada pedindo a sua atenção agora."),
        "why": "Quando aparecer trabalho novo ou uma falha, esta tela volta a pedir uma decisão.",
        "action": {"kind": "none"},
        "state": "agora" if not found_agora else "depois",
    }

    steps = [data["modelos"], data["dono"], data["falhas"], data["notas"], data["despachar"], pronto]
    active = [s for s in steps if s["state"] != "pulado"]
    current = next((s for s in steps if s["state"] == "agora"), pronto)
    position = next(i for i, s in enumerate(active, 1) if s["id"] == current["id"])
    return {
        "ok": True,
        "current": current["id"],
        "total": len(active),
        "position": position,
        "steps": steps,
    }


def active_runs_from_events(logs_dir: Path, max_age_h: float = 12.0) -> list[dict]:
    """run_started sem run_finished no events.jsonl do workdir = vivo agora.

    Staleness: run sem run_finished mais velho que max_age_h não é "vivo",
    é run que morreu sem fechar o evento — mostrar como vivo seria sinal
    falso (família das regras 24/42: sensor mentindo sobre vida).
    """
    started: dict[str, dict] = {}
    for e in read_jsonl(logs_dir / "events.jsonl"):
        rid = e.get("run_id")
        if not rid:
            continue
        if e.get("type") == "run_started":
            started[rid] = {
                "run_id": rid, "task": e.get("task"), "mode": e.get("mode"),
                "model": e.get("model_id"), "started": e.get("ts"),
            }
        elif e.get("type") == "run_finished":
            started.pop(rid, None)
    out = []
    import datetime
    now = datetime.datetime.now(datetime.timezone.utc)
    for r in started.values():
        ts = r.get("started") or ""
        try:
            age_h = (now - datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds() / 3600
        except ValueError:
            age_h = None
        if age_h is not None and age_h > max_age_h:
            continue
        out.append(r)
    return out


def incident_audit(root: Path) -> dict:
    """`incident.sh audit` com cache (read-only; ~1s)."""
    global _AUDIT_CACHE
    now = time.time()
    if _AUDIT_CACHE is not None and now - _AUDIT_CACHE[0] < _AUDIT_CACHE_TTL:
        return _AUDIT_CACHE[1]
    payload: dict
    try:
        proc = subprocess.run(
            ["bash", str(INCIDENT_SCRIPT), "audit"],
            cwd=str(root), timeout=30, capture_output=True, text=True,
        )
        lines = [ln for ln in (proc.stdout + proc.stderr).splitlines() if ln.strip()]
        debts = [ln for ln in lines if "DÍVIDA" in ln or "DIVIDA" in ln]
        payload = {"ok": True, "exit": proc.returncode, "debts": debts, "lines": lines}
    except Exception as exc:  # sensor ausente nunca derruba a home (fail-open)
        payload = {"ok": False, "error": str(exc)}
    _AUDIT_CACHE = (now, payload)
    return payload


def auto_incidents(inc_dir: Path) -> list[dict]:
    """What `incident.sh record` wrote: one entry per cause, latest first, with its last lines."""
    out = []
    for path in (inc_dir / "uso").glob("auto-*.md"):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        meta = dict(ln.split(": ", 1) for ln in lines[:12] if ": " in ln)
        out.append({"id": path.stem, "title": meta.get("titulo", path.stem),  # english-ok: front matter key
                    "count": int(meta.get("count", "0")) if meta.get("count", "0").isdigit() else 0,
                    "last": meta.get("last", ""), "recent": [ln[2:] for ln in lines if ln.startswith("- ")][-5:][::-1]})
    return sorted(out, key=lambda i: i["last"], reverse=True)


def summarize_central_tail(root: Path, n: int = 12) -> list[dict]:
    out = []
    for e in read_jsonl(root / "ledger" / "ledger.jsonl")[-n:]:
        if e.get("schema") == "ring-v1":
            label = f"{e.get('event')} {e.get('ring')} · run {e.get('run')}"
            kind = "ring"
            ok = e.get("event") in ("close", "owner_score", "checkpoint_commit", "open")
            ts = e.get("ts")
        elif e.get("task_name"):
            label = f"dispatch {e.get('task_name')} · {(e.get('model') or {}).get('id', '?')}"
            kind = "dispatch"
            ok = e.get("oracle_status") in ("passou", "sem-oraculo")
            ts = e.get("started_at")
        else:
            label = ", ".join(sorted(e.keys()))[:80]
            kind, ok, ts = "outro", True, e.get("ts")
        out.append({"ts": ts, "kind": kind, "label": label, "ok": bool(ok)})
    out.reverse()
    return out


# ── arena write guard (Milestone 4): pure functions, tested without a socket ──

def viewer_is_local(client_ip: str) -> bool:
    return client_ip in ARENA_LOOPBACK


ARENA_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def host_is_loopback(headers) -> bool:
    """DNS-rebinding guard: a hostile domain resolved to 127.0.0.1 still sends its own name in
    Host (and a matching Origin), so the socket address alone proves nothing. Only loopback names."""
    host = (headers.get("Host") or "").strip()
    if not host:
        return False
    name = urlparse("//" + host).hostname or ""
    return name in ARENA_LOOPBACK_HOSTS


def same_origin(headers) -> bool:
    """Origin (or else Referer) must name the host the page was served from.
    Absent, 'null' or another host = refuse: no cross-site form posts."""
    host = (headers.get("Host") or "").strip()
    if not host:
        return False
    for name in ("Origin", "Referer"):
        value = (headers.get(name) or "").strip()
        if not value:
            continue
        parsed = urlparse(value)
        return parsed.scheme in ("http", "https") and parsed.netloc == host
    return False


def arena_write_allowed(client_ip: str, headers, supplied_token: str | None) -> tuple[bool, str]:
    """Local viewer AND same-origin AND the per-process token. Any miss = refused."""
    if not viewer_is_local(client_ip):
        return False, "arena writes are local-only"
    if not host_is_loopback(headers):
        return False, "refused: Host is not a loopback name (DNS rebinding guard)"
    if not same_origin(headers):
        return False, "refused: Origin/Referer missing or cross-site"
    if not supplied_token or not secrets.compare_digest(supplied_token, ARENA_TOKEN):
        return False, "refused: missing or wrong arena token"
    return True, ""


class OracfitPanelHandler(SimpleHTTPRequestHandler):
    panel_dir: Path
    logs_dir: Path
    runtime_config: bytes
    oracfit_root: Path
    ring_target: Path | None = None
    auth_token: str | None = None
    dispatch_enabled: bool = False
    owner_actions: Path | None = None
    agy_queue: Path | None = None
    # Owner actions on queue tasks (discard / retry / message) write to the queue's git repo:
    # off unless ORACFIT_AGY_ACTIONS=1 in the service environment.
    actions_enabled: bool = os.environ.get("ORACFIT_AGY_ACTIONS") == "1"
    _csrf_secret: bytes = secrets.token_bytes(32)

    # ── auth: cookie ou Bearer, comparação tempo-constante ───────────────────

    def _authorized(self) -> bool:
        if self.auth_token is None:
            return True
        header = self.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            supplied = header[7:].strip()
            return bool(supplied) and secrets.compare_digest(supplied, self.auth_token)
        cookie = None
        for part in self.headers.get("Cookie", "").split(";"):
            key, _, val = part.strip().partition("=")
            if key == AUTH_COOKIE:
                cookie = val
                break
        if not cookie:
            return False
        exp = check_session(self.auth_token, cookie)
        if exp is not None:
            # used again: push the expiry forward (sliding 30 days)
            if exp - time.time() < AUTH_COOKIE_MAX_AGE - AUTH_COOKIE_RENEW_AFTER:
                self._renew_session = True
            return True
        if secrets.compare_digest(cookie, self.auth_token):
            self._renew_session = True  # old cookie that carried the raw token: swap for a session
            return True
        return False

    def _session_cookie(self, value: str, max_age: int) -> str:
        # SameSite=Lax: coming back from another app or a link keeps the session (Strict dropped it,
        # so the phone asked for the password every time); cross-site POSTs still carry no cookie.
        cookie = f"{AUTH_COOKIE}={value}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"
        # behind cloudflared the browser only keeps Secure cookies over https
        if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https":
            cookie += "; Secure"
        return cookie

    def _deny_json(self) -> None:
        self._json_response(401, {
            "ok": False,
            "error": "não autenticado — POST /login {\"token\": …} (cookie) ou header Authorization: Bearer <token>",
        })

    def _read_json_body(self, max_len: int = JSON_BODY_MAX) -> dict | None:
        """Lê e valida o corpo JSON do POST; responde o erro e devolve None."""
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0 or length > max_len:
            self.send_error(400, "bad content-length")
            return None
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            self.send_error(400, "invalid json")
            return None
        if not isinstance(body, dict):
            self.send_error(400, "invalid json")
            return None
        return body

    def _login_page(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(LOGIN_PAGE)))
        self.end_headers()
        self.wfile.write(LOGIN_PAGE)

    def _handle_login_form(self) -> None:
        """Real form POST from the login page, so phone browsers offer to save the password."""
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0 or length > JSON_BODY_MAX:
            self.send_error(400, "bad content-length")
            return
        fields = parse_qs(self.rfile.read(length).decode("utf-8", "replace"), keep_blank_values=True)
        token = (fields.get("password") or [""])[0]
        nxt = safe_next((fields.get("next") or [""])[0])
        self.send_response(303)
        if token and self.auth_token and secrets.compare_digest(token, self.auth_token):
            self.send_header("Set-Cookie", self._session_cookie(make_session(self.auth_token),
                                                                AUTH_COOKIE_MAX_AGE))
            self.send_header("Location", nxt)
        else:
            self.send_header("Location", "/login?error=1" +
                             (f"&next={quote(nxt, safe='')}" if nxt != "/home.html" else ""))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _handle_logout(self) -> None:
        self.send_response(303)
        self.send_header("Set-Cookie", self._session_cookie("", 0))
        self.send_header("Location", "/login")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _handle_login(self, body: dict) -> None:
        token = str(body.get("token", ""))
        if not token or not self.auth_token \
                or not secrets.compare_digest(token, self.auth_token):
            self._deny_json()
            return
        cookie = self._session_cookie(make_session(self.auth_token), AUTH_COOKIE_MAX_AGE)
        out = json.dumps({"ok": True, "next": safe_next(body.get("next"))}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def _json_response(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _gauntlet_dir(self, run_id: str) -> Path | None:
        if not RUN_ID_RE.match(run_id):
            return None
        gauntlet = (self.logs_dir / "inbox" / f"{run_id}.run.gauntlet").resolve()
        try:
            gauntlet.relative_to(self.logs_dir.resolve())
        except ValueError:
            return None
        return gauntlet

    def _safe_log_file(self, run_id: str, name: str) -> Path | None:
        if not LOG_FILE_RE.match(name):
            return None
        gauntlet = self._gauntlet_dir(run_id)
        if gauntlet is None:
            return None
        target = (gauntlet / name).resolve()
        try:
            target.relative_to(gauntlet)
        except ValueError:
            return None
        return target

    def _handle_runfiles(self, qs: dict[str, list[str]]) -> None:
        run_id = (qs.get("run_id") or [""])[0]
        gauntlet = self._gauntlet_dir(run_id)
        if gauntlet is None:
            self.send_error(400, "invalid run_id")
            return
        if not gauntlet.is_dir():
            self.send_error(404, "run dir not found")
            return
        files = []
        for entry in sorted(gauntlet.iterdir()):
            if not entry.is_file():
                continue
            st = entry.stat()
            files.append({"name": entry.name, "size": st.st_size, "mtime": st.st_mtime})
        self._json_response(200, {"ok": True, "files": files})

    def _handle_tail(self, qs: dict[str, list[str]]) -> None:
        run_id = (qs.get("run_id") or [""])[0]
        name = (qs.get("file") or [""])[0]
        raw_bytes = (qs.get("bytes") or ["16384"])[0]
        try:
            nbytes = int(raw_bytes)
        except ValueError:
            self.send_error(400, "invalid bytes")
            return
        nbytes = max(1, min(nbytes, 65536))

        target = self._safe_log_file(run_id, name)
        if target is None:
            self.send_error(400, "invalid run_id or file")
            return
        if not target.is_file():
            self.send_error(404, "log not found")
            return

        size = target.stat().st_size
        start = max(0, size - nbytes)
        with target.open("rb") as f:
            f.seek(start)
            chunk = f.read()
        text = chunk.decode("utf-8", errors="replace")
        scan_len = min(size, 524288)
        with target.open("rb") as f:
            f.seek(max(0, size - scan_len))
            scan_data = f.read(scan_len)
        task_matches = list(re.finditer(rb"Executing task:\s+(\S+)", scan_data))
        current_task = (
            task_matches[-1].group(1).decode("utf-8", errors="replace") if task_matches else None
        )
        payload: dict = {"ok": True, "size": size, "tail": text}
        if current_task:
            payload["current_task"] = current_task
        self._json_response(200, payload)

    def _handle_usage(self) -> None:
        global _USAGE_CACHE
        now = time.time()
        if _USAGE_CACHE is not None and now - _USAGE_CACHE[0] < _USAGE_CACHE_TTL:
            self._json_response(200, _USAGE_CACHE[1])
            return
        try:
            status = subprocess.run(
                [sys.executable, str(USAGE_HUB), "status", "--json"],
                timeout=20, capture_output=True, text=True,
            )
            data = json.loads(status.stdout)
            providers = data.get("providers", [])
            for prov in providers:
                rec = subprocess.run(
                    [sys.executable, str(USAGE_HUB), "recommend",
                     "--provider", prov["provider"], "--json"],
                    timeout=20, capture_output=True, text=True,
                )
                rec_data = json.loads(rec.stdout)
                prov["action"] = rec_data.get("action")
                prov["message"] = rec_data.get("message")
            payload: dict = {
                "ok": True,
                "ts": now,
                "warn": data.get("warn"),
                "providers": providers,
            }
            _USAGE_CACHE = (now, payload)
        except Exception as exc:
            payload = {"ok": False, "error": str(exc)}
        self._json_response(200, payload)

    # ── GUI: endpoints read-only ─────────────────────────────────────────────

    def _resolve_target(self, project: str | None) -> Path | None:
        """Alvo de /api/gui/todo: --ring-target direto, ou irmão wt-<projeto>.

        Frota = worktrees wt-<projeto> irmãs do --ring-target. Path nunca é
        aceito (só nome simples) — traversal morre aqui. Sem --ring-target
        não há frota: None (o chamador declara a ausência, regra 38).
        """
        if self.ring_target is None:
            return None
        if not project:
            return self.ring_target
        if "/" in project or project.startswith(".") or ".." in project:
            return None
        base = self.ring_target.parent
        for cand in (base / f"wt-{project}", base / project):
            if cand.is_dir():
                return cand
        if self.ring_target.name in (project, f"wt-{project}"):
            return self.ring_target
        return None

    def _handle_rings(self) -> None:
        if self.ring_target is None:
            # No project linked to this panel is a normal state, not an error
            # (the HITL page explains it and teaches how to link one).
            self._json_response(200, {
                "ok": True,
                "configured": False,
                "reason": "panel started without --ring-target: no project is linked to this GUI",
            })
            return
        try:
            data = extract_target_rings(self.ring_target)
        except FileNotFoundError as exc:
            self._json_response(404, {"ok": False, "error": str(exc)})
            return
        except Exception as exc:
            self._json_response(500, {"ok": False, "error": str(exc)})
            return
        data["ok"] = True
        self._json_response(200, data)

    def _handle_gui_cockpit(self) -> None:
        """One aggregated read for the owner's cockpit; a reader bug must not blank the panel."""
        try:
            payload = lib_cockpit.snapshot(self.logs_dir, self.agy_queue)
        except Exception as exc:  # noqa: BLE001 — a reader bug must not take the whole page down
            self._json_response(500, {"ok": False, "error": f"cockpit failed: {exc}"})
            return
        self._json_response(200, payload)

    def _handle_gui_home(self) -> None:
        root = self.oracfit_root
        try:
            du = shutil.disk_usage(str(root))
            free_gb = round(du.free / 1e9, 1)
        except OSError:
            free_gb = None
        # regra 51: <25GB atenção, <10GB pausa trabalho em massa
        disk_level = "ok"
        if free_gb is not None and free_gb < 10:
            disk_level = "critico"
        elif free_gb is not None and free_gb < 25:
            disk_level = "atencao"
        open_rings = []
        for g in central_ring_groups(root):
            for r in g["rings"]:
                if r["status"] == "aberto":
                    open_rings.append({"run": g["run"], "mode": g["mode"], **r})
        to_score = None
        if self.ring_target is not None:
            try:
                to_score = extract_target_rings(self.ring_target)["to_score"]
            except Exception:
                to_score = None
        active_runs = active_runs_from_events(self.logs_dir)
        self._json_response(200, {
            "ok": True,
            "active_runs": active_runs,
            "active_delegations": active_delegations(root, self.logs_dir, self.agy_queue, active_runs),
            "open_rings": open_rings,
            "to_score": to_score,
            "ring_target": str(self.ring_target) if self.ring_target else None,
            "central_tail": summarize_central_tail(root),
            "disk": {"free_gb": free_gb, "level": disk_level},
            "audit": incident_audit(root),
            "waiting": waiting_payload(self.logs_dir, self.agy_queue),
        })

    def _owner_actions_path(self) -> Path:
        if self.owner_actions is not None:
            return Path(self.owner_actions)
        return acao_lib.resolve_path()

    def _steps_payload(self) -> dict:
        steps = build_gui_steps(
            self.oracfit_root,
            self.logs_dir,
            self.ring_target,
            self.dispatch_enabled,
            self._gui_workdir(),
            self._owner_actions_path(),
        )
        # so this page never says "all done" while another one lists what waits
        steps["waiting"] = waiting_payload(self.logs_dir, self.agy_queue).get("total", 0)
        return steps

    def _handle_gui_steps(self) -> None:
        self._json_response(200, self._steps_payload())

    def _handle_gui_decide(self, body: dict) -> None:
        run_key = body.get("run_key")
        choice = body.get("choice")
        if not isinstance(run_key, str) or not isinstance(choice, str) or not run_key or not choice:
            self._json_response(400, {"ok": False, "error": "corpo inválido"})
            return
        if choice not in DECIDE_CHOICES:
            self._json_response(400, {"ok": False, "error": "escolha inválida"})
            return
        failures = {f["run_key"]: f for f in failure_runs(self.oracfit_root, self.logs_dir)}
        if run_key not in failures:
            self._json_response(400, {"ok": False,
                                      "error": "essa falha não existe ou já foi decidida"})
            return
        dest = self.logs_dir / "decisions.jsonl"
        dest.parent.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with dest.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": ts, "run_key": run_key, "choice": choice},
                               ensure_ascii=False) + "\n")
        if choice == "descartar":  # english-ok: the choice id; letting it go here lets it go on every page
            lib_archive.write(self.logs_dir, "archive", [f"dispatch:{failures[run_key]['id']}"],
                              {f"dispatch:{failures[run_key]['id']}": failures[run_key]["task"]})
            lib_dispatches.forget()
        next_id = self._steps_payload()["current"]
        self._json_response(200, {"ok": True, "next": next_id})

    def _handle_gui_acao(self, body: dict) -> None:
        aid = body.get("id")
        choice = body.get("choice")
        if not isinstance(aid, str) or not isinstance(choice, str) or not aid or not choice:
            self._json_response(400, {"ok": False, "error": "corpo inválido"})
            return
        if choice not in ACAO_CHOICES:
            self._json_response(400, {"ok": False, "error": "escolha inválida"})
            return
        path = self._owner_actions_path()
        if not acao_lib.apply_choice(path, aid, choice):
            self._json_response(400, {"ok": False,
                                      "error": "essa ação não está aberta"})
            return
        next_id = self._steps_payload()["current"]
        self._json_response(200, {"ok": True, "next": next_id})

    def _handle_gui_ajuda(self, body: dict) -> None:
        aid = body.get("id")
        image = body.get("image")
        note = body.get("note") if isinstance(body.get("note"), str) else ""
        if not isinstance(aid, str) or not aid:
            self._json_response(400, {"ok": False, "error": "falta o id da ação"})
            return
        path = self._owner_actions_path()
        abertas = acao_lib.replay(path)
        if aid not in abertas:
            self._json_response(400, {"ok": False,
                                      "error": "essa ação não está aberta"})
            return
        parsed = parse_ajuda_image(image)
        if parsed is None:
            self._json_response(400, {"ok": False,
                "error": "mande um print (png ou jpeg, até 4 MB)"})
            return
        raw, ext = parsed
        rec = abertas[aid]
        dest_dir = self.logs_dir / "ajuda"
        dest_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
        stamp += f"{time.time_ns() % 1000000:06d}"
        img_path = dest_dir / f"{stamp}-{aid}.{ext}"
        json_path = dest_dir / f"{stamp}-{aid}.json"
        try:
            img_path.write_bytes(raw)
        except OSError:
            self._json_response(500, {"ok": False,
                                      "error": "não consegui gravar o print"})
            return
        model = os.environ.get("ORACFIT_VISION_MODEL") or VISION_MODEL_DEFAULT
        base = os.environ.get("ORACFIT_VISION_URL") or VISION_URL_DEFAULT
        messages = ajuda_messages(rec, note, image)
        answer, err, seconds = call_vision(base, model, messages)
        record = {
            "id": aid,
            "note": note,
            "answer": answer,
            "error": err,
            "model": model,
            "seconds": seconds,
            "question": {
                "title": rec.get("title") or "",
                "plain": rec.get("plain") or "",
                "steps": rec.get("steps") or [],
                "why": rec.get("why") or "",
                "href": (rec.get("action") or {}).get("href") or "",
            },
        }
        try:
            json_path.write_text(
                json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8")
            with (self.logs_dir / "ajuda.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass
        if err or not answer:
            self._json_response(502, {"ok": False, "error": err or (
                "Não consegui falar com o modelo de visão. "
                "Ele pode estar desligado.")})
            return
        self._json_response(200, {
            "ok": True, "answer": answer, "model": model, "seconds": seconds,
        })

    def _handle_gui_dispatches(self) -> None:
        self._json_response(200, {"ok": True, **dispatch_sources(self.oracfit_root, self.logs_dir)})

    def _handle_gui_rings(self) -> None:
        payload: dict = {"ok": True, "groups": central_ring_groups(self.oracfit_root),
                         "central_ledger": str(self.oracfit_root / "ledger" / "ledger.jsonl")}
        if self.ring_target is not None:
            try:
                payload["target"] = extract_target_rings(self.ring_target)
            except Exception:
                payload["target"] = None
        self._json_response(200, payload)

    def _handle_gui_incidents(self) -> None:
        inc_dir = self.oracfit_root / "incidents"
        items = []
        if inc_dir.is_dir():
            for f in inc_dir.glob("*.md"):
                if f.name == "README.md":
                    continue
                title = f.stem
                try:
                    for line in f.read_text(encoding="utf-8", errors="replace").splitlines()[:10]:
                        if line.startswith("# "):
                            title = line[2:].strip()
                            break
                except OSError:
                    pass
                items.append({"name": f.stem, "title": title, "path": str(f),
                              "mtime": f.stat().st_mtime})
        items.sort(key=lambda i: i["mtime"], reverse=True)
        self._json_response(200, {"ok": True, "incidents": items[:40], "auto": auto_incidents(inc_dir),
                                  "total": len(items), "audit": incident_audit(self.oracfit_root)})

    def _handle_gui_waste(self, qs: dict) -> None:
        """GET /api/gui/waste?days=N — wasted dispatches from usage.jsonl, by executor and cause."""
        days = 7
        raw = (qs.get("days") or ["7"])[0]
        try:
            days = max(1, int(raw))
        except (TypeError, ValueError):
            days = 7
        usage_dir = Path(os.environ.get("ORACFIT_USAGE_DIR", self.oracfit_root / ".dispatch" / "usage"))
        try:
            payload = waste_report(usage_dir, days)
        except Exception as exc:  # noqa: BLE001
            payload = {"ok": False, "error": str(exc)}
        self._json_response(200, payload)

    def _handle_gui_freellmapi(self) -> None:
        """Read-only FreeLLMAPI gateway status. Provider keys live only in the gateway;
        this endpoint reports whether the gateway key FILE exists, never its value."""
        if str(BIN_DIR) not in sys.path:
            sys.path.insert(0, str(BIN_DIR))
        import lib_freellmapi  # noqa: PLC0415 — lazy: the panel must start without it
        base_url = os.environ.get("FREELLMAPI_URL", lib_freellmapi.DEFAULT_BASE_URL)
        allowlist = self.oracfit_root / "data" / "free-provider-allowlist.json"
        status = lib_freellmapi.gateway_status(base_url, allowlist)
        status["viewer_is_local"] = self.client_address[0] in ("127.0.0.1", "::1")
        self._json_response(200, status)

    # ── arena (Milestone 4): blind tournament views + two guarded writes ─────

    def _arena_lib(self):
        if str(BIN_DIR) not in sys.path:
            sys.path.insert(0, str(BIN_DIR))
        import arena_orchestrator  # noqa: PLC0415 — lazy: the panel must start without it
        return arena_orchestrator

    def _arena_dir(self) -> Path:
        """Tournaments live next to the logs dir (<workdir>/.dispatch/arena): the CLI default."""
        return self.logs_dir.parent / "arena"

    def _arena_telemetry_dir(self) -> Path:
        return self.logs_dir.parent / "telemetry"

    def _arena_refuse(self, reason: str) -> None:
        self.close_connection = True  # nothing of the request is read after a refusal
        self._json_response(403, {"ok": False, "error": reason})

    def _arena_load(self, tournament_id: str):
        lib = self._arena_lib()
        return lib, lib.load(tournament_id, self._arena_dir())

    def _handle_gui_arena_list(self) -> None:
        if not viewer_is_local(self.client_address[0]) or not host_is_loopback(self.headers):
            self._arena_refuse("arena views are local-only")
            return
        try:
            data = self._arena_lib().list_tournaments(self._arena_dir())
        except OSError as exc:
            self._json_response(500, {"ok": False, "error": str(exc)})
            return
        self._json_response(200, {"ok": True, "viewer_is_local": True, "tournaments": data})

    def _handle_gui_arena_token(self) -> None:
        if not viewer_is_local(self.client_address[0]) or not host_is_loopback(self.headers):
            self._arena_refuse("the arena token is local-only")
            return
        self._json_response(200, {"ok": True, "token": ARENA_TOKEN})

    def _handle_gui_arena_detail(self, tournament_id: str) -> None:
        if not viewer_is_local(self.client_address[0]) or not host_is_loopback(self.headers):
            self._arena_refuse("arena views are local-only")
            return
        if not ARENA_ID_RE.match(tournament_id):
            self._json_response(400, {"ok": False, "error": "bad tournament id"})
            return
        try:
            lib, t = self._arena_load(tournament_id)
        except (RuntimeError, ValueError, OSError) as exc:
            self._json_response(404, {"ok": False, "error": str(exc)})
            return
        view = lib.reveal_view(t) if t.status == "decided" else lib.blind_view(t)
        self._json_response(200, {"ok": True, "viewer_is_local": True, "tournament": view})

    def _handle_gui_arena_atoms(self, tournament_id: str) -> None:
        if not viewer_is_local(self.client_address[0]) or not host_is_loopback(self.headers):
            self._arena_refuse("arena views are local-only")
            return
        if not ARENA_ID_RE.match(tournament_id):
            self._json_response(400, {"ok": False, "error": "bad tournament id"})
            return
        try:
            lib, t = self._arena_load(tournament_id)
            board = lib.atomic_view(t)
        except (RuntimeError, ValueError, OSError) as exc:
            self._json_response(409, {"ok": False, "error": str(exc)})
            return
        self._json_response(200, {"ok": True, "atoms": board})

    @staticmethod
    def _arena_choices(body: dict) -> dict | None:
        choices = body.get("choices")
        if not isinstance(choices, dict) or len(choices) > ARENA_MAX_CHOICES:
            return None
        if not all(isinstance(k, str) and isinstance(v, str) and len(k) <= 600 and len(v) <= 120
                   for k, v in choices.items()):
            return None
        return choices

    def _handle_gui_arena_write(self, tournament_id: str, action: str) -> None:
        """pick | salvage. Gate order: local viewer, same-origin, token; only then is the
        body read. Nothing from the request is executed: the answer text goes through
        the orchestrator's apply/oracle path (path-checked blocks + the spec oracle)."""
        allowed, why = arena_write_allowed(self.client_address[0], self.headers,
                                           self.headers.get("X-Arena-Token"))
        if not allowed:
            self._arena_refuse(why)
            return
        if not ARENA_ID_RE.match(tournament_id):
            self._json_response(400, {"ok": False, "error": "bad tournament id"})
            return
        body = self._read_json_body(ARENA_BODY_MAX)
        if body is None:
            return
        if action in ("compose", "auto-salvage", "compose-accept"):
            self._handle_gui_arena_atomic_write(tournament_id, action, body)
            return
        label, by = body.get("label"), body.get("by")
        if not isinstance(label, str) or not ARENA_LABEL_RE.match(label):
            self._json_response(400, {"ok": False, "error": "label must be one blind letter A-Z"})
            return
        if by not in ARENA_JUDGES:
            self._json_response(400, {"ok": False, "error": "by must be 'human' or 'opus'"})
            return
        answer = body.get("answer")
        if action == "salvage" and not isinstance(answer, str):
            self._json_response(400, {"ok": False, "error": "salvage needs the edited answer text"})
            return
        try:
            lib, t = self._arena_load(tournament_id)
            if action == "salvage":
                t = lib.salvage(t, label, by, answer, self._arena_dir(), self._arena_telemetry_dir())
            else:
                t = lib.pick(t, label, by, self._arena_dir(), self._arena_telemetry_dir())
        except (RuntimeError, ValueError, OSError) as exc:
            self._json_response(409, {"ok": False, "error": str(exc)})
            return
        self._json_response(200, {"ok": True, "tournament": lib.reveal_view(t)})

    def _handle_gui_arena_atomic_write(self, tournament_id: str, action: str, body: dict) -> None:
        """compose | auto-salvage | compose-accept, after the same gate as pick/salvage."""
        by = body.get("by", "human")
        if by not in ARENA_JUDGES:
            self._json_response(400, {"ok": False, "error": "by must be 'human' or 'opus'"})
            return
        choices = self._arena_choices(body) if action == "compose" else None
        if action == "compose" and choices is None:
            self._json_response(400, {"ok": False, "error": "choices must be an object {slot_id: alt_id}"})
            return
        composite = body.get("composite")
        if action == "compose-accept" and not (isinstance(composite, str) and ARENA_COMPOSITE_RE.match(composite)):
            self._json_response(400, {"ok": False, "error": "composite must look like K1"})
            return
        budget = body.get("budget", ARENA_PANEL_AUTO_BUDGET)
        if action == "auto-salvage" and not (isinstance(budget, int) and 1 <= budget <= ARENA_PANEL_AUTO_BUDGET):
            self._json_response(400, {"ok": False, "error": f"budget must be 1-{ARENA_PANEL_AUTO_BUDGET}"})
            return
        extra: dict = {}
        try:
            lib, t = self._arena_load(tournament_id)
            if action == "compose":
                t, record = lib.compose(t, choices, by, self._arena_dir())
                extra["composite"] = record["composite_id"]
            elif action == "auto-salvage":
                t, judged = lib.auto_salvage(t, self._arena_dir(), budget)
                extra["judged"] = [c["composite_id"] for c in judged]
            else:
                t = lib.accept_composite(t, composite, by, self._arena_dir(), self._arena_telemetry_dir())
        except (RuntimeError, ValueError, OSError) as exc:
            self._json_response(409, {"ok": False, "error": str(exc)})
            return
        view = lib.reveal_view(t) if t.status == "decided" else lib.blind_view(t)
        self._json_response(200, {"ok": True, "tournament": view, **extra})

    def _handle_gui_registry(self) -> None:
        root = self.oracfit_root
        models = []
        reg_file = root / "model-registry.json"
        if reg_file.is_file():
            try:
                for m in json.loads(reg_file.read_text(encoding="utf-8")).get("models", []):
                    status = str(m.get("id_status") or "")
                    models.append({
                        "id": m.get("id"), "provider": m.get("provider"),
                        "tier": m.get("tier"), "accuracy": m.get("accuracy"),
                        "latency_ms": m.get("latency_ms"),
                        "best_for": m.get("best_for") or [],
                        "verified_at": m.get("verified_at"),
                        "retired": "APOSENTADO" in status.upper(),
                    })
            except (OSError, json.JSONDecodeError):
                pass
        limits = {}
        lim_file = root / "core" / "usage-limits.json"
        if lim_file.is_file():
            try:
                raw = json.loads(lim_file.read_text(encoding="utf-8"))
                for pid, p in (raw.get("providers") or {}).items():
                    limits[pid] = {"plan": p.get("plan"), "windows": p.get("windows")}
            except (OSError, json.JSONDecodeError):
                pass
        self._json_response(200, {"ok": True, "models": models, "limits": limits,
                                  "registry_exists": reg_file.is_file()})

    # ── GUI: writes (score do HITL · dispatch com --enable-dispatch) ─────────

    def _gui_workdir(self) -> Path | None:
        """Workdir = pai do logs-dir, SÓ se o layout for <workdir>/.dispatch/logs."""
        if self.logs_dir.name == "logs" and self.logs_dir.parent.name == ".dispatch":
            return self.logs_dir.parent.parent
        return None

    def _handle_gui_modes(self) -> None:
        """Modes e adapters reais para o formulário — o que `oracfit run`
        resolveria: workdir overlay primeiro, root depois."""
        modes: list[str] = []
        workdir = self._gui_workdir()
        for base_dir in filter(None, (workdir, self.oracfit_root)):
            modes_dir = base_dir / "core" / "modes"
            if not modes_dir.is_dir():
                continue
            for f in sorted(modes_dir.glob("*.yaml")):
                if f.stem not in modes:
                    modes.append(f.stem)
        adapters = sorted(
            d.name for d in (self.oracfit_root / "adapters").glob("*")
            if (d / "env.sh").is_file()
        ) if (self.oracfit_root / "adapters").is_dir() else []
        self._json_response(200, {
            "ok": True, "modes": modes, "adapters": adapters,
            # regra 38: estado declarado, não omitido
            "dispatch_enabled": self.dispatch_enabled,
            "auth": self.auth_token is not None,
        })

    def _handle_dispatch(self, body: dict) -> None:
        if not self.dispatch_enabled:
            self._json_response(404, {"ok": False,
                                      "error": "dispatch pela GUI desligado — suba o servidor com --enable-dispatch"})
            return
        workdir = self._gui_workdir()
        if workdir is None:
            self._json_response(500, {"ok": False,
                                      "error": f"logs-dir {self.logs_dir} não segue <workdir>/.dispatch/logs — dispatch não sabe onde rodar"})
            return

        mode = str(body.get("mode", ""))
        spec = str(body.get("spec", ""))
        task = str(body.get("task", ""))
        adapter = str(body.get("adapter", "stub"))
        if not MODE_ID_RE.match(mode):
            self._json_response(400, {"ok": False, "error": f"mode={mode!r} inválido (esperado id tipo 'normal')"})
            return
        if not TASK_NAME_RE.match(task):
            self._json_response(400, {"ok": False, "error": f"task={task!r} inválida ([a-z0-9._-], começa com alfanumérico)"})
            return
        if not ADAPTER_RE.match(adapter) or not (self.oracfit_root / "adapters" / adapter / "env.sh").is_file():
            self._json_response(400, {"ok": False, "error": f"adapter={adapter!r} sem adapters/{adapter}/env.sh"})
            return
        # mode TEM que existir onde `oracfit run` resolveria (overlay + root)
        mode_yaml = (workdir / "core" / "modes" / f"{mode}.yaml")
        if not mode_yaml.is_file():
            mode_yaml = self.oracfit_root / "core" / "modes" / f"{mode}.yaml"
        if not mode_yaml.is_file():
            self._json_response(400, {"ok": False, "error": f"mode {mode!r} não existe (core/modes/{mode}.yaml não achado)"})
            return
        # spec resolve DENTRO do workdir e é .md — nada de /etc, nada de fora
        cand = Path(spec) if spec.startswith("/") else workdir / spec
        try:
            resolved = cand.resolve()
            resolved.relative_to(workdir.resolve())
        except (ValueError, OSError):
            self._json_response(400, {"ok": False, "error": f"spec {spec!r} fora do workdir {workdir}"})
            return
        if resolved.suffix != ".md" or not resolved.is_file():
            self._json_response(400, {"ok": False, "error": f"spec {spec!r} não é um .md existente dentro de {workdir}"})
            return

        status, payload = self._launch_dispatch(workdir, adapter, mode, resolved, task)
        self._json_response(status, payload)

    def _launch_dispatch(self, workdir: Path, adapter: str, mode: str, spec: Path, task: str,
                         model_ref: str = "") -> tuple[int, dict]:
        """Start one real dispatch (validated by the caller); used by the GUI form and by MCP."""
        # mesmo mecanismo do terminal: daemon start (double-fork+setsid,
        # imune à morte da GUI/sessão) + launcher que sourceia o adapter
        ts = time.strftime("%Y%m%d-%H%M%S")
        log = self.logs_dir / f"gui-dispatch-{ts}-{task}.log"
        cmd = [
            "bash", str(self.oracfit_root / "bin" / "oracfit-daemon.sh"), "start", str(log),
            "bash", str(self.oracfit_root / "bin" / "oracfit-dispatch-gui.sh"),
            adapter, mode, str(spec), task,
        ]
        env = {**os.environ, "ORACFIT_WORKDIR": str(workdir)}
        if model_ref:
            env["DISPATCH_MODEL_REF"] = model_ref
        try:
            proc = subprocess.run(
                cmd, cwd=str(workdir), timeout=60, capture_output=True, text=True, env=env,
            )
        except subprocess.TimeoutExpired:
            return 500, {"ok": False, "error": "daemon start estourou 60s"}
        if proc.returncode != 0:
            detail = " · ".join((proc.stderr.strip() or proc.stdout.strip()).splitlines()[-3:])
            return 500, {"ok": False, "exit": proc.returncode,
                         "error": detail or f"daemon start exited {proc.returncode} without a message"}
        return 200, {
            "ok": True, "task": task, "mode": mode, "adapter": adapter,
            "spec": str(spec), "log": str(log), "pid_file": f"{log}.pid",
            "watch": "index.html",
            "hint": "acompanhe em Run ao vivo; o run entra no events.jsonl em segundos",
        }

    # ── owner actions on queue tasks + live feed ─────────────────────────────
    def _csrf_token(self) -> str:
        key = lib_session_key(self.auth_token) if self.auth_token else self._csrf_secret
        return hmac.new(key, b"llms-surf-csrf", hashlib.sha256).hexdigest()[:40]

    def _same_origin(self) -> bool:
        """A browser always sends Origin on a cross-site POST; when present it must be this host."""
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").lower()
        return urlparse(origin).netloc.lower() == host

    def _handle_delegation_action(self) -> None:
        if not self.actions_enabled:
            self._json_response(403, {"ok": False, "error": "actions are off on this panel "
                                      "(set ORACFIT_AGY_ACTIONS=1 in the service and restart it)"})
            return
        supplied = self.headers.get("X-CSRF-Token", "")
        if not supplied or not secrets.compare_digest(supplied, self._csrf_token()) or not self._same_origin():
            self._json_response(403, {"ok": False, "error": "CSRF check failed: reload the page"})
            return
        body = self._read_json_body()
        if body is None:
            return
        if self.agy_queue is None:
            self._json_response(404, {"ok": False, "error": "no Antigravity queue configured"})
            return
        action = str(body.get("action", ""))
        did = str(body.get("id", ""))
        if action == "discard" and body.get("confirm") is not True:
            self._json_response(400, {"ok": False, "error": "discard needs confirm: true"})
            return
        try:
            if action == "start":
                out = lib_agy_actions.start(self.agy_queue, did)
            else:
                out = lib_agy_actions.run(self.agy_queue, did, action, str(body.get("text", "")))
        except lib_agy_actions.ActionError as exc:
            lib_agy_actions.record(self.logs_dir, {"action": action, "id": did, "ok": False,
                                                   "error": str(exc)})
            self._json_response(400, {"ok": False, "error": str(exc)})
            return
        except subprocess.TimeoutExpired:
            self._json_response(504, {"ok": False, "error": "git took too long; try again"})
            return
        lib_agy_actions.record(self.logs_dir, {**out, "text_chars": len(str(body.get("text", "")))})
        lib_dispatches.forget()
        self._json_response(200, out)

    # ── the one list of dispatches, the boards, sessions of other machines ───
    def _take_boards(self) -> None:
        for problem in lib_board.take_inbox(self.logs_dir, self.agy_queue / "boards" if self.agy_queue else None):
            print(f"[board inbox] {problem}", flush=True)

    def _dispatches(self) -> dict:
        self._take_boards()
        return lib_dispatches.build(self.oracfit_root, self.logs_dir, self.agy_queue)

    def _projects(self) -> dict[str, dict]:
        self._take_boards()
        return lib_projects.registry(self.logs_dir, lib_board.titles(self.logs_dir))

    def _handle_projects(self) -> None:
        projects, items = self._projects(), self._dispatches()["items"]
        boards = {name: lib_board.payload(self.logs_dir, name, items) for name in lib_board.names(self.logs_dir)}
        memory = lib_memory.read()
        self._json_response(200, {"ok": True, **lib_projects.overview(projects, items, boards, self._open_things()["things"], lib_memory.projects()),
                                  "memory": {k: memory[k] for k in ("on", "at", "error")}})

    def _handle_project_write(self) -> None:
        body = self._csrf_body()
        if body is None:
            return
        changes = body.get("set")
        try:
            project = lib_projects.write(self.logs_dir, str(body.get("id", "")), changes if isinstance(changes, dict) else {})
        except lib_projects.ProjectError as exc:
            self._json_response(400, {"ok": False, "error": str(exc)})
            return
        lib_dispatches.forget()
        self._json_response(200, {"ok": True, "project": project})

    def _handle_board_marks(self) -> None:
        """What was changed here and the file each board came from does not have yet (session-report --marks-to)."""
        self._json_response(200, {"ok": True, "boards": [lib_board.marks(self.logs_dir, name) for name in lib_board.names(self.logs_dir)]})

    def _handle_board_read(self, qs: dict[str, list[str]]) -> None:
        board = (qs.get("id") or [""])[0]
        try:
            items, alerts = self._dispatches()["items"], self._pace_alerts()
            payload = (lib_board.general(self.logs_dir, items, self._projects(), alerts) if board == lib_board.ALL
                       else lib_board.payload(self.logs_dir, board, items, alerts))
        except lib_board.BoardError as exc:
            self._json_response(404, {"ok": False, "error": str(exc)})
            return
        payload["dispatch_from_board"] = {
            "enabled": self.actions_enabled and self.agy_queue is not None,
            "machines": [m for m, _t, _a in lib_delegations.agy_queues(self.agy_queue)] if self.agy_queue else [],
            "executors": [{"id": e, "model": lib_delegations.QUEUE_EXECUTOR_MODELS.get(e, "")} for e in lib_agy_actions.EXECUTORS]}
        rev = lib_dispatches.revision(payload)
        if (qs.get("rev") or [""])[0] == rev:
            self._json_response(200, {"ok": True, "rev": rev, "unchanged": True})
            return
        self._json_response(200, {**payload, "rev": rev})

    _pace: dict = {"at": 0.0, "alerts": [], "reading": None}
    _pace_lock = threading.Lock()

    def _pace_alerts(self) -> list[dict]:
        """What each plan's pace asks for now (lib_pace_alerts). Reading every meter can take seconds
        (some ask a service, one walks a git history), so it happens in the background, at most twice a
        minute, and a page gets the last answer; only the very first one waits, and not for long."""
        state, lock = OracfitPanelHandler._pace, OracfitPanelHandler._pace_lock

        def read() -> None:
            alerts = state["alerts"]
            try:
                alerts = lib_pace_alerts.build(lib_quota_relay.build(self.logs_dir, self.agy_queue)["subscriptions"])
            except Exception as exc:  # noqa: BLE001 — a meter that fails must not take a page down
                print(f"pace alerts failed: {exc}", flush=True)
            with lock:
                state.update({"at": time.monotonic(), "alerts": alerts, "reading": None})

        with lock:
            first = not state["at"]
            if state["reading"] is None and (first or time.monotonic() - state["at"] > 30):
                state["reading"] = threading.Thread(target=read, name="pace-alerts", daemon=True)
                state["reading"].start()
            reading = state["reading"]
        if first and reading is not None:
            reading.join(1.5)
        return state["alerts"]

    def _open_things(self) -> dict:
        """Everything that waits for the owner, from every source (lib_archive.open_things)."""
        items = self._dispatches()["items"]
        bodies = lib_delegations.build(self.logs_dir, self.agy_queue, include_body=True)["items"]
        boards = [{"id": name, "cards": lib_board.deciding(self.logs_dir, name)} for name in lib_board.names(self.logs_dir)]
        gone = lib_archive.Archive(self.logs_dir)
        return lib_archive.open_things(
            items, lib_fronts.reply_rows(self.logs_dir, bodies, self.agy_queue),
            lib_media.build(self.logs_dir, self.agy_queue, items=bodies)["items"], lib_votes.payload(self.agy_queue, gone).get("rounds") or [],
            self._media_plans(), acao_lib.open_list(self._owner_actions_path()), boards, gone, projects=self._projects())

    def _handle_open_things(self) -> None:
        try:
            found = self._open_things()
        except Exception as exc:  # noqa: BLE001 — a wrong "nothing waits" is worse than a visible failure
            self._json_response(500, {"ok": False, "error": str(exc)})
            return
        entries = lib_archive.Archive(self.logs_dir).entries
        archived = sorted(({"key": k, **e} for k, e in entries.items()), key=lambda e: e["ts"], reverse=True)
        self._json_response(200, {"ok": True, **found, "archived": archived[:500], "archived_total": len(archived),
                                  "actions_enabled": self.actions_enabled})

    def _handle_archive(self) -> None:
        """Let things go, or bring them back. A task still in the queue would run anyway, so it also
        leaves the queue (its file moves to the discarded folder) when actions are on."""
        body = self._csrf_body()
        if body is None:
            return
        op, keys = str(body.get("op", "")), body.get("keys")
        notes: list[str] = []
        still_queued: list[str] = []  # left every list, but the queue may still run it
        try:
            if op == "archive" and isinstance(keys, list):
                things = {k: t for t in self._open_things()["things"] for k in t["keys"]}
                queued = {f"dispatch:{it['id']}": it for it in self._dispatches()["items"] if it["state"] == "queued" and it["source"] == "agy-ponte"}
                titles = {it_key: str((things.get(it_key) or {}).get("title") or "") for it_key in keys if isinstance(it_key, str)}
                for key in keys:
                    if isinstance(key, str) and not titles.get(key):
                        found = lib_dispatches.find(self.oracfit_root, self.logs_dir, self.agy_queue, key.removeprefix("dispatch:"))
                        titles[key] = found["title"] if found else key.split(":", 1)[-1]
                discarded = []
                for key in [k for k in keys if k in queued]:
                    if not self.actions_enabled:
                        still_queued.append(queued[key]["title"])
                        continue
                    try:
                        lib_agy_actions.run(self.agy_queue, queued[key]["id"], "discard")
                        discarded.append(key)
                    except (lib_agy_actions.ActionError, subprocess.TimeoutExpired) as exc:
                        still_queued.append(queued[key]["title"])
                        notes.append(str(exc))
                out = lib_archive.write(self.logs_dir, op, keys, titles, discarded)
            else:
                before = lib_archive.Archive(self.logs_dir).entries
                out = lib_archive.write(self.logs_dir, op, keys)
                for key in out["keys"]:
                    if (before.get(key) or {}).get("discarded") and self.agy_queue is not None:
                        try:
                            lib_agy_actions.undiscard(self.agy_queue, key.removeprefix("dispatch:"))
                        except (lib_agy_actions.ActionError, subprocess.TimeoutExpired) as exc:
                            notes.append(str(exc))
        except ValueError as exc:
            self._json_response(400, {"ok": False, "error": str(exc)})
            return
        lib_dispatches.forget()
        self._json_response(200, {**out, "notes": notes, "still_queued": still_queued})

    def _csrf_body(self) -> dict | None:
        """The JSON body of a write from the page, or None after answering why not."""
        if not self._csrf_ok():
            self._json_response(403, {"ok": False, "error": "CSRF check failed: reload the page"})
            return None
        return self._read_json_body()

    def _handle_board_write(self) -> None:
        body = self._csrf_body()
        if body is None:
            return
        changes = body.get("set")
        try:
            card = lib_board.apply(self.logs_dir, str(body.get("board", "")), str(body.get("op", "")), str(body.get("id", "")),
                                   changes if isinstance(changes, dict) else {}, str(body.get("dispatch", "")))
        except lib_board.BoardError as exc:
            self._json_response(400, {"ok": False, "error": str(exc)})
            return
        lib_dispatches.forget()
        self._json_response(200, {"ok": True, "card": card})

    def _handle_board_dispatch(self) -> None:
        """Hand a card to an agent: writes a queue task that carries the card's id."""
        if not self.actions_enabled or self.agy_queue is None:
            self._json_response(403, {"ok": False, "error": "actions are off on this panel "
                                      "(set ORACFIT_AGY_ACTIONS=1 in the service and restart it)"})
            return
        body = self._csrf_body()
        if body is None:
            return
        board, cid = str(body.get("board", "")), str(body.get("id", ""))
        try:
            data = lib_board.load(self.logs_dir, board)
            card = data["cards"].get(cid) if data else None
            if card is None:
                raise lib_board.BoardError("no such card")
            title = f"{card['num']} {card['title']}".strip()
            out = lib_agy_actions.create(self.agy_queue, str(body.get("machine", "")), title, str(body.get("text", "")),
                                         str(body.get("executor", "")), str(body.get("folder", "")), f"{board}/{cid}", body.get("park") is True)
            lib_board.apply(self.logs_dir, board, "link", cid, dispatch=out["id"])
        except (lib_board.BoardError, lib_agy_actions.ActionError) as exc:
            lib_agy_actions.record(self.logs_dir, {"action": "create", "card": f"{board}/{cid}"[:120], "ok": False, "error": str(exc)})
            self._json_response(400, {"ok": False, "error": str(exc)})
            return
        except subprocess.TimeoutExpired:
            self._json_response(504, {"ok": False, "error": "git took too long; try again"})
            return
        lib_agy_actions.record(self.logs_dir, {**out, "card": f"{board}/{cid}"})
        lib_dispatches.forget()
        self._json_response(200, out)

    def _handle_agent_session(self) -> None:
        """bin/session-report.py on another machine: only with the token in the Authorization header, so
        a page open in the owner's browser cannot post here with the cookie."""
        header = self.headers.get("Authorization", "")
        if self.auth_token is None or not header.startswith("Bearer "):
            self._json_response(403, {"ok": False, "error": "needs a panel with a token, sent as Authorization: Bearer"})
            return
        body = self._read_json_body(lib_sessions.REMOTE_BODY_MAX)
        if body is None:
            return
        try:
            if isinstance(body.get("quotas"), dict):
                out = lib_quota_relay.save(self.logs_dir, str(body.get("machine") or ""), body["quotas"])
            else:
                out = lib_sessions.save_remote(self.logs_dir, body)
        except ValueError as exc:
            self._json_response(400, {"ok": False, "error": str(exc)})
            return
        lib_dispatches.forget()
        self._json_response(200, out)

    def _handle_keys(self) -> None:
        """Set, remove or test a provider key. The value is never echoed, logged or audited."""
        supplied = self.headers.get("X-CSRF-Token", "")
        if not supplied or not secrets.compare_digest(supplied, self._csrf_token()) or not self._same_origin():
            self._json_response(403, {"ok": False, "error": "CSRF check failed: reload the page"})
            return
        body = self._read_json_body()
        if body is None:
            return
        action = str(body.get("action", ""))
        pid = str(body.get("provider", ""))
        try:
            if action == "set":
                out = lib_secrets.set_key(pid, str(body.get("value", "")))
            elif action == "delete":
                out = lib_secrets.delete_key(pid)
            elif action == "test":
                out = lib_secrets.test_key(pid)
            elif action == "add_plan":
                out = lib_secrets.add_plan(body.get("plan") if isinstance(body.get("plan"), dict) else {})
                pid = out.get("id", "")
            elif action == "remove_plan":
                out = lib_secrets.remove_plan(pid)
            else:
                raise ValueError("action must be set, delete, test, add_plan or remove_plan")
        except ValueError as exc:
            self._keys_audit(pid, action, False, str(exc))
            self._json_response(400, {"ok": False, "error": str(exc)})
            return
        except OSError as exc:
            self._keys_audit(pid, action, False, type(exc).__name__)
            self._json_response(500, {"ok": False, "error": f"could not write the secrets file ({type(exc).__name__})"})
            return
        self._keys_audit(pid, action, bool(out.get("ok")), out.get("result") or "")
        self._json_response(200, out)

    def _keys_audit(self, pid: str, action: str, ok: bool, result: str) -> None:
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "provider": pid[:60],
                 "action": action[:12], "ok": ok, "result": str(result)[:120]}
        try:
            with (self.logs_dir / "keys-audit.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except OSError:
            pass

    def _handle_live(self, qs: dict) -> None:
        did = (qs.get("id") or [""])[0]
        try:
            offset = int((qs.get("offset") or ["0"])[0])
        except ValueError:
            offset = 0
        m = lib_agy_actions.ID_RE.match(did)
        if not m or self.agy_queue is None:
            self._json_response(400, {"ok": False, "error": "live feed needs an Antigravity task id"})
            return
        machine, name = m.group(1), m.group(2)
        for mach, _tasks, answers in lib_delegations.agy_queues(self.agy_queue):
            if mach == machine:
                out = lib_delegations.read_live(lib_delegations.live_path(answers, name), offset)
                item = lib_delegations.get(self.logs_dir, did, self.agy_queue)
                out.update({"ok": True, "id": did, "state": item["state"] if item else None})
                self._json_response(200, out)
                return
        self._json_response(404, {"ok": False, "error": f"no queue for machine {machine!r}"})

    # ── llms.surf connector (MCP over Streamable HTTP, JSON answers) ─────────
    def _mcp_authorized(self, path: str) -> bool:
        """Cookie/Bearer like the rest of the panel, or the token as the last path segment
        (/mcp/<token>): claude.ai custom connectors take a URL and no static header."""
        if self.auth_token is None or self._authorized():
            return True
        supplied = path[len(MCP_PATH) + 1:] if path.startswith(MCP_PATH + "/") else ""
        return bool(supplied) and secrets.compare_digest(supplied, self.auth_token)

    def _mcp_dispatch(self, adapter: str, mode: str, spec: Path, task: str, model: str) -> dict:
        if not self.dispatch_enabled:
            return {"ok": False, "error": "dispatch is off (start the panel with --enable-dispatch)"}
        workdir = self._gui_workdir()
        if workdir is None:
            return {"ok": False, "error": f"logs-dir {self.logs_dir} is not <workdir>/.dispatch/logs"}
        if not MODE_ID_RE.match(mode):
            return {"ok": False, "error": f"invalid mode {mode!r}"}
        if not ADAPTER_RE.match(adapter) or not (self.oracfit_root / "adapters" / adapter / "env.sh").is_file():
            return {"ok": False, "error": f"no adapters/{adapter}/env.sh"}
        mode_yaml = workdir / "core" / "modes" / f"{mode}.yaml"
        if not mode_yaml.is_file() and not (self.oracfit_root / "core" / "modes" / f"{mode}.yaml").is_file():
            return {"ok": False, "error": f"mode {mode!r} does not exist"}
        if model and not MODEL_REF_RE.match(model):
            return {"ok": False, "error": f"invalid model {model!r}"}
        if not TASK_NAME_RE.match(task):
            return {"ok": False, "error": f"invalid task name {task!r}"}
        _status, payload = self._launch_dispatch(workdir, adapter, mode, spec, task, model)
        return payload

    def _handle_mcp(self, path: str) -> None:
        if not self._mcp_authorized(path):
            self._deny_json()
            return
        body = self._read_json_body(MCP_BODY_MAX)
        if body is None:
            return
        workdir = self._gui_workdir()
        server = lib_mcp.McpServer(
            self.logs_dir, self.agy_queue, root=self.oracfit_root,
            dispatch_fn=self._mcp_dispatch if self.dispatch_enabled else None,
            spec_dir=(workdir / ".dispatch" / "delegations") if workdir is not None else None,
        )
        answer = server.handle(body)
        if answer is None:  # notifications only
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = json.dumps(answer, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle_gui_corte(self) -> None:
        # /api/gui/corte — payload do bin/corte-review.py --json (read-only:
        # o apply é do publish-cut no CLI, AD-14). Corte vem do env
        # ORACFIT_CORTE_DIR (default do próprio corte-review). Teto: regra 12.
        raw_corte = os.environ.get("ORACFIT_CORTE_DIR") or str(Path.home() / "oracfit-public")
        corte_dir = Path(raw_corte).resolve()
        if not corte_dir.is_dir():
            # No public cut folder on this machine is a normal state, not an
            # error (the page explains it and teaches how to set one up).
            self._json_response(200, {
                "ok": True,
                "configured": False,
                "reason": f"public cut folder not found: {corte_dir}",
            })
            return
        cmd = ["python3", str(self.oracfit_root / "bin" / "corte-review.py"), "--json"]
        try:
            proc = subprocess.run(
                cmd, cwd=str(self.oracfit_root), timeout=120,
                capture_output=True, text=True,
            )
        except subprocess.TimeoutExpired:
            self._json_response(500, {"ok": False, "error": "corte-review estourou 120s"})
            return
        if proc.returncode != 0:
            detail = " ".join((proc.stderr.strip() or proc.stdout.strip()).splitlines()[-1:])
            self._json_response(500, {"ok": False, "exit": proc.returncode,
                                      "error": detail or f"corte-review saiu {proc.returncode}"})
            return
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError:
            self._json_response(500, {"ok": False, "error": "corte-review não devolveu JSON"})
            return
        self._json_response(200, payload)

    # ── fronts + media gallery: list, file (Range), review ─────────────────

    def _csrf_ok(self) -> bool:
        """X-CSRF-Token must match this session's token and the request must be same-origin."""
        supplied = self.headers.get("X-CSRF-Token", "")
        return bool(supplied) and secrets.compare_digest(supplied, self._csrf_token()) and self._same_origin()

    def _handle_gui_fronts(self) -> None:
        try:
            payload = lib_fronts.build(self.logs_dir, self.agy_queue)
        except Exception as exc:  # noqa: BLE001 — the page shows the error instead of an empty list
            self._json_response(500, {"ok": False, "error": str(exc)})
            return
        self._json_response(200, payload)

    def _media_listing(self) -> dict:
        """Every media file with its task, its fronts and its review state."""
        return lib_media.build(self.logs_dir, self.agy_queue, plans=self._media_plans())

    def _media_plans(self) -> list[dict]:
        """The plans of objetivos.yml, to say which front each file belongs to."""
        try:
            return lib_objectives.build(self.agy_queue, self.logs_dir).get("plans") or []
        except Exception:  # noqa: BLE001 — no readable plans: files show without a front
            return []

    def _handle_gui_media(self) -> None:
        try:
            payload = self._media_listing()
        except Exception as exc:  # noqa: BLE001
            self._json_response(500, {"ok": False, "error": str(exc)})
            return
        self._json_response(200, payload)

    def _handle_gui_media_file(self, qs: dict[str, list[str]], head_only: bool = False) -> None:
        """A media file from the allowed folders only. One `bytes=` range answers 206; a player that
        gives up on a range midway is not an error."""
        raw = (qs.get("path") or [""])[0]
        if not raw:
            self.send_error(400, "path is required")
            return
        verdict, target = lib_media.locate(raw, lib_media.media_roots(self.agy_queue))
        if verdict == "outside":
            self.send_error(403, "path is outside the media folders")
            return
        if verdict != "ok" or target is None:
            self.send_error(404, "no such media file")
            return
        self._send_media_file(target, head_only)

    def _send_media_file(self, target: Path, head_only: bool = False) -> None:
        """The file sender the gallery and the votes screen share: the caller already checked that
        the real path is inside an allowed folder. One `bytes=` range answers 206."""
        try:
            # the real path was checked above; O_NOFOLLOW keeps the last step of the open from
            # becoming a link to somewhere else between the check and the open
            fd = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except OSError:
            self.send_error(404, "no such media file")
            return
        with os.fdopen(fd, "rb") as source:
            size = os.fstat(source.fileno()).st_size
            rng = None if head_only else lib_media.parse_range(self.headers.get("Range"), size)
            if rng == "unsatisfiable":
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            start, end = 0, size - 1
            partial = rng is not None
            if partial:
                start, end = rng
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", lib_media.MEDIA_TYPES[target.suffix.lower()][1])
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("X-Content-Type-Options", "nosniff")
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if head_only:
                return
            try:
                source.seek(start)
                remaining = end - start + 1
                while remaining > 0:
                    chunk = source.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    # ── sounds (recorded by the owner, lib_sounds.py) ────────────────────────
    def _handle_gui_sounds_file(self, qs: dict[str, list[str]], head_only: bool = False) -> None:
        target = lib_sounds.locate((qs.get("id") or [""])[0], (qs.get("which") or [""])[0])
        if target is None or target.suffix.lower() not in lib_media.MEDIA_TYPES:
            self.send_error(404, "no such sound")
            return
        self._send_media_file(target, head_only)

    def _handle_sound_save(self, qs: dict[str, list[str]]) -> None:
        if not self._csrf_ok():
            self._json_response(403, {"ok": False, "error": "CSRF check failed: reload the page"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = 0
        if not 0 < length <= lib_sounds.MAX_BYTES:
            self.close_connection = True  # the body was not read: this connection cannot be reused
            self._json_response(413, {"ok": False, "error": "recording is empty or too big"})
            return
        data = self.rfile.read(length)
        try:
            out = lib_sounds.record((qs.get("id") or [""])[0], self.headers.get("Content-Type") or "", data)
        except lib_sounds.SoundError as exc:
            self._json_response(400, {"ok": False, "error": str(exc)})
            return
        except OSError as exc:
            self._json_response(500, {"ok": False, "error": f"could not save ({type(exc).__name__})"})
            return
        self._json_response(200, {"ok": True, **out})

    # ── votes ("Votar" screen, lib_votes.py) ─────────────────────────────────
    def _handle_gui_votes(self) -> None:
        try:
            payload = lib_votes.payload(self.agy_queue, lib_archive.Archive(self.logs_dir))
        except Exception as exc:  # noqa: BLE001 — the page shows the error instead of a blank screen
            self._json_response(500, {"ok": False, "error": str(exc)})
            return
        self._json_response(200, payload)

    def _handle_gui_votes_file(self, qs: dict[str, list[str]], head_only: bool = False) -> None:
        """The media of one option, reached by round+option id only — never a path the browser sent.
        The round file was checked when it loaded; the real path is checked again here, so a
        rodadas.json changed between the two moments still cannot leave the allowed folders."""
        round_id = (qs.get("round") or [""])[0]
        option_id = (qs.get("option") or [""])[0]
        verdict, target = lib_votes.locate_media(round_id, option_id, self.agy_queue)
        if verdict == "outside":
            self.send_error(403, "no media for this option inside the allowed folders")
            return
        if verdict != "ok" or target is None:
            self.send_error(404, "no media file for this option")
            return
        self._send_media_file(target, head_only)

    def _run_votes_hook(self) -> None:
        """ORACFIT_VOTES_HOOK, when set, runs in the background after every recorded vote: parsed
        with shlex, executed without a shell, capped at 60s. A failure never drops the vote — it
        only shows in the server log."""
        raw = os.environ.get(lib_votes.HOOK_ENV, "").strip()
        if not raw:
            return
        try:
            args = shlex.split(raw)
        except ValueError as exc:
            print(f"votes hook: could not parse {lib_votes.HOOK_ENV} ({exc})", flush=True)
            return
        if not args:
            return

        def run() -> None:
            try:
                proc = subprocess.run(args, timeout=60, capture_output=True, text=True)
                if proc.returncode != 0:
                    detail = " · ".join((proc.stderr.strip() or proc.stdout.strip())
                                        .splitlines()[-3:])
                    print(f"votes hook exited {proc.returncode}: {detail or 'no output'}", flush=True)
            except subprocess.TimeoutExpired:
                print("votes hook passed 60s and was stopped", flush=True)
            except OSError as exc:
                print(f"votes hook could not run ({exc})", flush=True)

        threading.Thread(target=run, name="votes-hook", daemon=True).start()

    def _handle_votes_save(self) -> None:
        """Record one vote: append-only line in votos.jsonl, then the export is regenerated."""
        if not self._csrf_ok():
            self._json_response(403, {"ok": False, "error": "CSRF check failed: reload the page"})
            return
        body = self._read_json_body()
        if body is None:
            return
        try:
            record = lib_votes.record_vote(self.agy_queue, body.get("round"), body.get("choice"),
                                           body.get("scores"), body.get("comment"))
        except lib_votes.VoteError as exc:
            self._json_response(400, {"ok": False, "error": str(exc)})
            return
        except OSError as exc:
            self._json_response(500, {"ok": False,
                                      "error": f"could not record the vote ({type(exc).__name__})"})
            return
        self._run_votes_hook()
        # the round again, now with the origin of each option: the blind part is over for it
        payload = lib_votes.payload(self.agy_queue, lib_archive.Archive(self.logs_dir))
        round_data = next((r for r in payload["rounds"] if r["id"] == record["rodada"]), None)
        self._json_response(200, {"ok": True, "ts": record["ts"], "round": round_data})

    def _handle_media_review(self) -> None:
        """approve | reject of one media file: one line in <logs>/media-reviews.jsonl, never a write
        in the queue. The sha256 is taken from the file at this moment, so the decision is bound to
        exactly the content the owner saw."""
        if not self._csrf_ok():
            self._json_response(403, {"ok": False, "error": "CSRF check failed: reload the page"})
            return
        body = self._read_json_body()
        if body is None:
            return
        decision = body.get("decision")
        note = body.get("note") if body.get("note") is not None else ""
        if decision not in lib_media.DECISIONS or not isinstance(note, str):
            self._json_response(400, {"ok": False,
                                      "error": "decision must be approve or reject; note must be text"})
            return
        verdict, target = lib_media.locate(body.get("path"), lib_media.media_roots(self.agy_queue))
        if verdict != "ok" or target is None:
            self._json_response(400, {"ok": False,
                                      "error": "path must be a media file inside the media folders"})
            return
        try:
            digest = lib_media.sha256_of(target)
            record = lib_media.append_review(self.logs_dir, target, digest, decision, note)
            listing = self._media_listing()
        except OSError as exc:
            self._json_response(500, {"ok": False,
                                      "error": f"could not record the decision ({type(exc).__name__})"})
            return
        item = next((m for m in listing["items"] if m["path"] == str(target)), None)
        self._json_response(200, {"ok": True, "record": record, "item": item, "counts": listing["counts"]})

    def _handle_ring_score(self, body: dict) -> None:
        if self.ring_target is None:
            self._json_response(404, {"ok": False, "error": "GUI subiu sem --ring-target"})
            return
        ring = str(body.get("ring", ""))
        real_raw = body.get("real")
        if not RING_ID_RE.match(ring):
            self._json_response(400, {"ok": False, "error": "ring inválido (esperado id tipo RING-1)"})
            return
        # N inteiro 0-10 — bool é int em Python, e float/str fora do padrão recusam
        if isinstance(real_raw, bool) or not REAL_SCORE_RE.match(str(real_raw)):
            self._json_response(400, {"ok": False, "error": f"real={real_raw!r} — nota é inteiro de 0 a 10"})
            return
        real = int(str(real_raw))
        try:
            data = extract_target_rings(self.ring_target)
        except FileNotFoundError as exc:
            self._json_response(404, {"ok": False, "error": str(exc)})
            return
        match = next((r for r in data["rings"] if r["ring"] == ring), None)
        if match is None:
            self._json_response(404, {"ok": False, "error": f"{ring} não tem close no run {data['run']}"})
            return
        if match.get("scored"):
            self._json_response(409, {"ok": False, "error": f"{ring} já tem nota real ({match.get('real')})"})
            return
        try:
            proc = subprocess.run(
                ["bash", str(RING_SCRIPT), "score", ring,
                 "--real", str(real), "--target", str(self.ring_target)],
                timeout=60, capture_output=True, text=True,
            )
        except subprocess.TimeoutExpired:
            self._json_response(500, {"ok": False, "error": "score estourou 60s"})
            return
        if proc.returncode != 0:
            # regra 8 da skill: causa + correção, nunca "exit N" seco
            detail = " · ".join(
                (proc.stderr.strip() or proc.stdout.strip()).splitlines()[-3:])
            if not detail:
                detail = (f"o runner saiu com exit {proc.returncode} sem mensagem — "
                          f"provável bug do runner; para ver de perto, rode no terminal: "
                          f"oracfit ring score {ring} --real {real} --target {self.ring_target}")
            self._json_response(500, {"ok": False, "exit": proc.returncode, "error": detail})
            return
        # reler o ledger: o delta que volta é o que foi GRAVADO, não um recálculo
        data = extract_target_rings(self.ring_target)
        scored = next((r for r in data["rings"] if r["ring"] == ring and r.get("scored")), None)
        if scored is None:
            self._json_response(500, {"ok": False, "error": "score rodou mas owner_score não apareceu no ledger"})
            return
        payload = {"ok": True, "ring": ring, "real": scored.get("real"),
                   "pred": scored.get("pred"), "delta": scored.get("delta"),
                   "to_score": data["to_score"]}
        # nota dada — o veredito do critic pode ser revelado junto com o delta
        critic = critic_verdict(self.ring_target, ring)
        if critic:
            payload["critic"] = critic
        self._json_response(200, payload)

    def _handle_ring_file(self, rel: str) -> None:
        """Arquivo estático RESTRITO ao ring/ do --ring-target (evidências da
        calibração: imagem de gate visual, render de terminal, nota). Traversal
        bloqueado por os.path.realpath dentro da raiz + whitelist de extensão."""
        if self.ring_target is None:
            self.send_error(404, "GUI subiu sem --ring-target")
            return
        rel = unquote(rel)
        root = os.path.realpath(str(self.ring_target / "ring"))
        full = os.path.realpath(os.path.join(root, rel))
        if not full.startswith(root + os.sep):
            self.send_error(403, "fora do ring/ do alvo")
            return
        ctype = RING_FILE_TYPES.get(os.path.splitext(full)[1].lower())
        if ctype is None:
            self.send_error(403, "tipo de arquivo não permitido")
            return
        if not os.path.isfile(full):
            self.send_error(404, "arquivo não existe")
            return
        try:
            with open(full, "rb") as f:
                data = f.read()
        except OSError:
            self.send_error(500, "falha ao ler o arquivo")
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path in ("/logout", "/logout/"):
            self._handle_logout()
            return
        if self.auth_token is not None:
            if parsed.path in ("/login", "/login/"):
                if self._authorized():  # already signed in: straight to the page asked for
                    self.send_response(303)
                    self.send_header("Location", safe_next(parse_qs(parsed.query).get("next", [""])[0]))
                    self.end_headers()
                    return
                self._login_page()
                return
            if not self._authorized():
                if parsed.path.startswith("/api/"):
                    self._deny_json()
                else:
                    self.send_response(303)
                    self.send_header("Location", login_location(parsed.path, parsed.query))
                    self.end_headers()
                return
        if parsed.path.startswith("/ring-file/"):
            self._handle_ring_file(parsed.path[len("/ring-file/"):])
            return
        if parsed.path in ("/runtime-config.json", "/runtime-config.json/"):
            body = self.runtime_config
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/api/runfiles":
            self._handle_runfiles(parse_qs(parsed.query))
            return
        if parsed.path == "/api/tail":
            self._handle_tail(parse_qs(parsed.query))
            return
        if parsed.path == "/api/usage":
            self._handle_usage()
            return
        if parsed.path == "/api/rings":
            self._handle_rings()
            return
        if parsed.path == "/api/gui/home":
            self._handle_gui_home()
            return
        if parsed.path == "/api/gui/steps":
            self._handle_gui_steps()
            return
        if parsed.path == "/api/gui/dispatches":
            self._handle_gui_dispatches()
            return
        if parsed.path == "/api/gui/delegations":
            self._json_response(200, self._dispatches())
            return
        if parsed.path.startswith("/api/gui/delegations/"):
            did = unquote(parsed.path[len("/api/gui/delegations/"):])
            if not lib_delegations.ID_RE.match(did):
                self._json_response(400, {"ok": False, "error": "invalid delegation id"})
                return
            item = lib_dispatches.detail(self.oracfit_root, self.logs_dir, self.agy_queue, did)
            if item is None:
                self._json_response(404, {"ok": False, "error": "delegation not found"})
                return
            rev = lib_dispatches.revision(item)
            if (parse_qs(parsed.query).get("rev") or [""])[0] == rev:
                self._json_response(200, {"ok": True, "rev": rev, "unchanged": True})
                return
            self._json_response(200, {"ok": True, "rev": rev, "item": item})
            return
        if parsed.path == "/api/gui/pace":
            self._json_response(200, {"ok": True, "alerts": self._pace_alerts()})
            return
        if parsed.path == "/api/gui/open":
            self._handle_open_things()
            return
        if parsed.path == "/api/gui/boards":
            projects = list(self._projects().values())  # first: it takes in the boards that wait in the queue
            self._json_response(200, {"ok": True, "boards": lib_board.listing(self.logs_dir), "projects": projects})
            return
        if parsed.path == "/api/gui/projects":
            self._handle_projects()
            return
        if parsed.path == "/api/gui/board/marks":
            self._handle_board_marks()
            return
        if parsed.path == "/api/gui/board":
            self._handle_board_read(parse_qs(parsed.query))
            return
        if parsed.path == "/api/gui/subscriptions":
            self._json_response(200, lib_quota_relay.build(self.logs_dir, self.agy_queue))
            return
        if parsed.path == "/api/gui/cockpit":
            self._handle_gui_cockpit()
            return
        if parsed.path == "/api/gui/waste":
            self._handle_gui_waste(parse_qs(parsed.query))
            return
        if parsed.path == "/api/gui/keys":
            self._json_response(200, lib_secrets.status())
            return
        if parsed.path == "/api/gui/keys/login-state":
            self._json_response(200, lib_secrets.login_states())
            return
        if parsed.path == "/api/gui/objectives":
            self._json_response(200, lib_objectives.build(self.agy_queue, self.logs_dir))
            return
        if parsed.path == "/api/gui/fronts":
            self._handle_gui_fronts()
            return
        if parsed.path == "/api/gui/media":
            self._handle_gui_media()
            return
        if parsed.path == "/api/gui/media/file":
            self._handle_gui_media_file(parse_qs(parsed.query))
            return
        if parsed.path == "/api/gui/sounds":
            self._json_response(200, lib_sounds.payload())
            return
        if parsed.path == "/api/gui/sounds/file":
            self._handle_gui_sounds_file(parse_qs(parsed.query))
            return
        if parsed.path == "/api/gui/votes":
            self._handle_gui_votes()
            return
        if parsed.path == "/api/gui/votes/file":
            self._handle_gui_votes_file(parse_qs(parsed.query))
            return
        if parsed.path == "/api/gui/live":
            self._handle_live(parse_qs(parsed.query))
            return
        if parsed.path == "/api/gui/csrf":
            self._json_response(200, {"ok": True, "token": self._csrf_token(),
                                      "actions_enabled": self.actions_enabled})
            return
        if parsed.path == "/api/gui/health":
            qs = parse_qs(parsed.query)
            force = (qs.get("refresh") or [""])[0] in ("1", "true", "yes")
            self._json_response(200, lib_health.check(self.oracfit_root, force=force))
            return
        if parsed.path == MCP_PATH or parsed.path.startswith(MCP_PATH + "/"):
            # Streamable HTTP: no server-initiated stream here; clients fall back to POST only.
            self.send_response(405)
            self.send_header("Allow", "POST")
            self.end_headers()
            return
        if parsed.path == "/api/gui/rings":
            self._handle_gui_rings()
            return
        if parsed.path == "/api/gui/incidents":
            self._handle_gui_incidents()
            return
        if parsed.path == "/api/gui/registry":
            self._handle_gui_registry()
            return
        if parsed.path == "/api/gui/corte":
            self._handle_gui_corte()
            return
        if parsed.path == "/api/gui/modes":
            self._handle_gui_modes()
            return
        if parsed.path == "/api/gui/freellmapi":
            self._handle_gui_freellmapi()
            return
        if parsed.path == "/api/gui/arena":
            self._handle_gui_arena_list()
            return
        if parsed.path == "/api/gui/arena/token":
            self._handle_gui_arena_token()
            return
        if parsed.path.startswith("/api/gui/arena/") and parsed.path.endswith("/atoms"):
            self._handle_gui_arena_atoms(unquote(parsed.path[len("/api/gui/arena/"):-len("/atoms")]))
            return
        if parsed.path.startswith("/api/gui/arena/"):
            self._handle_gui_arena_detail(unquote(parsed.path[len("/api/gui/arena/"):]))
            return
        super().do_GET()

    def do_HEAD(self) -> None:  # noqa: N802
        """HEAD goes through the same token check as GET. SimpleHTTPRequestHandler's own do_HEAD
        serves any file under the panel or /logs without it, which leaks what exists and its size."""
        parsed = urlparse(self.path)
        if self.auth_token is not None and parsed.path not in ("/login", "/login/") \
                and not self._authorized():
            self.send_response(401 if parsed.path.startswith(("/api/", "/logs", MCP_PATH)) else 303)
            if not parsed.path.startswith(("/api/", "/logs", MCP_PATH)):
                self.send_header("Location", login_location(parsed.path, parsed.query))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        parsed = urlparse(self.path)
        if parsed.path == "/api/gui/media/file":  # headers only: same token check, same path check
            self._handle_gui_media_file(parse_qs(parsed.query), head_only=True)
            return
        if parsed.path == "/api/gui/sounds/file":
            self._handle_gui_sounds_file(parse_qs(parsed.query), head_only=True)
            return
        if parsed.path == "/api/gui/votes/file":
            self._handle_gui_votes_file(parse_qs(parsed.query), head_only=True)
            return
        super().do_HEAD()

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == MCP_PATH or parsed.path.startswith(MCP_PATH + "/"):
            self._handle_mcp(parsed.path)
            return
        if parsed.path in ("/logout", "/logout/"):
            self._handle_logout()
            return
        if parsed.path == "/login" and self.auth_token is not None:
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype == "application/x-www-form-urlencoded":
                self._handle_login_form()
                return
            body = self._read_json_body()
            if body is None:
                return
            self._handle_login(body)
            return
        if self.auth_token is not None and not self._authorized():
            self._deny_json()
            return
        arena_parts = parsed.path.split("/")
        if len(arena_parts) == 6 and arena_parts[:4] == ["", "api", "gui", "arena"] \
                and arena_parts[5] in ARENA_WRITE_ACTIONS:
            self._handle_gui_arena_write(unquote(arena_parts[4]), arena_parts[5])
            return
        if parsed.path == "/api/gui/delegations/action":
            self._handle_delegation_action()
            return
        if parsed.path == "/api/gui/board":
            self._handle_board_write()
            return
        if parsed.path == "/api/gui/projects":
            self._handle_project_write()
            return
        if parsed.path == "/api/gui/archive":
            self._handle_archive()
            return
        if parsed.path == "/api/gui/board/dispatch":
            self._handle_board_dispatch()
            return
        if parsed.path == "/api/agent/session":
            self._handle_agent_session()
            return
        if parsed.path == "/api/gui/keys":
            self._handle_keys()
            return
        if parsed.path == "/api/gui/media/review":
            self._handle_media_review()
            return
        if parsed.path == "/api/gui/sounds":
            self._handle_sound_save(parse_qs(parsed.query))
            return
        if parsed.path == "/api/gui/votes":
            self._handle_votes_save()
            return
        if parsed.path not in ("/api/message", "/api/ring-score", "/api/dispatch",
                               "/api/gui/decide", "/api/gui/acao",
                               "/api/gui/ajuda"):
            self.send_error(404, "not found")
            return
        max_len = AJUDA_BODY_MAX if parsed.path == "/api/gui/ajuda" else JSON_BODY_MAX
        body = self._read_json_body(max_len)
        if body is None:
            return

        if parsed.path == "/api/gui/decide":
            self._handle_gui_decide(body)
            return
        if parsed.path == "/api/gui/acao":
            self._handle_gui_acao(body)
            return
        if parsed.path == "/api/gui/ajuda":
            self._handle_gui_ajuda(body)
            return
        if parsed.path == "/api/ring-score":
            self._handle_ring_score(body)
            return
        if parsed.path == "/api/dispatch":
            self._handle_dispatch(body)
            return

        run_id = str(body.get("run_id", ""))
        text = str(body.get("text", "")).strip()
        interrupt = bool(body.get("interrupt", False))

        if not RUN_ID_RE.match(run_id):
            self.send_error(400, "invalid run_id")
            return
        if not text:
            self.send_error(400, "empty text")
            return

        inbox_dir = self.logs_dir / "inbox"
        inbox_dir.mkdir(parents=True, exist_ok=True)
        inbox_file = inbox_dir / f"{run_id}.jsonl"
        entry = {"ts": time.time(), "text": text, "interrupt": interrupt}
        with inbox_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

        if interrupt:
            interrupt_file = inbox_dir / f"{run_id}.interrupt"
            interrupt_file.touch()

        body_out = json.dumps({"ok": True, "interrupt": interrupt}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body_out)))
        self.end_headers()
        self.wfile.write(body_out)

    def translate_path(self, path: str) -> str:  # type: ignore[override]
        parsed = urlparse(path)
        clean = parsed.path
        if clean.startswith("/logs"):
            rel = clean[len("/logs") :].lstrip("/")
            if not rel:
                # directory listing of logs — allow empty dir index via missing file
                return str(self.logs_dir)
            target = (self.logs_dir / rel).resolve()
            try:
                target.relative_to(self.logs_dir.resolve())
            except ValueError:
                return str(self.logs_dir / "__denied__")
            return str(target)
        rel = clean.lstrip("/") or "passos.html"
        if rel == "favicon.ico" and not (self.panel_dir / "favicon.ico").is_file():
            if (self.panel_dir / "favicon.svg").is_file():
                rel = "favicon.svg"
        target = (self.panel_dir / rel).resolve()
        try:
            target.relative_to(self.panel_dir.resolve())
        except ValueError:
            return str(self.panel_dir / "__denied__")
        return str(target)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        if getattr(self, "_renew_session", False) and self.auth_token is not None:
            self._renew_session = False
            self.send_header("Set-Cookie", self._session_cookie(make_session(self.auth_token),
                                                                AUTH_COOKIE_MAX_AGE))
        super().end_headers()

    def log_message(self, fmt: str, *args) -> None:
        line = fmt % args
        if self.auth_token:
            line = line.replace(self.auth_token, "<token>")
        sys.stderr.write("[oracfit-panel] " + line + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel-dir", required=True)
    ap.add_argument("--logs-dir", required=True)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--oracfit-root", default=str(BIN_DIR.parent),
                    help="raiz da instalação oracfit (ledger central, incidents, registry)")
    ap.add_argument("--ring-target", default=None,
                    help="alvo com ring/ para a página HITL de calibração")
    ap.add_argument("--auth-token", default=os.environ.get("ORACFIT_GUI_TOKEN"),
                    help="token de acesso (também via env ORACFIT_GUI_TOKEN); obrigatório se --bind fora do loopback")
    ap.add_argument("--enable-dispatch", action="store_true",
                    help="liga POST /api/dispatch (formulário de despacho da GUI)")
    ap.add_argument("--owner-actions", default=os.environ.get("ORACFIT_OWNER_ACTIONS"),
                    help="jsonl de ações do dono (senão env ORACFIT_OWNER_ACTIONS, "
                         "senão ~/.config/llms-surf/acoes-do-dono.jsonl)")
    ap.add_argument("--agy-queue", default=None,
                    help="Antigravity git queue shown in the Delegations list "
                         "(default: ORACFIT_AGY_QUEUE, else ~/agy-ponte if it exists)")
    args = ap.parse_args()

    token = args.auth_token or None
    if token is not None and len(token) < MIN_TOKEN_LEN:
        print(f"ERROR: --auth-token precisa de >= {MIN_TOKEN_LEN} caracteres", file=sys.stderr)
        return 3
    guard_err = enforce_bind_guard(args.bind, token)
    if guard_err:
        print(guard_err, file=sys.stderr)
        return 3

    panel = Path(args.panel_dir).resolve()
    logs = Path(args.logs_dir).resolve()
    if not panel.is_dir():
        print(f"ERROR: panel dir missing: {panel}", file=sys.stderr)
        return 3
    ring_target: Path | None = None
    if args.ring_target:
        ring_target = Path(args.ring_target).resolve()
        if not (ring_target / "ring" / "state.json").is_file():
            print(f"ERROR: {ring_target}/ring/state.json não existe — alvo sem 'oracfit ring init'",
                  file=sys.stderr)
            return 3

    logs.mkdir(parents=True, exist_ok=True)

    meta = {
        "product": "Oracfit",
        "credit": "Oracfit — Carlos Felipe",
        "logs_url": "/logs/events.jsonl",
        "logs_dir": str(logs),
        "observe_only": False,
        "hitl_v1": True,
        "message_endpoint": "/api/message",
        "gui": True,
        "ring_target": str(ring_target) if ring_target else None,
        "auth": token is not None,
        "dispatch_enabled": bool(args.enable_dispatch),
        "actions_enabled": OracfitPanelHandler.actions_enabled,
    }
    runtime = (json.dumps(meta, indent=2) + "\n").encode("utf-8")

    OracfitPanelHandler.panel_dir = panel
    OracfitPanelHandler.logs_dir = logs
    OracfitPanelHandler.runtime_config = runtime
    OracfitPanelHandler.directory = str(panel)
    OracfitPanelHandler.oracfit_root = Path(args.oracfit_root).resolve()
    OracfitPanelHandler.ring_target = ring_target
    OracfitPanelHandler.auth_token = token
    OracfitPanelHandler.dispatch_enabled = bool(args.enable_dispatch)
    OracfitPanelHandler.agy_queue = (Path(args.agy_queue).expanduser() if args.agy_queue
                                     else default_agy_queue())
    if args.owner_actions:
        OracfitPanelHandler.owner_actions = Path(args.owner_actions).expanduser()
    else:
        OracfitPanelHandler.owner_actions = acao_lib.resolve_path()

    httpd = ThreadingHTTPServer((args.bind, args.port), OracfitPanelHandler)
    real_port = httpd.server_address[1]  # --port 0 = porta efêmera real aqui
    print(f"Oracfit panel http://{args.bind}:{real_port}/", flush=True)
    print(f"logs -> {logs} via /logs/")
    if token is not None:
        print("auth: token ATIVO (login em /login · Bearer também aceito)")
    if args.enable_dispatch:
        print("dispatch: ATIVO (POST /api/dispatch habilitado)")
    print("Oracfit — Carlos Felipe")
    print("observe-only · Ctrl+C to stop")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
