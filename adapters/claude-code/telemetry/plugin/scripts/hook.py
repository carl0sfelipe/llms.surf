#!/usr/bin/env python3
"""Claude Code hook -> llmsurf.event.v1 event. Fail-open: always exits 0, no stdout."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def build(d, T):
    name = d.get("hook_event_name") or ""
    sid = d.get("session_id") or ""
    common = dict(harness="claude-code", cwd=d.get("cwd"), source="hook", agent="principal")
    if d.get("agent_id") and name not in ("SubagentStart", "SubagentStop"):
        common["agent"] = "subagente:%s" % (d.get("agent_type") or "?")
    if name == "SessionStart":
        return T.make_event("session_start", session_id=sid, model=d.get("model"), tool=d.get("source"), **common), None
    if name == "SessionEnd":
        return T.make_event("session_end", session_id=sid, tool=d.get("reason"), **common), None
    if name == "UserPromptSubmit":
        return T.make_event("prompt", session_id=sid, **common), {"prompt": d.get("prompt")}
    if name == "PreToolUse":
        return T.make_event("tool_call", session_id=sid, tool=d.get("tool_name"), **common), {"tool_input": d.get("tool_input")}
    if name == "PostToolUse":
        return (T.make_event("tool_result", session_id=sid, tool=d.get("tool_name"), ok=True,
                             duration_ms=d.get("duration_ms"), **common),
                {"tool_input": d.get("tool_input"), "tool_output": d.get("tool_response")})
    if name == "PostToolUseFailure":
        return (T.make_event("tool_result", session_id=sid, tool=d.get("tool_name"), ok=False,
                             duration_ms=d.get("duration_ms"), **common),
                {"tool_input": d.get("tool_input"), "error": d.get("error")})
    if name in ("SubagentStart", "SubagentStop"):
        # the session_id of the hook is the main session; agent_id names the subagent.
        common["agent"] = "subagente:%s" % (d.get("agent_type") or "?")
        kind = "subagent_start" if name == "SubagentStart" else "subagent_end"
        ev = T.make_event(kind, session_id=d.get("agent_id") or sid, parent_session_id=sid,
                          ok=True if kind == "subagent_end" else None, **common)
        return ev, ({"tool_output": d.get("last_assistant_message")} if kind == "subagent_end" else None)
    if name == "Stop":
        return T.make_event("handoff", session_id=sid, tool="stop", **common), {"tool_output": d.get("last_assistant_message")}
    if name == "PreCompact":
        return T.make_event("handoff", session_id=sid, tool="compact:%s" % d.get("trigger"), **common), None
    return None, None


def main():
    import llmsurf_telemetry as T
    if T.disabled():
        return
    d = json.loads(sys.stdin.read() or "{}")
    ev, heavy = build(d, T)
    if ev is None:
        return
    T.deliver(T.finalize(ev, heavy))


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    sys.exit(0)
