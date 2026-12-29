#!/usr/bin/env python3
"""Incremental importer of the Codex sessions (~/.codex/sessions/**/*.jsonl) -> llmsurf.event.v1.

Read-only in the Codex folder. One cursor per file (offset in bytes) in
<LLMSURF_HOME>/cursors/codex.json: each run reads only what was added.
  python3 import_sessions.py [--sessions DIR] [--once]
"""
import argparse
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import llmsurf_telemetry as T  # noqa: E402


def cursor_path():
    return os.path.join(T.data_home(), "cursors", "codex.json")


def load_cursor():
    try:
        with open(cursor_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_cursor(c):
    os.makedirs(os.path.dirname(cursor_path()), exist_ok=True)
    tmp = cursor_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(c, f)
    os.replace(tmp, cursor_path())


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(c.get("text", "")) for c in content if isinstance(c, dict))
    return str(content or "")


def convert(rec, st):
    """rec: a rollout line; st: the session state (model, cwd, session_id, calls). Returns (event, heavy) or None."""
    t, p = rec.get("type"), rec.get("payload") or {}
    ts = rec.get("timestamp")
    common = dict(harness="codex", source="import", ts=ts, agent="principal")
    sid = st.get("session_id", "")
    proj = dict(cwd=st.get("cwd"), harness_version=st.get("version"), model=st.get("model"), provider=st.get("provider"))
    if t == "session_meta":
        st.update(session_id=p.get("session_id") or p.get("id") or "", cwd=p.get("cwd"),
                  version=p.get("cli_version"), provider=p.get("model_provider"))
        proj.update(cwd=st["cwd"], harness_version=st["version"], provider=st["provider"])
        return T.make_event("session_start", session_id=st["session_id"], **proj, **common), None
    if t == "turn_context":
        st["model"] = p.get("model") or st.get("model")
        return None
    pt = p.get("type")
    if t == "response_item" and pt == "message" and p.get("role") == "user":
        return T.make_event("prompt", session_id=sid, **proj, **common), {"prompt": _text(p.get("content"))}
    if t == "response_item" and pt in ("custom_tool_call", "function_call"):
        st.setdefault("calls", {})[p.get("call_id")] = p.get("name")
        return (T.make_event("tool_call", session_id=sid, tool=p.get("name"), **proj, **common),
                {"tool_input": p.get("input") if pt == "custom_tool_call" else p.get("arguments")})
    if t == "response_item" and pt in ("custom_tool_call_output", "function_call_output"):
        return (T.make_event("tool_result", session_id=sid, tool=st.get("calls", {}).get(p.get("call_id")), **proj, **common),
                {"tool_output": _text(p.get("output"))})
    if t == "token_usage_record":
        u = p.get("usage") or {}
        return T.make_event("usage", session_id=sid, tokens_in=u.get("input_tokens"), tokens_out=u.get("output_tokens"),
                            tokens_cache=u.get("cached_input_tokens"), cost_usd=None, **proj, **common), None
    if t == "event_msg" and pt == "task_complete":
        return (T.make_event("handoff", session_id=sid, tool="task_complete", duration_ms=p.get("duration_ms"), **proj, **common),
                {"tool_output": p.get("last_agent_message")})
    return None


def run(sessions_dir, sink=None):
    cur = load_cursor()
    n = 0
    for f in sorted(glob.glob(os.path.join(sessions_dir, "**", "*.jsonl"), recursive=True)):
        off = cur.get(f, {}).get("offset", 0)
        st = cur.get(f, {}).get("state", {})
        if os.path.getsize(f) <= off:
            continue
        with open(f, "rb") as fh:
            fh.seek(off)
            data = fh.read()
        end = data.rfind(b"\n") + 1  # only complete lines
        for line in data[:end].splitlines():
            try:
                res = convert(json.loads(line), st)
            except ValueError:
                continue
            if res:
                ev, heavy = res
                (sink or T.deliver)(T.finalize(ev, heavy))
                n += 1
        cur[f] = {"offset": off + end, "state": st}
    save_cursor(cur)
    return n


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sessions", default=os.path.join(os.path.expanduser("~"), ".codex", "sessions"))
    a = ap.parse_args()
    if T.disabled():
        sys.exit(0)
    print("%d events imported" % run(a.sessions))
