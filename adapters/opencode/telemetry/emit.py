#!/usr/bin/env python3
"""llmsurf-emit — emit one llmsurf.event.v1 event with one line (fail-open).

  llmsurf-emit tool_result --session s1 --harness outro --tool make --ok true --duration-ms 840
  echo '{"kind":"error","session_id":"s1"}' | llmsurf-emit --json
Heavy content (--payload-json/--payload-file) is stored only at the levels tracos/completo
(LLMSURF_CAPTURE). Always exits 0.
"""
import argparse
import json
import os
import sys

_D = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, _D)  # the copy inside a plugin
sys.path.insert(0, os.path.join(_D, "..", "core", "telemetry"))


def tf(v):
    return None if v is None else str(v).lower() in ("1", "true", "yes", "sim")


def main():
    import llmsurf_telemetry as T
    if T.disabled():
        return
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", nargs="?")
    ap.add_argument("--json", action="store_true", help="read the event (or a list) from stdin")
    ap.add_argument("--usagebar", action="store_true", help="emit quota usage events through ai-usagebar")
    ap.add_argument("--session", default=os.environ.get("LLMSURF_SESSION_ID", ""))
    ap.add_argument("--parent")
    ap.add_argument("--harness", default="outro")
    ap.add_argument("--agent")
    ap.add_argument("--tool")
    ap.add_argument("--ok")
    ap.add_argument("--exit-code")
    ap.add_argument("--duration-ms")
    ap.add_argument("--tokens-in")
    ap.add_argument("--tokens-out")
    ap.add_argument("--tokens-cache")
    ap.add_argument("--cost-usd")
    ap.add_argument("--model")
    ap.add_argument("--provider")
    ap.add_argument("--tag", action="append", default=[])
    ap.add_argument("--spec-ref")
    ap.add_argument("--org")
    ap.add_argument("--project")
    ap.add_argument("--payload-json")
    ap.add_argument("--payload-file")
    a = ap.parse_args()
    evs = []
    if a.usagebar:
        import subprocess
        out = subprocess.run(["ai-usagebar", "usage", "--json"], capture_output=True, text=True, timeout=30).stdout
        evs = T.usagebar_events(json.loads(out), org=a.org or T.default_org(), project=a.project)
    elif a.json:
        doc = json.loads(sys.stdin.read())
        for d in (doc if isinstance(doc, list) else [doc]):
            d = dict(d)
            heavy = d.pop("payload", None)
            kind = d.pop("kind")
            evs.append(T.finalize(T.make_event(kind, **d), heavy))
    elif a.kind:
        heavy = None
        if a.payload_json:
            heavy = json.loads(a.payload_json)
        elif a.payload_file:
            with open(a.payload_file, encoding="utf-8") as f:
                heavy = {"tool_output": f.read()}
        ev = T.make_event(a.kind, harness=a.harness, session_id=a.session, parent_session_id=a.parent,
                          agent=a.agent, tool=a.tool, ok=tf(a.ok), exit_code=a.exit_code,
                          duration_ms=a.duration_ms, tokens_in=a.tokens_in, tokens_out=a.tokens_out,
                          tokens_cache=a.tokens_cache, cost_usd=a.cost_usd, model=a.model,
                          provider=a.provider, domain_tags=a.tag, spec_ref=a.spec_ref,
                          org=a.org, project=a.project, source="emit")
        evs = [T.finalize(ev, heavy)]
    else:
        ap.print_help()
        return
    for ev in evs:
        T.deliver(ev)


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    sys.exit(0)
