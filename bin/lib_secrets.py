#!/usr/bin/env python3
"""lib_secrets.py — provider API keys set from the panel, stored outside every repository.

File: ORACFIT_SECRETS_FILE, else ~/.config/llms-surf/secrets.env — KEY=value lines, mode 0600, in
a 0700 directory, written atomically. The queue runner and the adapters read the same file.

What never happens here: a key value is never returned, logged, put in an error message or
written anywhere but that file. Callers get only "configured", the last 4 characters and when it
was saved. The connection test sends the key to the provider's own HTTPS endpoint and returns
only the HTTP status (or the CLI's exit code), never the response body.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

PROVIDERS_FILE = Path(__file__).resolve().parent.parent / "data" / "providers.json"
VALUE_RE = re.compile(r"^[\x21-\x7e]{8,512}$")  # printable ASCII, no spaces or newlines
ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
TEST_TIMEOUT_S = 15


def secrets_path() -> Path:
    env = os.environ.get("ORACFIT_SECRETS_FILE")
    return Path(env).expanduser() if env else Path.home() / ".config" / "llms-surf" / "secrets.env"


def builtin_providers() -> list[dict]:
    path = Path(os.environ.get("ORACFIT_PROVIDERS_FILE") or PROVIDERS_FILE)
    doc = json.loads(path.read_text(encoding="utf-8"))
    return [p for p in doc.get("providers", []) if isinstance(p, dict) and p.get("id")]


def providers() -> list[dict]:
    """Built-in providers plus the plans the owner added in the panel."""
    return builtin_providers() + custom_plans()


# ── plans the owner adds in the panel ───────────────────────────────────────
# Stored next to the secrets file (plans.json, 0600). A custom plan never carries a command:
# a command typed in a web form would run on this machine, so a custom plan's only test is an
# HTTPS address that receives the key as a Bearer token.
PLAN_KINDS = ("api_key", "login")
CUSTOM_ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,58}_(API_KEY|KEY|TOKEN)$")
TEXT_LIMITS = {"label": 60, "limit": 120, "renews": 60, "login_steps": 240, "note": 240}


def plans_path() -> Path:
    return secrets_path().parent / "plans.json"


def custom_plans() -> list[dict]:
    try:
        doc = json.loads(plans_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for p in doc.get("plans", []) if isinstance(doc, dict) else []:
        if isinstance(p, dict) and str(p.get("id", "")).startswith("custom-"):
            p = {k: v for k, v in p.items() if k in ("id", "label", "kind", "env", "test_url", "limit",
                                                    "renews", "login_steps", "note", "created_at")}
            p["custom"] = True
            out.append(p)
    return out


def _clean_text(value, field: str) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > TEXT_LIMITS[field]:
        raise ValueError(f"{field} is too long (max {TEXT_LIMITS[field]} characters)")
    if any(ord(c) < 32 for c in text):
        raise ValueError(f"{field} has control characters")
    return text


def _slug(label: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
    return (s or "plano")[:40]


def _save_plans(plans: list[dict]) -> None:
    keep = [{k: v for k, v in p.items() if k != "custom"} for p in plans]
    path = plans_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".plans-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"plans": keep}, fh, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def add_plan(fields: dict) -> dict:
    label = _clean_text(fields.get("label"), "label")
    if not label:
        raise ValueError("the plan needs a name")
    kind = str(fields.get("kind") or "api_key")
    if kind not in PLAN_KINDS:
        raise ValueError("kind must be api_key or login")
    plan = {"label": label, "kind": kind,
            "limit": _clean_text(fields.get("limit"), "limit"),
            "renews": _clean_text(fields.get("renews"), "renews"),
            "note": _clean_text(fields.get("note"), "note"),
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if kind == "api_key":
        env = str(fields.get("env") or "").strip().upper()
        if not CUSTOM_ENV_RE.match(env):
            raise ValueError("the variable name must be like ACME_API_KEY (capitals, ending in _API_KEY, _KEY or _TOKEN)")
        if any(p.get("env") == env for p in providers()):
            raise ValueError("another plan already uses this variable")
        plan["env"] = env
        url = str(fields.get("test_url") or "").strip()
        if url:
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password \
                    or len(url) > 300 or any(c.isspace() for c in url):
                raise ValueError("the test address must be a plain https address")
            plan["test_url"] = url
    else:
        plan["login_steps"] = _clean_text(fields.get("login_steps"), "login_steps")
    plans = custom_plans()
    base = "custom-" + _slug(label)
    pid, n = base, 2
    taken = {p["id"] for p in providers()}
    while pid in taken:
        pid, n = f"{base}-{n}", n + 1
    plan = {"id": pid, **{k: v for k, v in plan.items() if v != ""}}
    plans.append(plan)
    _save_plans(plans)
    return {"ok": True, "id": pid}


def remove_plan(pid: str) -> dict:
    plans = custom_plans()
    target = next((p for p in plans if p["id"] == pid), None)
    if target is None:
        raise ValueError("only a plan added in the panel can be removed")
    if target.get("env"):
        path = secrets_path()
        with _locked(path):
            values = _read(path)
            if values.pop(target["env"], None) is not None:
                _write(path, values, HEADER)
    _save_plans([p for p in plans if p["id"] != pid])
    return {"ok": True, "id": pid, "removed": True}


# ── login state of providers that sign in through their own program ─────────
LOGIN_CACHE_S = 60
_login_cache: dict[str, tuple[float, str]] = {}


def _login_state(p: dict) -> str:
    cmd = [str(x) for x in p.get("status_cmd") or []]
    if not cmd:
        return "unknown"
    hit = _login_cache.get(p["id"])
    if hit and time.monotonic() - hit[0] < LOGIN_CACHE_S:
        return hit[1]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=TEST_TIMEOUT_S, env=dict(os.environ))
        state = "logged" if proc.returncode == 0 else "not_logged"
    except FileNotFoundError:
        state = "cli_missing"
    except subprocess.TimeoutExpired:
        state = "timeout"
    _login_cache[p["id"]] = (time.monotonic(), state)
    return state


def login_states() -> dict:
    """{provider id: logged | not_logged | cli_missing | timeout} for providers with a status check.
    Exit codes only; nothing the programs print is kept."""
    return {"ok": True, "states": {p["id"]: _login_state(p) for p in builtin_providers() if p.get("status_cmd")}}


def provider(pid: str) -> dict | None:
    return next((p for p in providers() if p["id"] == pid), None)


def _read(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return out  # any other failure must reach the caller: saving over it would erase every key
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        out[k.strip()] = v.strip()
    return out


@contextlib.contextmanager
def _locked(path: Path):
    """One writer at a time, across threads and processes: read, change and write are one step."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path.with_name(path.name + ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to another address: the 3xx itself is the answer."""

    def redirect_request(self, *args, **kwargs):
        return None


def _meta_path(path: Path) -> Path:
    return path.with_name(path.name + ".meta.json")


def _write(path: Path, values: dict[str, str], header: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    lines = [header] + [f"{k}={v}" for k, v in values.items()]
    fd, tmp = tempfile.mkstemp(prefix=".secrets-", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.chmod(path, 0o600)


HEADER = "# Provider keys for llms.surf. Owner only (chmod 600). Never commit. Set from the panel."


def status() -> dict:
    path = secrets_path()
    values = _read(path)
    meta = {}
    try:
        meta = json.loads(_meta_path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    mode = None
    try:
        mode = oct(path.stat().st_mode & 0o777)
    except OSError:
        pass
    rows = []
    for p in providers():
        env = p.get("env")
        val = values.get(env, "") if env else ""
        rows.append({
            "id": p["id"], "label": p.get("label", p["id"]), "env": env,
            "kind": p.get("kind", "api_key"), "note": p.get("note", ""),
            "configured": bool(val),
            "last4": ("…" + val[-4:]) if len(val) >= 12 else ("…" if val else ""),
            "saved_at": meta.get(env or "", {}).get("saved_at") if env else None,
            "testable": bool(p.get("test_url") or p.get("test_cmd") or p.get("login_cmd") or p.get("status_cmd")),
            "login_check": bool(p.get("login_cmd")),
            "status_check": bool(p.get("status_cmd")),
            "custom": bool(p.get("custom")),
            "limit": p.get("limit", ""), "renews": p.get("renews", ""),
            "login_steps": p.get("login_steps", ""),
        })
    return {"ok": True, "file": str(path), "file_mode": mode, "providers": rows}


def set_key(pid: str, value: str) -> dict:
    p = provider(pid)
    if p is None or not p.get("env") or not ENV_RE.match(p["env"]):
        raise ValueError("this provider takes no key here")
    value = (value or "").strip()
    if not VALUE_RE.match(value):
        raise ValueError("the key must be 8 to 512 printable characters, without spaces")
    path = secrets_path()
    with _locked(path):
        values = _read(path)
        values[p["env"]] = value
        _write(path, values, HEADER)
        meta_path = _meta_path(path)
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        meta[p["env"]] = {"saved_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
        os.chmod(meta_path, 0o600)
    return {"ok": True, "id": pid, "configured": True}


def delete_key(pid: str) -> dict:
    p = provider(pid)
    if p is None or not p.get("env"):
        raise ValueError("this provider takes no key here")
    path = secrets_path()
    with _locked(path):
        values = _read(path)
        if values.pop(p["env"], None) is not None:
            _write(path, values, HEADER)
    return {"ok": True, "id": pid, "configured": False}


def test_key(pid: str) -> dict:
    """Try the stored key against the provider. Returns ok/status only — never the body or key."""
    p = provider(pid)
    if p is None:
        raise ValueError("unknown provider")
    started = time.monotonic()
    has_key = bool(p.get("env") and _read(secrets_path()).get(p["env"]))
    if (p.get("login_cmd") or p.get("status_cmd")) and not has_key:
        # No key pasted here: check the provider's own CLI login instead (exit code only).
        cmd = [str(x) for x in (p.get("login_cmd") or p["status_cmd"])]
        _login_cache.pop(pid, None)
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=TEST_TIMEOUT_S, env=dict(os.environ))
        except FileNotFoundError:
            return {"ok": False, "id": pid, "result": "cli_missing", "detail": f"{cmd[0]} not installed"}
        except subprocess.TimeoutExpired:
            return {"ok": False, "id": pid, "result": "timeout"}
        return {"ok": proc.returncode == 0, "id": pid,
                "result": "login_ok" if proc.returncode == 0 else "login_missing",
                "exit": proc.returncode, "ms": int((time.monotonic() - started) * 1000)}
    if p.get("test_cmd"):
        cmd = [str(x) for x in p["test_cmd"]]
        env = dict(os.environ)
        if p.get("env"):
            val = _read(secrets_path()).get(p["env"])
            if val:
                env[p["env"]] = val
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=TEST_TIMEOUT_S, env=env)
        except FileNotFoundError:
            return {"ok": False, "id": pid, "result": "cli_missing", "detail": f"{cmd[0]} not installed"}
        except subprocess.TimeoutExpired:
            return {"ok": False, "id": pid, "result": "timeout"}
        return {"ok": proc.returncode == 0, "id": pid, "result": "cli_exit", "exit": proc.returncode,
                "ms": int((time.monotonic() - started) * 1000)}
    url = p.get("test_url")
    if not url or not url.startswith("https://"):
        return {"ok": False, "id": pid, "result": "no_test", "detail": "no test address for this provider"}
    val = _read(secrets_path()).get(p.get("env") or "", "")
    if not val:
        return {"ok": False, "id": pid, "result": "no_key"}
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {val}",
                                               "User-Agent": "llms-surf-panel"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=TEST_TIMEOUT_S) as resp:
            code = resp.status
    except urllib.error.HTTPError as exc:
        code = exc.code
    except (urllib.error.URLError, OSError) as exc:
        return {"ok": False, "id": pid, "result": "network", "detail": type(exc).__name__}
    result = "accepted" if 200 <= code < 300 else ("rejected" if code in (401, 403) else "unclear")
    return {"ok": result == "accepted", "id": pid, "result": result, "http": code,
            "ms": int((time.monotonic() - started) * 1000)}
