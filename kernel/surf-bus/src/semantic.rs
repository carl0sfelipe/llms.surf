//! Pure translation: one raw dispatch event (events.jsonl line) -> zero or more
//! world events. The world is only a projection; every world event keeps a
//! pointer (`source`, `line`) back to the raw line so the X-ray can open it.

use serde::Serialize;
use serde_json::{Map, Value};
use std::collections::{HashMap, VecDeque};

/// Canonical world vocabulary (PRD v2.0 section 5.1).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    Wave,
    Swell,
    Wind,
    Maneuver,
    TubeIn,
    TubeOut,
    Wipeout,
    Rescue,
    Arrival,
    DeepSurfAlert,
    QaTag,
    Energy,
}

#[derive(Debug, Clone, Serialize)]
pub struct WorldEvent {
    pub seq: u64,
    pub ts: String,
    pub run_id: String,
    pub kind: Kind,
    pub label: String,
    pub raw_type: String,
    pub source: String,
    pub line: u64,
    pub attrs: Map<String, Value>,
    /// Microseconds since the UNIX epoch when the bus emitted the event.
    pub emitted_at_us: u128,
}

/// Number of identical consecutive tool calls that counts as a loop (FR-A3).
pub const LOOP_THRESHOLD: u32 = 3;

#[derive(Debug, Default)]
struct RunState {
    last_tool_sig: Option<String>,
    repeat: u32,
    recent_tool_secs: VecDeque<f64>,
    wind_bucket: Option<&'static str>,
}

/// Per-run memory the translation needs (loop detection, wind buckets).
#[derive(Debug, Default)]
pub struct Translator {
    runs: HashMap<String, RunState>,
}

/// A translated event before the bus stamps `seq`, `source`, `line`.
#[derive(Debug, Clone, PartialEq)]
pub struct Draft {
    pub kind: Kind,
    pub label: String,
    pub attrs: Map<String, Value>,
}

fn s<'a>(raw: &'a Value, key: &str) -> &'a str {
    raw.get(key).and_then(Value::as_str).unwrap_or("")
}

fn draft(kind: Kind, label: impl Into<String>, attrs: &[(&str, &str)]) -> Draft {
    let mut map = Map::new();
    for (k, v) in attrs {
        if !v.is_empty() {
            map.insert((*k).to_string(), Value::String((*v).to_string()));
        }
    }
    Draft {
        kind,
        label: label.into(),
        attrs: map,
    }
}

/// Surf maneuver name for a tool. Reads are setup, edits carve, shell flies.
pub fn maneuver_for(tool: &str) -> &'static str {
    match tool.to_ascii_lowercase().as_str() {
        "read" | "glob" | "grep" | "list" | "ls" | "webfetch" | "fetch" => "bottom_turn",
        "edit" | "write" | "patch" | "multiedit" | "apply_patch" => "cutback",
        "bash" | "shell" | "exec" | "run" => "aerial",
        "task" | "agent" => "snap",
        _ => "carve",
    }
}

/// Seconds since the UNIX epoch for an RFC 3339 timestamp (UTC or offset).
pub fn parse_ts(ts: &str) -> Option<f64> {
    let b = ts.as_bytes();
    if b.len() < 19 {
        return None;
    }
    let num = |a: usize, z: usize| ts.get(a..z)?.parse::<i64>().ok();
    let (y, mo, d) = (num(0, 4)?, num(5, 7)?, num(8, 10)?);
    let (h, mi, se) = (num(11, 13)?, num(14, 16)?, num(17, 19)?);
    let mut rest = &ts[19..];
    let mut frac = 0.0;
    if let Some(r) = rest.strip_prefix('.') {
        let digits: String = r.chars().take_while(|c| c.is_ascii_digit()).collect();
        frac = format!("0.{digits}").parse().unwrap_or(0.0);
        rest = &r[digits.len()..];
    }
    let offset = match rest.chars().next() {
        Some('+') | Some('-') if rest.len() >= 6 => {
            let sign = if rest.starts_with('-') { -1 } else { 1 };
            let oh: i64 = rest.get(1..3)?.parse().ok()?;
            let om: i64 = rest.get(4..6)?.parse().ok()?;
            sign * (oh * 3600 + om * 60)
        }
        _ => 0,
    };
    // Days from civil (Howard Hinnant).
    let y2 = if mo <= 2 { y - 1 } else { y };
    let era = y2.div_euclid(400);
    let yoe = y2 - era * 400;
    let mp = (mo + 9) % 12;
    let doy = (153 * mp + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146097 + doe - 719468;
    Some((days * 86400 + h * 3600 + mi * 60 + se - offset) as f64 + frac)
}

fn wind_bucket(per_min: usize) -> &'static str {
    match per_min {
        0..=4 => "calm",
        5..=14 => "breeze",
        15..=29 => "offshore",
        _ => "gale",
    }
}

impl Translator {
    pub fn new() -> Self {
        Self::default()
    }

    /// Translate one raw event. Unknown types produce nothing (never an error):
    /// the world must not break when the dispatcher grows a new event.
    pub fn translate(&mut self, raw: &Value) -> Vec<Draft> {
        let run_id = s(raw, "run_id").to_string();
        let ty = s(raw, "type");
        let st = self.runs.entry(run_id).or_default();
        let mut out = Vec::new();
        match ty {
            "run_started" => {
                let task = s(raw, "task");
                out.push(draft(
                    Kind::Wave,
                    format!(
                        "wave forming: {}",
                        if task.is_empty() { "task" } else { task }
                    ),
                    &[
                        ("task", task),
                        ("mode", s(raw, "mode")),
                        ("stage", s(raw, "stage")),
                    ],
                ));
                let model = s(raw, "model_id");
                if !model.is_empty() {
                    out.push(draft(
                        Kind::Swell,
                        format!("swell: {model}"),
                        &[("model", model)],
                    ));
                }
            }
            "stage_changed" => {
                out.push(draft(
                    Kind::TubeIn,
                    format!("tube: stage {}", s(raw, "stage")),
                    &[("stage", s(raw, "stage"))],
                ));
            }
            "attempt_started" => {
                let attempt = s(raw, "attempt");
                if attempt.parse::<u32>().map(|n| n > 1).unwrap_or(false) {
                    out.push(draft(
                        Kind::Rescue,
                        format!("rescue: attempt {attempt}"),
                        &[("attempt", attempt)],
                    ));
                }
                out.push(draft(
                    Kind::TubeIn,
                    format!("paddling in: attempt {attempt}"),
                    &[("attempt", attempt)],
                ));
            }
            "attempt_finished" => {
                out.push(draft(
                    Kind::TubeOut,
                    format!("out of the tube after {}s", s(raw, "duration_s")),
                    &[
                        ("attempt", s(raw, "attempt")),
                        ("runner_exit", s(raw, "runner_exit")),
                        ("duration_s", s(raw, "duration_s")),
                    ],
                ));
            }
            "attempt_interrupted" => {
                out.push(draft(
                    Kind::Wipeout,
                    "wipeout: attempt interrupted",
                    &[("attempt", s(raw, "attempt"))],
                ));
            }
            "session_resumed" | "gauntlet_loop_back" => {
                out.push(draft(Kind::Rescue, format!("rescue: {ty}"), &[]));
            }
            "tool_call" => Self::tool_call(st, raw, &mut out),
            "oracle_result" | "oracle_final_recheck" => {
                let exit = s(raw, "exit");
                if exit != "0" {
                    out.push(draft(
                        Kind::Wipeout,
                        format!("wipeout: oracle exit {exit}"),
                        &[("oracle_exit", exit), ("attempt", s(raw, "attempt"))],
                    ));
                }
            }
            "preflight_result" => {
                if s(raw, "pass") == "false" {
                    out.push(draft(
                        Kind::Wipeout,
                        format!("wipeout on the paddle-out: {}", s(raw, "step")),
                        &[("step", s(raw, "step")), ("reason", s(raw, "reason"))],
                    ));
                }
            }
            "owner_question" | "protected_paths_alert" => {
                out.push(draft(
                    Kind::DeepSurfAlert,
                    format!("deep surf: {ty}"),
                    &[("reason", ty)],
                ));
            }
            "behavior_scan" => {
                let flags = s(raw, "flags");
                if !flags.is_empty() && flags != "none" {
                    out.push(draft(
                        Kind::DeepSurfAlert,
                        format!("deep surf: behavior {flags}"),
                        &[("flags", flags)],
                    ));
                }
            }
            "metric" => {
                let model = s(raw, "model_id");
                if !model.is_empty() {
                    out.push(draft(
                        Kind::Swell,
                        format!("swell report: {model}"),
                        &[
                            ("model", model),
                            ("estimated_cost", s(raw, "estimated_cost")),
                            ("work_s", s(raw, "flash_work_s")),
                        ],
                    ));
                }
            }
            "run_finished" => {
                let status = s(raw, "status");
                if status == "pass" {
                    out.push(draft(
                        Kind::Arrival,
                        "arrival: oracle approved",
                        &[("status", status), ("attempt", s(raw, "attempt"))],
                    ));
                } else {
                    out.push(draft(
                        Kind::Wipeout,
                        format!(
                            "final wipeout: {}",
                            if status.is_empty() { "unknown" } else { status }
                        ),
                        &[
                            ("status", status),
                            ("final", "true"),
                            ("oracle_exit", s(raw, "oracle_exit")),
                        ],
                    ));
                }
            }
            _ => {}
        }
        out
    }

    fn tool_call(st: &mut RunState, raw: &Value, out: &mut Vec<Draft>) {
        let tool = s(raw, "tool");
        let sig = format!(
            "{tool}|{}",
            raw.get("input").map(Value::to_string).unwrap_or_default()
        );
        if st.last_tool_sig.as_deref() == Some(sig.as_str()) {
            st.repeat += 1;
        } else {
            st.last_tool_sig = Some(sig);
            st.repeat = 1;
        }
        let detail: String = s(raw, "detail").chars().take(120).collect();
        out.push(draft(
            Kind::Maneuver,
            maneuver_for(tool),
            &[("tool", tool), ("detail", &detail)],
        ));
        if st.repeat == LOOP_THRESHOLD {
            out.push(draft(
                Kind::DeepSurfAlert,
                format!("deep surf: {LOOP_THRESHOLD} identical {tool} calls in a row"),
                &[("reason", "loop"), ("tool", tool)],
            ));
        }
        if let Some(now) = parse_ts(s(raw, "ts")) {
            st.recent_tool_secs.push_back(now);
            while st.recent_tool_secs.front().is_some_and(|t| now - t > 60.0) {
                st.recent_tool_secs.pop_front();
            }
            let bucket = wind_bucket(st.recent_tool_secs.len());
            if st.wind_bucket != Some(bucket) {
                st.wind_bucket = Some(bucket);
                let per_min = st.recent_tool_secs.len().to_string();
                out.push(draft(
                    Kind::Wind,
                    format!("wind: {bucket} ({per_min} tool calls/min)"),
                    &[
                        ("bucket", bucket),
                        ("tool_calls_per_min", &per_min),
                        ("proxy", "tool calls/min; tok/s is not emitted by runners"),
                    ],
                ));
            }
        }
    }
}
