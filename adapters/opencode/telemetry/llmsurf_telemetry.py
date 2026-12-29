"""llmsurf_telemetry — the one library of the universal telemetry (stdlib).

The llmsurf.event.v1 schema, redaction, capture levels, local storage,
a spool with resend and the OTLP/HTTP JSON conversion. The adapters carry a
copy of this file (tests/telemetry checks that they do not drift).
"""
import hashlib
import http.client
import json
import math
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

SCHEMA = "llmsurf.event.v1"
LEVELS = ("metadados", "tracos", "completo")
DEFAULT_URL = "http://127.0.0.1:4318"
_HERE = os.path.dirname(os.path.abspath(__file__))
# fields that carry identifiers or hashes and skip the entropy rule
_NO_REDACT = {"schema", "ts", "session_id", "parent_session_id", "payload_ref", "kind", "harness"}


# ── environment and paths ─────────────────────────────────────────────────────
def disabled():
    return os.environ.get("ORACFIT_TELEMETRY", "") == "0" or os.environ.get("LLMSURF_TELEMETRY", "") == "0"


def data_home():
    return os.environ.get("LLMSURF_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share", "llmsurf")


def spool_path():
    return os.path.join(data_home(), "spool", "spool.jsonl")


def capture_level():
    v = os.environ.get("LLMSURF_CAPTURE", "metadados").strip().lower()
    v = v.replace("ç", "c").replace("ã", "a")  # english-ok: folds Portuguese letters in the setting
    return v if v in LEVELS else "metadados"


def _slug(s):
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", str(s or "")).strip("._")
    return s[:80] or "_"


def default_org():
    return os.environ.get("LLMSURF_ORG") or "local"


def default_project(cwd=None):
    if os.environ.get("LLMSURF_PROJECT"):
        return os.environ["LLMSURF_PROJECT"]
    d = os.path.abspath(cwd or os.getcwd())
    cur = d
    while True:
        if os.path.exists(os.path.join(cur, ".git")):
            return os.path.basename(cur)
        up = os.path.dirname(cur)
        if up == cur:
            return os.path.basename(d) or "_"
        cur = up


def telemetry_dir(org, project):
    return os.path.join(data_home(), "telemetry", _slug(org), _slug(project))


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (int(time.time() * 1000) % 1000)


# ── redaction ─────────────────────────────────────────────────────────────────
_PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", re.S), "[REDACTED:private-key]"),
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{6,}"), "[REDACTED:anthropic-key]"),
    (re.compile(r"\bsk-(?:proj-|or-v1-)?[A-Za-z0-9_\-]{16,}"), "[REDACTED:api-key]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}"), "[REDACTED:github-token]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), "[REDACTED:github-token]"),
    (re.compile(r"\bglpat-[A-Za-z0-9_\-]{16,}"), "[REDACTED:gitlab-token]"),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}"), "[REDACTED:slack-token]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED:aws-key]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"), "[REDACTED:google-key]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]*"), "[REDACTED:jwt]"),
    (re.compile(r"(?i)\b(authorization\s*[:=]\s*)(bearer|basic|token)\s+[^\s\"']+"), r"\1\2 [REDACTED]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]{12,}"), "Bearer [REDACTED]"),
    # environment variables / name=value pairs with a sensitive name
    (re.compile(r"(?i)\b([A-Za-z0-9_.\-]*(?:api[_-]?key|secret|token|passwd|password|credential|private[_-]?key|authorization|auth[_-]?token)[A-Za-z0-9_.\-]*)(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s\"',;&]{6,})"), r"\1\2[REDACTED]"),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+"), "[REDACTED:email]"),
]
_ENV_ASSIGN = re.compile(r"\b([A-Z][A-Z0-9_]{2,})=(\"[^\"]*\"|'[^']*'|[^\s\"']{6,})")
_CANDIDATE = re.compile(r"[A-Za-z0-9_\-+/=]{32,}")


def _entropy(s):
    if not s:
        return 0.0
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in (s.count(x) for x in set(s)))


_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _high_entropy(tok):
    if _UUID.fullmatch(tok):
        return False
    if "/" in tok and tok.count("/") >= 2 and tok[0] in "/.~":
        return False  # a path
    classes = sum(bool(re.search(p, tok)) for p in (r"[a-z]", r"[A-Z]", r"[0-9]"))
    hexonly = re.fullmatch(r"[0-9a-fA-F]+", tok) is not None
    if hexonly:
        return len(tok) >= 40 and _entropy(tok) >= 3.0
    return classes >= 2 and _entropy(tok) >= 3.6


def _home_dirs():
    homes = {os.path.expanduser("~")}
    h = os.environ.get("HOME")
    if h:
        homes.add(h)
    return sorted((x for x in homes if x and x != "/"), key=len, reverse=True)


def _sensitive_env_values():
    out = []
    for k, v in os.environ.items():
        if len(v) >= 8 and re.search(r"(?i)(key|secret|token|passw|credential)", k):
            out.append(v)
    return sorted(set(out), key=len, reverse=True)


def redact_text(s):
    if not isinstance(s, str) or not s:
        return s
    for v in _sensitive_env_values():
        s = s.replace(v, "[REDACTED:env]")
    for pat, rep in _PATTERNS:
        s = pat.sub(rep, s)
    s = _ENV_ASSIGN.sub(lambda m: m.group(1) + "=[REDACTED:env]", s)
    s = _CANDIDATE.sub(lambda m: "[REDACTED:entropy]" if _high_entropy(m.group(0)) else m.group(0), s)
    for h in _home_dirs():
        s = re.sub(re.escape(h) + r"(?=/|\b|$)", "~", s)
    s = re.sub(r"/home/[A-Za-z0-9._\-]+", "~", s)
    s = re.sub(r"/Users/[A-Za-z0-9._\-]+", "~", s)
    return s


def redact_obj(o, _key=None):
    if isinstance(o, str):
        return o if _key in _NO_REDACT else redact_text(o)
    if isinstance(o, dict):
        return {redact_text(k) if isinstance(k, str) else k: redact_obj(v, k) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [redact_obj(v, _key) for v in o]
    return o


# ── schema and validation (the subset of JSON Schema that v1 needs) ────
_schema_cache = None


def load_schema():
    global _schema_cache
    if _schema_cache is None:
        for p in (os.path.join(_HERE, "schema.json"),):
            if os.path.exists(p):
                with open(p, encoding="utf-8") as f:
                    _schema_cache = json.load(f)
                break
        else:
            raise FileNotFoundError("schema.json")
    return _schema_cache


_TYPES = {
    "string": lambda v: isinstance(v, str),
    "null": lambda v: v is None,
    "boolean": lambda v: isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
}


def _check(v, sch, path, errs):
    t = sch.get("type")
    if t is not None:
        ts = t if isinstance(t, list) else [t]
        if not any(_TYPES[x](v) for x in ts):
            errs.append("%s: tipo %r invalido" % (path, type(v).__name__))
            return
    if "enum" in sch and v not in sch["enum"]:
        errs.append("%s: %r fora do enum" % (path, v))
    if isinstance(v, dict):
        props = sch.get("properties", {})
        for r in sch.get("required", []):
            if r not in v:
                errs.append("%s.%s: obrigatorio" % (path, r))
        for k, x in v.items():
            if k in props:
                _check(x, props[k], path + "." + k, errs)
            elif sch.get("additionalProperties") is False:
                errs.append("%s.%s: campo desconhecido" % (path, k))
    if isinstance(v, list) and "items" in sch:
        for i, x in enumerate(v):
            _check(x, sch["items"], "%s[%d]" % (path, i), errs)


def validate(ev):
    """Return the list of errors (empty = valid)."""
    errs = []
    _check(ev, load_schema(), "$", errs)
    if isinstance(ev, dict) and ev.get("cost_usd") == 0:
        errs.append("$.cost_usd: 0.0 falso (use null)")
    return errs


# ── building the event ────────────────────────────────────────────────────
def _int(v):
    try:
        if v is None or v == "":
            return None
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _num(v):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def cost_or_none(v):
    """An unknown or zero cost becomes None: 0.0 would be an invented cost."""
    c = _num(v)
    return c if c is not None and c > 0 else None


def make_event(kind, harness="outro", session_id="", **kw):
    ev = {
        "schema": SCHEMA,
        "ts": kw.pop("ts", None) or now_iso(),
        "org": kw.pop("org", None) or default_org(),
        "project": kw.pop("project", None) or default_project(kw.pop("cwd", None)),
        "harness": harness,
        "harness_version": kw.pop("harness_version", None),
        "session_id": str(session_id or ""),
        "parent_session_id": kw.pop("parent_session_id", None),
        "agent": kw.pop("agent", None),
        "model": kw.pop("model", None),
        "provider": kw.pop("provider", None),
        "kind": kind,
        "tool": kw.pop("tool", None),
        "ok": kw.pop("ok", None),
        "exit_code": _int(kw.pop("exit_code", None)),
        "duration_ms": _num(kw.pop("duration_ms", None)),
        "tokens_in": _int(kw.pop("tokens_in", None)),
        "tokens_out": _int(kw.pop("tokens_out", None)),
        "tokens_cache": _int(kw.pop("tokens_cache", None)),
        "cost_usd": cost_or_none(kw.pop("cost_usd", None)),
        "domain_tags": list(kw.pop("domain_tags", None) or []),
        "spec_ref": kw.pop("spec_ref", None),
        "payload_ref": kw.pop("payload_ref", None),
        "source": kw.pop("source", None),
        "quota": kw.pop("quota", None),
    }
    kw.pop("cwd", None)
    if kw:
        raise TypeError("unknown fields: %s" % ", ".join(sorted(kw)))
    if not ev["domain_tags"] and os.environ.get("LLMSURF_DOMAIN_TAGS"):
        ev["domain_tags"] = [t for t in os.environ["LLMSURF_DOMAIN_TAGS"].split(",") if t.strip()]
    if not ev["spec_ref"] and os.environ.get("LLMSURF_SPEC_REF"):
        ev["spec_ref"] = os.environ["LLMSURF_SPEC_REF"]
    return ev


def finalize(ev, heavy=None, level=None):
    """Redact the event and, when the level allows it, store the heavy content in payloads/.

    heavy: a dict with keys among {prompt, tool_input, tool_output, error, ...};
    level metadados: nothing; tracos: only 'error'; completo: everything.
    """
    level = level or capture_level()
    ev = redact_obj(ev)
    keep = {}
    if heavy:
        if level == "completo":
            keep = {k: v for k, v in heavy.items() if v not in (None, "")}
        elif level == "tracos":
            keep = {k: v for k, v in heavy.items() if k == "error" and v not in (None, "")}
    if keep:
        body = json.dumps(redact_obj(keep), ensure_ascii=False, sort_keys=True)
        h = hashlib.sha256(body.encode("utf-8")).hexdigest()
        ev["payload_ref"] = h
        ev["_payload"] = body
    return ev


# ── local storage ──────────────────────────────────────────────────────────
def write_event(ev):
    """Store the event (and its payload, if any) under data_home. Return the path."""
    ev = dict(ev)
    body = ev.pop("_payload", None)
    d = telemetry_dir(ev["org"], ev["project"])
    if body is not None and ev.get("payload_ref"):
        pd = os.path.join(d, "payloads")
        os.makedirs(pd, exist_ok=True)
        pp = os.path.join(pd, ev["payload_ref"] + ".json")
        if not os.path.exists(pp):
            with open(pp, "w", encoding="utf-8") as f:
                f.write(body)
    os.makedirs(d, exist_ok=True)
    day = (ev.get("ts") or now_iso())[:10]
    p = os.path.join(d, day + ".jsonl")
    line = json.dumps(ev, ensure_ascii=False, sort_keys=True) + "\n"
    fd = os.open(p, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)
    return p


# ── sending: the collector over HTTP, else the spool ────────────────────────────────────
def collector_url():
    return os.environ.get("LLMSURF_COLLECTOR_URL") or DEFAULT_URL


def spool_event(ev):
    p = spool_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, (json.dumps(ev, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def post_event(ev, timeout=0.08):
    u = urlparse(collector_url())
    c = http.client.HTTPConnection(u.hostname or "127.0.0.1", u.port or 4318, timeout=timeout)
    try:
        c.request("POST", "/v1/events", json.dumps(ev, ensure_ascii=False).encode("utf-8"),
                  {"Content-Type": "application/json"})
        r = c.getresponse()
        r.read()
        return 200 <= r.status < 300
    finally:
        c.close()


def deliver(ev, timeout=0.08):
    """Fail-open: never raises. Returns 'sent', 'spooled' or 'off'."""
    if disabled():
        return "off"
    try:
        if post_event(ev, timeout):
            return "sent"
    except Exception:
        pass
    try:
        spool_event(ev)
        return "spooled"
    except Exception:
        return "off"


def drain_spool(sink=write_event):
    """Process the spool again; return how many events were stored."""
    p = spool_path()
    if not os.path.exists(p):
        return 0
    work = p + ".%d.draining" % os.getpid()
    try:
        os.rename(p, work)
    except OSError:
        return 0
    n = 0
    bad = []
    with open(work, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
                sink(accept(ev))
                n += 1
            except Exception:
                bad.append(line)
    os.remove(work)
    if bad:
        with open(p, "a", encoding="utf-8") as f:
            f.write("\n".join(bad) + "\n")
    return n


def accept(ev):
    """Entry of the collector: normalize, redact again (defense in depth) and validate."""
    if not isinstance(ev, dict):
        raise ValueError("the event is not an object")
    payload = ev.pop("_payload", None)
    ev = dict(ev)
    ev.setdefault("schema", SCHEMA)
    ev.setdefault("ts", now_iso())
    ev.setdefault("org", default_org())
    ev.setdefault("project", "_")
    ev.setdefault("harness", "outro")
    if ev["harness"] not in load_schema()["properties"]["harness"]["enum"]:
        ev["harness"] = "outro"
    ev.setdefault("session_id", "")
    ev["cost_usd"] = cost_or_none(ev.get("cost_usd"))
    for k in load_schema()["properties"]:
        ev.setdefault(k, [] if k == "domain_tags" else None)
    for k in list(ev):
        if k not in load_schema()["properties"]:
            ev.pop(k)
    ev = redact_obj(ev)
    errs = validate(ev)
    if errs:
        raise ValueError("; ".join(errs[:3]))
    if payload is not None and ev.get("payload_ref"):
        ev["_payload"] = json.dumps(redact_obj(json.loads(payload)), ensure_ascii=False, sort_keys=True) \
            if isinstance(payload, str) else json.dumps(redact_obj(payload), ensure_ascii=False, sort_keys=True)
    return ev


# ── OTLP/HTTP JSON -> eventos v1 ────────────────────────────────────────────
def _anyval(v):
    if not isinstance(v, dict):
        return v
    for k in ("stringValue", "boolValue"):
        if k in v:
            return v[k]
    if "intValue" in v:
        return _int(v["intValue"])
    if "doubleValue" in v:
        return v["doubleValue"]
    if "arrayValue" in v:
        return [_anyval(x) for x in v["arrayValue"].get("values", [])]
    if "kvlistValue" in v:
        return _attrs(v["kvlistValue"].get("values", []))
    return None


def _attrs(lst):
    return {a.get("key"): _anyval(a.get("value")) for a in (lst or []) if isinstance(a, dict)}


def _nano_iso(n):
    try:
        s = int(n) / 1e9
        return datetime.fromtimestamp(s, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (int(s * 1000) % 1000)
    except (TypeError, ValueError):
        return now_iso()


def _truthy(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.lower() == "true"
    return None


def otlp_logs_to_events(doc, level=None):
    """Convert the /v1/logs of Claude Code. Event names and attributes follow
    the official monitoring docs (claude_code.user_prompt, tool_result, api_request, ...)."""
    level = level or capture_level()
    out = []
    for rl in doc.get("resourceLogs", []) or []:
        res = _attrs((rl.get("resource") or {}).get("attributes"))
        org = res.get("llmsurf.org") or default_org()
        project = res.get("llmsurf.project") or os.environ.get("LLMSURF_PROJECT") or "_"
        for sl in rl.get("scopeLogs", []) or []:
            version = (sl.get("scope") or {}).get("version") or res.get("service.version")
            for lr in sl.get("logRecords", []) or []:
                a = _attrs(lr.get("attributes"))
                name = a.get("event.name") or _anyval(lr.get("body")) or ""
                name = str(name).replace("claude_code.", "")
                sid = a.get("session.id") or ""
                base = dict(ts=_nano_iso(lr.get("timeUnixNano") or lr.get("observedTimeUnixNano")),
                            org=org, project=project, harness="claude-code", harness_version=version,
                            session_id=sid, source="otel", agent="principal")
                heavy = None
                if name == "user_prompt":
                    ev = make_event("prompt", **base)
                    heavy = {"prompt": a.get("prompt")}
                elif name == "tool_result":
                    ev = make_event("tool_result", tool=a.get("tool_name"), ok=_truthy(a.get("success")),
                                    duration_ms=a.get("duration_ms"), **base)
                    heavy = {"tool_input": a.get("tool_parameters") or a.get("tool_input"),
                             "error": a.get("error")}
                elif name == "api_request":
                    ev = make_event("usage", model=a.get("model"), provider="anthropic", ok=True,
                                    duration_ms=a.get("duration_ms"), tokens_in=a.get("input_tokens"),
                                    tokens_out=a.get("output_tokens"),
                                    tokens_cache=(_int(a.get("cache_read_tokens")) or 0) + (_int(a.get("cache_creation_tokens")) or 0) or None,
                                    cost_usd=a.get("cost_usd"), **base)
                elif name == "api_error":
                    ev = make_event("error", model=a.get("model"), provider="anthropic", ok=False,
                                    duration_ms=a.get("duration_ms"), **base)
                    heavy = {"error": a.get("error"), "status_code": a.get("status_code")}
                elif name == "tool_decision":
                    ev = make_event("tool_call", tool=a.get("tool_name"), ok=(a.get("decision") == "accept") if a.get("decision") else None, **base)
                else:
                    continue
                out.append(finalize(ev, heavy, level))
    return out


_METRIC_KIND = {"claude_code.token.usage": "tokens", "claude_code.cost.usage": "cost"}


def otlp_metrics_to_events(doc, level=None):
    """Convert /v1/metrics (claude_code.token.usage and claude_code.cost.usage) into usage events.
    source=otel_metric: totals that repeat what api_request already reports; the dataset export does not add them."""
    out = []
    for rm in doc.get("resourceMetrics", []) or []:
        res = _attrs((rm.get("resource") or {}).get("attributes"))
        org = res.get("llmsurf.org") or default_org()
        project = res.get("llmsurf.project") or os.environ.get("LLMSURF_PROJECT") or "_"
        for sm in rm.get("scopeMetrics", []) or []:
            version = (sm.get("scope") or {}).get("version")
            for m in sm.get("metrics", []) or []:
                what = _METRIC_KIND.get(m.get("name"))
                if not what:
                    continue
                body = m.get("sum") or m.get("gauge") or {}
                for dp in body.get("dataPoints", []) or []:
                    a = _attrs(dp.get("attributes"))
                    val = dp.get("asDouble", dp.get("asInt"))
                    base = dict(ts=_nano_iso(dp.get("timeUnixNano")), org=org, project=project,
                                harness="claude-code", harness_version=version,
                                session_id=a.get("session.id") or "", model=a.get("model"),
                                provider="anthropic", source="otel_metric")
                    if what == "cost":
                        ev = make_event("usage", cost_usd=val, **base)
                    else:
                        t = a.get("type")
                        key = {"input": "tokens_in", "output": "tokens_out", "cacheRead": "tokens_cache",
                               "cacheCreation": "tokens_cache"}.get(t)
                        if not key:
                            continue
                        ev = make_event("usage", **{key: val}, **base)
                    out.append(finalize(ev, None, level))
    return out


# ── quota bridge (ai-usagebar) ────────────────────────────────────────────
def usagebar_events(doc, org=None, project=None):
    """One usage event for each quota window of each provider (output of `ai-usagebar usage --json`)."""
    out = []
    ts = now_iso()
    for e in (doc or {}).get("entries", []) or []:
        if e.get("error"):
            continue
        for m in e.get("metrics", []) or []:
            if m.get("percent") is None or not m.get("window_secs"):
                continue
            q = {"provedor": e.get("id") or e.get("name"), "janela": m.get("label"),
                 "percent": m.get("percent"), "reset_at": m.get("reset_at")}
            ev = make_event("usage", harness="outro", session_id="quota", source="usagebar",
                            provider=q["provedor"], ts=ts, org=org, project=project or "_quota", quota=q)
            out.append(finalize(ev, None, "metadados"))
    return out


def lib_main_selfcheck():
    return SCHEMA
