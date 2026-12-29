#!/usr/bin/env python3
"""lib_mcp.py — the llms.surf connector: a minimal MCP server (Streamable HTTP, JSON responses).

Mounted by bin/oracfit-panel-server.py at POST /mcp, so the panel and the connector share one
address, one tunnel and one token. Every delegation made through it lands in the delegations
to-do list (bin/lib_delegations.py), which is what the panel's Delegations page shows.

Tools:
  delegate  start a REAL llms.surf dispatch on this machine (same path as the GUI form:
            oracfit daemon + bin/oracfit-dispatch-gui.sh). Only when the panel runs with
            --enable-dispatch; otherwise it answers with an error and starts nothing.
  track     open a to-do item for work an agent does elsewhere (e.g. a cloud chat).
  step      add a step or a reasoning note to an item; optionally change its state.
  finish    close an item as done or failed, with a summary.
  status    one item, or the whole list (counts + the newest items).
  events    the steps, calls and reasoning of one item.
  boards    the owner's Kanban boards; with an id, its cards (short form).
  card      one card: text, decision, dependencies and the dispatches that worked on it.
  card_update  change a card or create one, so what an agent decides shows on the board at once.

Protocol: JSON-RPC 2.0 over HTTP POST; methods initialize, notifications/initialized, ping,
tools/list, tools/call. No server-sent events: every answer is a single application/json body,
which the Streamable HTTP transport allows.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

import lib_board
import lib_delegations as dl
import lib_dispatches
import lib_sessions

PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": "llms-surf", "version": "0.1.0"}

_STR = {"type": "string"}
_CARD = {**_STR, "description": "Optional board card this work belongs to, as <board>/<card id>. Links the two in the panel."}
_CARD_TEXT = ("title", "detail", "note", "doer", "support", "status", "stage", "recommendation", "num")

TOOLS = [
    {
        "name": "delegate",
        "description": ("Start a real llms.surf dispatch on the owner's machine and track it in the "
                        "panel's to-do list. `spec` is the task in Markdown and MUST contain an "
                        "'## Oracle' section with the command that proves the work is done. Needs the "
                        "panel to run with --enable-dispatch."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {**_STR, "description": "Short title shown in the to-do list."},
                "spec": {**_STR, "description": "Task in Markdown, with an '## Oracle' section."},
                "adapter": {**_STR, "description": "Runner adapter, e.g. antigravity, opencode, claude-code."},
                "mode": {**_STR, "description": "llms.surf mode id (default: normal)."},
                "model": {**_STR, "description": "Optional model id from model-registry.json."},
                "card": _CARD,
            },
            "required": ["title", "spec", "adapter"],
        },
    },
    {
        "name": "track",
        "description": ("Open a to-do item in the panel for work you are doing yourself, elsewhere. "
                        "Returns the id to use with step and finish. Report as you go."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {**_STR, "description": "What the work is, in a few words."},
                "agent": {**_STR, "description": "Who does it, e.g. 'claude (cloud thread)'."},
                "model": {**_STR, "description": "Model name, if known."},
                "card": _CARD,
            },
            "required": ["title", "agent"],
        },
    },
    {
        "name": "step",
        "description": ("Add a step (what you did or are doing) or a reasoning note to an item. "
                        "Use kind='thinking' for reasoning. Optional state: queued, running, done, failed."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": _STR,
                "text": _STR,
                "kind": {"type": "string", "enum": ["step", "thinking"]},
                "state": {"type": "string", "enum": list(dl.STATES)},
            },
            "required": ["id", "text"],
        },
    },
    {
        "name": "finish",
        "description": "Close an item: ok=true marks it done, ok=false failed. Add a one-line summary.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": _STR, "ok": {"type": "boolean"}, "summary": _STR},
            "required": ["id", "ok"],
        },
    },
    {
        "name": "status",
        "description": "Without id: counts per state and the newest items. With id: that item.",
        "inputSchema": {"type": "object", "properties": {"id": _STR}},
    },
    {
        "name": "events",
        "description": "Steps and reasoning notes of one item, oldest first.",
        "inputSchema": {"type": "object", "properties": {"id": _STR, "limit": {"type": "integer"}},
                        "required": ["id"]},
    },
    {
        "name": "boards",
        "description": "Without id: the owner's Kanban boards. With id: the cards of that board, in column order, short form.",
        "inputSchema": {"type": "object", "properties": {"id": _STR, "status": {**_STR, "description": "Only this column."}}},
    },
    {
        "name": "card",
        "description": "One card with its text, the owner's decision, what it depends on and the dispatches linked to it.",
        "inputSchema": {"type": "object", "properties": {"board": _STR, "id": _STR}, "required": ["board", "id"]},
    },
    {
        "name": "card_update",
        "description": ("Change fields of a card, or create it with create=true. Put a question for the owner in "
                        "`recommendation`, with what you recommend: the card then asks for a decision. The owner's "
                        "decision field cannot be written from here."),
        "inputSchema": {
            "type": "object",
            "properties": {"board": _STR, "id": _STR, "create": {"type": "boolean"}, **{k: _STR for k in _CARD_TEXT},
                           "order": {"type": "number"}, "depends": {"type": "array", "items": _STR}},
            "required": ["board", "id"],
        },
    },
]


class ToolError(Exception):
    pass


class McpServer:
    """Stateless request handler. `dispatch_fn(adapter, mode, spec_path, task, model)` returns a
    dict like the panel's /api/dispatch answer, or None when dispatch is off."""

    def __init__(self, logs_dir: Path, agy_queue: Path | None = None,
                 dispatch_fn: Callable[..., dict] | None = None,
                 spec_dir: Path | None = None, root: Path | None = None) -> None:
        self.logs_dir = Path(logs_dir)
        self.root = Path(root) if root is not None else Path(__file__).resolve().parent.parent
        self.agy_queue = agy_queue
        self.dispatch_fn = dispatch_fn
        self.spec_dir = spec_dir

    # --- JSON-RPC -------------------------------------------------------------------------
    def handle(self, message) -> dict | list | None:
        if isinstance(message, list):
            answers = [a for a in (self._one(m) for m in message) if a is not None]
            return answers or None
        return self._one(message)

    def _one(self, msg) -> dict | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _error(None, -32600, "invalid request")
        mid = msg.get("id")
        method = msg.get("method")
        is_notification = "id" not in msg
        if is_notification:
            return None
        params = msg.get("params") or {}
        try:
            if method == "initialize":
                return _result(mid, {
                    "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                    "instructions": ("llms.surf connector. Every piece of work you do or delegate "
                                     "should appear in the owner's panel: call track when you start, "
                                     "step as you go (kind='thinking' for reasoning), finish at the end. Pass "
                                     "card=<board>/<card id> when the work is a card of a board."),
                })
            if method == "ping":
                return _result(mid, {})
            if method == "tools/list":
                return _result(mid, {"tools": TOOLS})
            if method == "tools/call":
                name = params.get("name")
                args = params.get("arguments") or {}
                try:
                    payload = self.call(name, args)
                except ToolError as exc:
                    return _result(mid, {"content": [{"type": "text", "text": str(exc)}],
                                         "isError": True})
                return _result(mid, {"content": [{"type": "text",
                                                  "text": json.dumps(payload, ensure_ascii=False)}],
                                     "structuredContent": payload, "isError": False})
            return _error(mid, -32601, f"method not found: {method}")
        except Exception as exc:  # noqa: BLE001 — one bad call must not take the panel down
            return _error(mid, -32603, f"internal error: {exc}")

    # --- tools ----------------------------------------------------------------------------
    def call(self, name: str, args: dict) -> dict:
        if name == "track":
            return dl.create(self.logs_dir, _req(args, "title"), _req(args, "agent"),
                             str(args.get("model", "")), source="mcp", state="running", card=self._card_of(args))
        if name == "step":
            did = self._known(_req(args, "id"))
            dl.add_step(self.logs_dir, did, _req(args, "text"), str(args.get("kind") or "step"))
            if args.get("state"):
                dl.set_state(self.logs_dir, did, str(args["state"]))
            return {"ok": True, "id": did}
        if name == "finish":
            did = self._known(_req(args, "id"))
            if not isinstance(args.get("ok"), bool):
                raise ToolError("ok must be true or false")
            dl.set_state(self.logs_dir, did, "done" if args["ok"] else "failed",
                         str(args.get("summary", "")))
            return {"ok": True, "id": did}
        if name == "status":
            if args.get("id"):
                return {"ok": True, "item": self._item(str(args["id"]))}
            data = lib_dispatches.build(self.root, self.logs_dir, self.agy_queue, fresh=True)
            slim = [{k: it.get(k) for k in ("id", "title", "agent", "model", "state", "updated_at",
                                            "summary", "card")} for it in data["items"][:20]]
            return {"ok": True, "counts": data["counts"], "items": slim, "sources": data["sources"]}
        if name == "events":
            item = self._item(_req(args, "id"))
            limit = args.get("limit", 50)
            if isinstance(limit, bool) or not isinstance(limit, int):
                limit = 50
            if limit < 0:
                raise ToolError("limit must be zero or more")
            merged = item["events"]
            return {"ok": True, "id": item["id"], "state": item["state"], "events": merged[-limit:] if limit else []}
        if name == "delegate":
            return self._delegate(args)
        if name in ("boards", "card", "card_update"):
            try:
                return self._board_call(name, args)
            except lib_board.BoardError as exc:
                raise ToolError(str(exc)) from exc
        raise ToolError(f"unknown tool: {name}")

    def _delegate(self, args: dict) -> dict:
        title = _req(args, "title")
        spec = _req(args, "spec")
        adapter = _req(args, "adapter")
        mode = str(args.get("mode") or "normal")
        model = str(args.get("model") or "")
        if self.dispatch_fn is None or self.spec_dir is None:
            raise ToolError("dispatch is off on this panel (start it with --enable-dispatch); "
                            "use track/step/finish to report work instead")
        if "## oracle" not in spec.lower():
            raise ToolError("spec needs an '## Oracle' section: the command that proves the work exists")
        created = dl.create(self.logs_dir, title, adapter, model, source="mcp", state="queued", card=self._card_of(args))
        did = created["id"]
        task = did.replace("d-", "dlg-", 1)
        spec_path = self.spec_dir / f"{task}.md"
        # the task name links the dispatch run back to this item (lib_delegations.merge_dispatch_events)
        dl.append(self.logs_dir, {"op": "link", "id": did, "task": task})
        try:
            self.spec_dir.mkdir(parents=True, exist_ok=True)
            spec_path.write_text(spec, encoding="utf-8")
            answer = self.dispatch_fn(adapter, mode, spec_path, task, model) or {}
        except Exception as exc:  # noqa: BLE001 — whatever broke, the item must not stay queued for ever
            answer = {"error": f"{type(exc).__name__}: {exc}"}
        if not answer.get("ok"):
            dl.set_state(self.logs_dir, did, "failed", f"dispatch did not start: {answer.get('error')}")
            raise ToolError(f"dispatch did not start: {answer.get('error')}")
        dl.add_step(self.logs_dir, did, f"dispatch started (adapter {adapter}, mode {mode})")
        return {"ok": True, "id": did, "task": task, "log": answer.get("log")}

    def _card_of(self, args: dict) -> dict | None:
        """The card named by `card`, checked: a link to a card that does not exist helps nobody."""
        raw = args.get("card")
        if not raw:
            return None
        ref = lib_sessions.card_ref(f"card: {raw}")
        data = lib_board.load(self.logs_dir, ref["board"]) if ref else None
        if not data or ref["id"] not in data["cards"]:
            raise ToolError(f"unknown card: {raw} (use <board>/<card id>; see the boards tool)")
        return ref

    def _board_call(self, name: str, args: dict) -> dict:
        if name == "boards" and not args.get("id"):
            return {"ok": True, "boards": lib_board.listing(self.logs_dir)}
        board = _req(args, "id" if name == "boards" else "board")
        if name == "card_update":
            changes = {k: args[k] for k in (*_CARD_TEXT, "order", "depends") if k in args}
            card = lib_board.apply(self.logs_dir, board, "create" if args.get("create") is True else "update", _req(args, "id"),
                                   changes, by="claude")
            lib_dispatches.forget()
            return {"ok": True, "card": card}
        items = lib_dispatches.build(self.root, self.logs_dir, self.agy_queue, fresh=True)["items"]
        data = lib_board.payload(self.logs_dir, board, items)
        if name == "card":
            card = next((c for c in data["cards"] if c["id"] == _req(args, "id")), None)
            if card is None:
                raise ToolError(f"unknown card: {args['id']}")
            return {"ok": True, "card": card}
        rank = {c[0]: i for i, c in enumerate(data["meta"]["columns"])}
        cards = sorted((c for c in data["cards"] if not args.get("status") or c["status"] == args["status"]),
                       key=lambda c: (rank.get(c["status"], 99), c["order"]))
        return {"ok": True, "board": board, "columns": data["meta"]["columns"], "stages": data["meta"]["stages"],
                "cards": [{**{k: c[k] for k in ("id", "num", "title", "status", "stage", "doer", "support", "depends", "alert")},
                           "needs_decision": lib_board.needs_decision(c), "dispatches": [d["id"] for d in c["dispatches"]]} for c in cards]}

    def _known(self, did: str) -> str:
        if not dl.ID_RE.match(did) or did.startswith("agy:"):
            raise ToolError(f"unknown id: {did}")
        if dl.get(self.logs_dir, did) is None:
            raise ToolError(f"unknown id: {did}")
        return did

    def _item(self, did: str) -> dict:
        lib_dispatches.forget()
        item = lib_dispatches.detail(self.root, self.logs_dir, self.agy_queue, did)
        if item is None:
            raise ToolError(f"unknown id: {did}")
        return item


def _req(args: dict, key: str) -> str:
    val = args.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ToolError(f"{key} is required")
    return val


def _result(mid, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _error(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}
