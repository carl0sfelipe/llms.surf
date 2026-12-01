#!/usr/bin/env python3
"""lib_freellmapi.py — client for a local FreeLLMAPI gateway (github.com/tashfeenahmed/freellmapi).

FreeLLMAPI pools free provider tiers behind one OpenAI-compatible endpoint.
llms.surf uses it as the executor for blind battles. Rules this client enforces:

  - loopback only: the base URL must resolve to 127.0.0.1 / ::1 / localhost.
    Provider traffic is the gateway's job; this client never talks to the internet.
  - the gateway key is read from a FILE (default ~/.config/llms.surf/freellmapi.key,
    override the path with FREELLMAPI_KEY_FILE). Never from an env value
    (incident E5: inherited env credentials silently became the paid default).
  - pinned models only: the response header X-Routed-Via names the model that
    actually answered. A reply from a different model is flagged `rerouted`, so a
    battle never credits model A with model B's answer.
  - provider gate (law L5): callers check the free-provider allowlist first;
    `freellmapi` must be added there by a human.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_BASE_URL = "http://127.0.0.1:3001"
DEFAULT_KEY_FILE = Path.home() / ".config" / "llms.surf" / "freellmapi.key"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
PROVIDER_NAME = "freellmapi"
ROUTED_HEADER = "X-Routed-Via"


class GatewayError(RuntimeError):
    """Typed gateway failure: bad config, refused host, HTTP or parse error."""


@dataclass(frozen=True)
class ChatResult:
    model: str
    text: str
    routed_via: str
    latency_ms: int
    rerouted: bool


def require_loopback(base_url: str) -> str:
    host = urllib.parse.urlparse(base_url).hostname or ""
    if host not in LOOPBACK_HOSTS:
        raise GatewayError(f"refusing non-loopback gateway host: {host or '<none>'}")
    return base_url.rstrip("/")


def read_key(path: str | Path | None = None) -> str:
    key_path = Path(path or os.environ.get("FREELLMAPI_KEY_FILE") or DEFAULT_KEY_FILE)
    if not key_path.is_file():
        raise GatewayError(f"gateway key file not found: {key_path.name}")
    key = key_path.read_text(encoding="utf-8").strip()
    if not key:
        raise GatewayError("gateway key file is empty")
    return key


def provider_allowed(allowlist_path: str | Path) -> bool:
    try:
        data = json.loads(Path(allowlist_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return PROVIDER_NAME in (data.get("providers") or [])


class Gateway:
    def __init__(self, base_url: str = DEFAULT_BASE_URL, key: str = "", timeout_s: float = 120.0) -> None:
        self.base_url = require_loopback(base_url)
        self.key = key
        self.timeout_s = timeout_s

    def _request(self, path: str, body: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, str]]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, method="POST" if body else "GET")
        req.add_header("Authorization", f"Bearer {self.key}")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                headers = {k: v for k, v in resp.headers.items()}
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise GatewayError(f"HTTP {exc.code} on {path}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GatewayError(f"gateway unreachable on {path}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise GatewayError(f"invalid JSON on {path}") from exc
        if not isinstance(payload, dict):
            raise GatewayError(f"unexpected payload on {path}")
        return payload, headers

    def ping(self) -> bool:
        """Unauthenticated health probe (GET /api/ping). Never raises."""
        try:
            with urllib.request.urlopen(self.base_url + "/api/ping", timeout=min(self.timeout_s, 3.0)) as resp:
                return 200 <= resp.status < 300
        except (urllib.error.URLError, TimeoutError, OSError):
            return False

    def catalog(self) -> list[dict[str, str]]:
        """Every catalog model with its execution_status (ready | needsKey | exhausted)."""
        payload, _ = self._request("/v1/models")
        rows = []
        for entry in payload.get("data", []):
            if isinstance(entry, dict) and entry.get("id"):
                rows.append({"id": str(entry["id"]), "status": str(entry.get("execution_status", "ready"))})
        return sorted(rows, key=lambda row: (row["status"], row["id"]))

    def ready_models(self) -> list[str]:
        payload, _ = self._request("/v1/models?available=true")
        models = []
        for entry in payload.get("data", []):
            if not isinstance(entry, dict) or not entry.get("id"):
                continue
            if entry.get("execution_status", "ready") == "ready":
                models.append(str(entry["id"]))
        return sorted(set(models))

    def chat(self, model: str, messages: list[dict[str, str]]) -> ChatResult:
        started = time.monotonic()
        payload, headers = self._request("/v1/chat/completions", {"model": model, "messages": messages})
        latency_ms = int((time.monotonic() - started) * 1000)
        try:
            text = str(payload["choices"][0]["message"]["content"] or "")
        except (KeyError, IndexError, TypeError) as exc:
            raise GatewayError("response has no choices[0].message.content") from exc
        routed = next((v for k, v in headers.items() if k.lower() == ROUTED_HEADER.lower()), "")
        rerouted = bool(routed) and routed != model and not routed.endswith("/" + model)
        return ChatResult(model=model, text=text, routed_via=routed, latency_ms=latency_ms, rerouted=rerouted)


def key_file_path() -> Path:
    return Path(os.environ.get("FREELLMAPI_KEY_FILE") or DEFAULT_KEY_FILE)


def gateway_status(base_url: str, allowlist_path: str | Path) -> dict[str, Any]:
    """Read-only status for the panel. Never returns key material, only whether the file exists."""
    status: dict[str, Any] = {
        "base_url": base_url, "reachable": False, "key_file": False, "key_file_mode_ok": False,
        "allowlisted": provider_allowed(allowlist_path), "counts": {}, "models": [], "error": "",
    }
    try:
        gateway = Gateway(base_url, "")
    except GatewayError as exc:
        status["error"] = str(exc)
        return status
    status["reachable"] = gateway.ping()
    key_path = key_file_path()
    status["key_file"] = key_path.is_file()
    if status["key_file"]:
        status["key_file_mode_ok"] = (key_path.stat().st_mode & 0o077) == 0
    if not (status["reachable"] and status["key_file"]):
        return status
    try:
        gateway.key = read_key(key_path)
        models = gateway.catalog()
    except GatewayError as exc:
        status["error"] = str(exc)
        return status
    status["models"] = models
    for row in models:
        status["counts"][row["status"]] = status["counts"].get(row["status"], 0) + 1
    return status


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] not in ("models",):
        print("Usage: lib_freellmapi.py models [--base-url URL]", file=sys.stderr)
        return 3
    base_url = argv[argv.index("--base-url") + 1] if "--base-url" in argv else DEFAULT_BASE_URL
    try:
        gateway = Gateway(base_url, read_key())
        print(json.dumps({"event": "freellmapi_models", "ready": gateway.ready_models()}))
    except GatewayError as exc:
        print(json.dumps({"event": "freellmapi_error", "error": str(exc)}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
