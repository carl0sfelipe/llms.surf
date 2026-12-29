//! Technical X-ray (FR-C1): the truth under a world event, in one request.
//! Built only from what exists on disk: the run's raw events and the git
//! state of its workdir. Missing data is reported as missing, never invented.

use serde::Serialize;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::process::Command;

const DIFF_LIMIT: usize = 20_000;
const RAW_LIMIT: usize = 200;
/// Dispatcher bookkeeping is not the agent's work: keep it out of the diff.
const NO_DISPATCH: &str = ":(exclude).dispatch";

#[derive(Debug, Serialize)]
pub struct XRay {
    pub run_id: String,
    pub summary: String,
    pub task: String,
    pub model: String,
    pub status: String,
    pub last_tool_call: Value,
    pub seconds_since_previous_tool_call: Option<f64>,
    pub oracle: Vec<Value>,
    pub cost: Value,
    pub diff_stat: String,
    pub diff: String,
    pub diff_note: String,
    pub raw_events: Vec<Value>,
    pub events_file: String,
}

fn text(v: &Value, k: &str) -> String {
    v.get(k).and_then(Value::as_str).unwrap_or("").to_string()
}

/// `<workdir>/.dispatch/logs/events.jsonl` -> `<workdir>`.
pub fn workdir_of(events_file: &Path) -> Option<PathBuf> {
    Some(events_file.parent()?.parent()?.parent()?.to_path_buf())
}

fn git(workdir: &Path, args: &[&str]) -> String {
    git_env(workdir, args, None)
}

fn git_env(workdir: &Path, args: &[&str], index: Option<&Path>) -> String {
    let mut cmd = Command::new("git");
    if let Some(i) = index {
        cmd.env("GIT_INDEX_FILE", i);
    }
    cmd.arg("-C")
        .arg(workdir)
        .args(args)
        .output()
        .ok()
        .filter(|o| o.status.success())
        .map(|o| String::from_utf8_lossy(&o.stdout).into_owned())
        .unwrap_or_default()
}

/// Diff of the working tree against HEAD, new untracked files included,
/// without touching the real index: a scratch index outside the workdir
/// (`read-tree HEAD` + `add -A`), then `diff --cached` against it.
pub fn worktree_diff(workdir: &Path) -> (String, String) {
    let index = std::env::temp_dir().join(format!(
        "surf-bus-xray-{}-{}.index",
        std::process::id(),
        crate::bus::now_us()
    ));
    let ok = !git_env(workdir, &["rev-parse", "--verify", "HEAD"], Some(&index)).is_empty()
        && Command::new("git")
            .env("GIT_INDEX_FILE", &index)
            .arg("-C")
            .arg(workdir)
            .args(["read-tree", "HEAD"])
            .status()
            .map(|s| s.success())
            .unwrap_or(false)
        && Command::new("git")
            .env("GIT_INDEX_FILE", &index)
            .arg("-C")
            .arg(workdir)
            .args(["add", "-A"])
            .status()
            .map(|s| s.success())
            .unwrap_or(false);
    let out = if ok {
        (
            git_env(
                workdir,
                &["diff", "--cached", "--stat", "HEAD", "--", ".", NO_DISPATCH],
                Some(&index),
            ),
            git_env(
                workdir,
                &["diff", "--cached", "HEAD", "--", ".", NO_DISPATCH],
                Some(&index),
            ),
        )
    } else {
        (
            git(workdir, &["diff", "--stat", "HEAD"]),
            git(workdir, &["diff", "HEAD"]),
        )
    };
    let _ = std::fs::remove_file(&index);
    out
}

/// Real token counts for an opencode run, read-only from opencode's own
/// database (`session_v2`), through the session id the runner wrote in the
/// run inbox. None when the run is not opencode or the data is missing.
pub fn opencode_tokens(events_file: &Path, run_id: &str) -> Option<Value> {
    let inbox = events_file.parent()?.join("inbox");
    let sid = std::fs::read_to_string(inbox.join(format!("{run_id}.opencode-session"))).ok()?;
    let sid = sid.trim();
    if sid.is_empty() || !sid.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') {
        return None;
    }
    let db = std::env::var("OPENCODE_DB").unwrap_or_else(|_| {
        format!(
            "{}/.local/share/opencode/opencode.db",
            std::env::var("HOME").unwrap_or_default()
        )
    });
    let sql = format!(
        "select tokens_input, tokens_output, tokens_reasoning, tokens_cache_read, tokens_cache_write, cost, time_created, time_updated from session_v2 where id='{sid}'"
    );
    let out = Command::new("sqlite3")
        .args(["-readonly", "-json", &db, &sql])
        .output()
        .ok()?;
    let rows: Vec<Value> = serde_json::from_slice(&out.stdout).ok()?;
    let r = rows.into_iter().next()?;
    let n = |k: &str| r.get(k).and_then(Value::as_f64).unwrap_or(0.0);
    let secs = (n("time_updated") - n("time_created")) / 1000.0;
    let generated = n("tokens_output") + n("tokens_reasoning");
    let tok_s = if secs > 0.0 { generated / secs } else { 0.0 };
    Some(json!({
        "source": "opencode session_v2",
        "session": sid,
        "input": n("tokens_input"), "output": n("tokens_output"), "reasoning": n("tokens_reasoning"),
        "cache_read": n("tokens_cache_read"), "cache_write": n("tokens_cache_write"),
        "cost": n("cost"), "wall_s": (secs * 10.0).round() / 10.0,
        "tok_s": (tok_s * 10.0).round() / 10.0,
    }))
}

pub fn read_run(events_file: &Path, run_id: &str) -> Vec<Value> {
    std::fs::read_to_string(events_file)
        .unwrap_or_default()
        .lines()
        .filter_map(|l| serde_json::from_str::<Value>(l).ok())
        .filter(|v| v.get("run_id").and_then(Value::as_str) == Some(run_id))
        .collect()
}

pub fn summarize(events: &[Value]) -> String {
    let task = events
        .iter()
        .map(|e| text(e, "task"))
        .find(|t| !t.is_empty())
        .unwrap_or_else(|| "a task".into());
    let tools = events
        .iter()
        .filter(|e| text(e, "type") == "tool_call")
        .count();
    let failed = events
        .iter()
        .filter(|e| text(e, "type") == "oracle_result" && text(e, "exit") != "0")
        .count();
    let attempts = events
        .iter()
        .filter(|e| text(e, "type") == "attempt_started")
        .count();
    let end = events
        .iter()
        .rev()
        .find(|e| text(e, "type") == "run_finished");
    let state = match end {
        Some(e) if text(e, "status") == "pass" => "finished and the oracle approved it".to_string(),
        Some(e) => format!("finished with status {}", text(e, "status")),
        None => "is still running".to_string(),
    };
    format!("The wave for {task} {state}: {attempts} attempt(s), {tools} tool call(s), {failed} failed oracle run(s).")
}

pub fn build(events_file: &Path, run_id: &str, with_git: bool) -> XRay {
    let events = read_run(events_file, run_id);
    let tool_calls: Vec<&Value> = events
        .iter()
        .filter(|e| text(e, "type") == "tool_call")
        .collect();
    let gap = match tool_calls.as_slice() {
        [.., a, b] => crate::semantic::parse_ts(&text(b, "ts"))
            .zip(crate::semantic::parse_ts(&text(a, "ts")))
            .map(|(x, y)| x - y),
        _ => None,
    };
    let metric = events.iter().rev().find(|e| text(e, "type") == "metric");
    let model = events
        .iter()
        .rev()
        .map(|e| text(e, "model_id"))
        .find(|m| !m.is_empty())
        .unwrap_or_default();
    let cost = match metric {
        Some(m) => {
            let tokens: serde_json::Map<String, Value> = m
                .as_object()
                .into_iter()
                .flatten()
                .filter(|(k, _)| k.contains("token"))
                .map(|(k, v)| (k.clone(), v.clone()))
                .collect();
            json!({
                "estimated_cost": text(m, "estimated_cost"),
                "work_s": text(m, "flash_work_s"),
                "tokens": match (tokens.is_empty(), opencode_tokens(events_file, run_id)) {
                    (false, _) => Value::Object(tokens),
                    (true, Some(t)) => t,
                    (true, None) => Value::String("not emitted by this runner".into()),
                },
            })
        }
        None => json!({"note": "no metric event yet"}),
    };
    let status = events
        .iter()
        .rev()
        .find(|e| text(e, "type") == "run_finished")
        .map(|e| text(e, "status"))
        .unwrap_or_else(|| "running".into());
    let (diff_stat, mut diff, diff_note) = match (with_git, workdir_of(events_file)) {
        (true, Some(wd)) => {
            let (stat, diff) = worktree_diff(&wd);
            (stat, diff, "working tree vs HEAD right now, new files included (not a snapshot taken at the event)".to_string())
        }
        _ => (String::new(), String::new(), "git disabled".to_string()),
    };
    if diff.len() > DIFF_LIMIT {
        let cut = (0..=DIFF_LIMIT)
            .rev()
            .find(|i| diff.is_char_boundary(*i))
            .unwrap_or(0);
        diff.truncate(cut);
        diff.push_str("\n[diff truncated]");
    }
    let skip = events.len().saturating_sub(RAW_LIMIT);
    XRay {
        run_id: run_id.to_string(),
        summary: summarize(&events),
        task: events
            .iter()
            .map(|e| text(e, "task"))
            .find(|t| !t.is_empty())
            .unwrap_or_default(),
        model,
        status,
        last_tool_call: tool_calls
            .last()
            .map(|v| (*v).clone())
            .unwrap_or(Value::Null),
        seconds_since_previous_tool_call: gap,
        oracle: events
            .iter()
            .filter(|e| text(e, "type").starts_with("oracle"))
            .cloned()
            .collect(),
        cost,
        diff_stat,
        diff,
        diff_note,
        raw_events: events[skip..].to_vec(),
        events_file: events_file.display().to_string(),
    }
}
