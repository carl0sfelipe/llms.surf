//! The bus: tails every known events.jsonl, translates new lines into world
//! events, keeps a bounded history for replay and fans out to subscribers.

use crate::semantic::{Draft, Kind, Translator, WorldEvent};
use serde_json::Value;
use std::collections::{HashMap, VecDeque};
use std::fs::File;
use std::io::{BufRead, BufReader, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::sync::mpsc::{Sender, SyncSender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

pub const HISTORY: usize = 5000;
/// How often new events files are looked for. Lines in known files arrive
/// every tick (ms); a brand-new workdir is seen within this interval.
pub const SCAN_EVERY: Duration = Duration::from_secs(2);

pub fn now_us() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_micros())
        .unwrap_or(0)
}

#[derive(Debug)]
struct Source {
    path: PathBuf,
    offset: u64,
    line: u64,
    pending: String,
}

#[derive(Default)]
pub struct State {
    sources: Vec<Source>,
    translator: Translator,
    pub history: VecDeque<WorldEvent>,
    pub run_files: HashMap<String, PathBuf>,
    subscribers: Vec<SyncSender<WorldEvent>>,
    seq: u64,
    /// Raw events older than this (UNIX seconds) are translated (to keep loop
    /// and wind state right) but not published.
    pub publish_after: f64,
}

pub type Shared = Arc<Mutex<State>>;

impl State {
    pub fn add_source(&mut self, path: &Path) -> bool {
        if self.sources.iter().any(|s| s.path == path) {
            return false;
        }
        self.sources.push(Source {
            path: path.to_path_buf(),
            offset: 0,
            line: 0,
            pending: String::new(),
        });
        true
    }

    pub fn subscribe(&mut self, tx: SyncSender<WorldEvent>) {
        self.subscribers.push(tx);
    }

    /// Publish a world event that does not come from a file (QA tag, energy).
    pub fn publish(&mut self, run_id: &str, d: Draft, raw_type: &str) -> WorldEvent {
        self.seq += 1;
        let ev = WorldEvent {
            seq: self.seq,
            ts: crate::qa::iso_now(),
            run_id: run_id.to_string(),
            kind: d.kind,
            label: d.label,
            raw_type: raw_type.to_string(),
            source: String::new(),
            line: 0,
            attrs: d.attrs,
            emitted_at_us: now_us(),
        };
        self.fan_out(ev.clone());
        ev
    }

    fn fan_out(&mut self, ev: WorldEvent) {
        self.history.push_back(ev.clone());
        while self.history.len() > HISTORY {
            self.history.pop_front();
        }
        // A slow browser must never stall the bus: try_send and drop the
        // subscriber if its buffer is full or it hung up.
        self.subscribers
            .retain(|tx| tx.try_send(ev.clone()).is_ok());
    }

    /// Read whatever was appended to every source since the last poll.
    pub fn poll(&mut self) -> usize {
        let mut published = 0;
        for i in 0..self.sources.len() {
            for (line_no, raw) in read_new_lines(&mut self.sources[i]) {
                published += self.ingest(i, line_no, &raw);
            }
        }
        published
    }

    fn ingest(&mut self, source: usize, line_no: u64, raw_line: &str) -> usize {
        let Ok(raw) = serde_json::from_str::<Value>(raw_line) else {
            return 0;
        };
        let run_id = raw
            .get("run_id")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        let path = self.sources[source].path.clone();
        if !run_id.is_empty() {
            self.run_files.insert(run_id.clone(), path.clone());
        }
        let drafts = self.translator.translate(&raw);
        let ts = raw
            .get("ts")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        let fresh = crate::semantic::parse_ts(&ts)
            .map(|t| t >= self.publish_after)
            .unwrap_or(true);
        if !fresh {
            return 0;
        }
        let raw_type = raw
            .get("type")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        let mut drafts = drafts;
        // Real wind: when the run is over and the runner left token counts,
        // tok/s replaces the tool-call proxy for this run.
        if raw_type == "run_finished" {
            if let Some(t) = crate::xray::opencode_tokens(&path, &run_id) {
                let tok_s = t["tok_s"].as_f64().unwrap_or(0.0);
                let bucket = match tok_s as u64 {
                    0..=19 => "calm",
                    20..=59 => "breeze",
                    60..=149 => "offshore",
                    _ => "gale",
                };
                let mut attrs = serde_json::Map::new();
                attrs.insert("bucket".into(), Value::String(bucket.into()));
                attrs.insert("tok_s".into(), t["tok_s"].clone());
                attrs.insert(
                    "source".into(),
                    Value::String(
                        "opencode session_v2 (output+reasoning tokens / wall time)".into(),
                    ),
                );
                drafts.push(Draft {
                    kind: Kind::Wind,
                    label: format!("wind: {bucket} ({tok_s:.1} tok/s measured)"),
                    attrs,
                });
            }
        }
        let n = drafts.len();
        for d in drafts {
            self.seq += 1;
            let ev = WorldEvent {
                seq: self.seq,
                ts: ts.clone(),
                run_id: run_id.clone(),
                kind: d.kind,
                label: d.label,
                raw_type: raw_type.clone(),
                source: path.display().to_string(),
                line: line_no,
                attrs: d.attrs,
                emitted_at_us: now_us(),
            };
            self.fan_out(ev);
        }
        n
    }

    pub fn since(&self, seq: u64) -> Vec<WorldEvent> {
        self.history
            .iter()
            .filter(|e| e.seq > seq)
            .cloned()
            .collect()
    }

    pub fn source_count(&self) -> usize {
        self.sources.len()
    }

    pub fn count(&self, kind: Kind) -> usize {
        self.history.iter().filter(|e| e.kind == kind).count()
    }
}

/// Lines appended since the last read. A truncated file restarts from zero; a
/// partial last line waits for its newline.
fn read_new_lines(src: &mut Source) -> Vec<(u64, String)> {
    let Ok(meta) = std::fs::metadata(&src.path) else {
        return Vec::new();
    };
    if meta.len() < src.offset {
        src.offset = 0;
        src.line = 0;
        src.pending.clear();
    }
    if meta.len() == src.offset {
        return Vec::new();
    }
    let Ok(mut f) = File::open(&src.path) else {
        return Vec::new();
    };
    if f.seek(SeekFrom::Start(src.offset)).is_err() {
        return Vec::new();
    }
    let mut reader = BufReader::new(f);
    let mut out = Vec::new();
    let mut buf = String::new();
    loop {
        buf.clear();
        match reader.read_line(&mut buf) {
            Ok(0) | Err(_) => break,
            Ok(n) => {
                src.offset += n as u64;
                if !buf.ends_with('\n') {
                    src.pending.push_str(&buf);
                    break;
                }
                let line = std::mem::take(&mut src.pending) + buf.trim_end_matches('\n');
                src.line += 1;
                out.push((src.line, line));
            }
        }
    }
    out
}

/// Find `.dispatch/logs/events.jsonl` under `root`, at most `depth` levels down.
pub fn discover(root: &Path, depth: usize, found: &mut Vec<PathBuf>) {
    let candidate = root.join(".dispatch/logs/events.jsonl");
    if candidate.is_file() {
        found.push(candidate);
    }
    if depth == 0 {
        return;
    }
    let Ok(entries) = std::fs::read_dir(root) else {
        return;
    };
    for e in entries.flatten() {
        let name = e.file_name();
        let name = name.to_string_lossy();
        if name.starts_with('.')
            || matches!(
                name.as_ref(),
                "node_modules" | "target" | "venv" | ".venv" | "__pycache__"
            )
        {
            continue;
        }
        if e.file_type().map(|t| t.is_dir()).unwrap_or(false) {
            discover(&e.path(), depth - 1, found);
        }
    }
}

/// Background tail loop. `tick` is the poll interval (latency budget is 25 ms).
pub fn spawn_tail(
    state: Shared,
    roots: Vec<PathBuf>,
    depth: usize,
    tick: Duration,
    energy_path: Option<String>,
    energy_tx: Option<Sender<()>>,
) {
    std::thread::spawn(move || {
        let mut last_scan = std::time::Instant::now() - Duration::from_secs(3600);
        let mut last_energy = String::new();
        loop {
            if last_scan.elapsed() > SCAN_EVERY {
                last_scan = std::time::Instant::now();
                let mut found = Vec::new();
                for r in &roots {
                    discover(r, depth, &mut found);
                }
                let mut st = state.lock().unwrap_or_else(|p| p.into_inner());
                for f in found {
                    st.add_source(&f);
                }
                if let Some(p) = &energy_path {
                    let e = crate::energy::read(p);
                    let sig = serde_json::to_string(&e.signal).unwrap_or_default();
                    if sig != last_energy {
                        last_energy = sig.clone();
                        let mut attrs = serde_json::Map::new();
                        attrs.insert(
                            "signal".into(),
                            Value::String(sig.trim_matches('"').to_string()),
                        );
                        attrs.insert("advice".into(), Value::String(e.advice.clone()));
                        st.publish(
                            "",
                            Draft {
                                kind: Kind::Energy,
                                label: format!("energy {}", sig.trim_matches('"')),
                                attrs,
                            },
                            "energy",
                        );
                        if let Some(tx) = &energy_tx {
                            let _ = tx.send(());
                        }
                    }
                }
            }
            state.lock().unwrap_or_else(|p| p.into_inner()).poll();
            std::thread::sleep(tick);
        }
    });
}
