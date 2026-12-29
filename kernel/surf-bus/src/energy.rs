//! Budget arbiter, read-only and non-blocking (PRD FR-B1..B3).
//! Reads the usage snapshot the usage hub already writes and turns it into a
//! traffic light. It only advises: nothing here can stop a dispatch.

use serde::Serialize;
use serde_json::Value;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Signal {
    Green,
    Yellow,
    Red,
    Unknown,
}

#[derive(Debug, Clone, Serialize)]
pub struct ProviderEnergy {
    pub name: String,
    pub window: String,
    pub remaining_percent: Option<f64>,
    pub reset_at: String,
    pub signal: Signal,
    pub why: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct Energy {
    pub signal: Signal,
    pub advice: String,
    pub providers: Vec<ProviderEnergy>,
    pub source: String,
    pub blocking: bool,
}

/// Below this remaining percentage a provider is red.
pub const RED_BELOW: f64 = 15.0;
/// Below this remaining percentage a provider is yellow.
pub const YELLOW_BELOW: f64 = 35.0;

pub fn provider_signal(entry: &Value) -> (Signal, String) {
    let status = entry.get("status").and_then(Value::as_str).unwrap_or("");
    if entry.get("session_exhausted").and_then(Value::as_bool) == Some(true) {
        return (Signal::Red, "session window exhausted".into());
    }
    match entry.get("remaining_percent").and_then(Value::as_f64) {
        Some(r) if r < RED_BELOW => (Signal::Red, format!("{r:.0}% left")),
        Some(r) if r < YELLOW_BELOW => (Signal::Yellow, format!("{r:.0}% left")),
        Some(r) if status == "blocked" => (Signal::Yellow, format!("{r:.0}% left but blocked")),
        Some(r) => (Signal::Green, format!("{r:.0}% left")),
        None => (
            Signal::Unknown,
            if status.is_empty() {
                "no reading".into()
            } else {
                status.to_string()
            },
        ),
    }
}

/// Aggregate: two or more green providers = green, one = yellow, none = red.
/// With no reading at all the signal is unknown (never a fake green).
pub fn evaluate(snapshot: &Value, source: &str) -> Energy {
    let providers: Vec<ProviderEnergy> = snapshot
        .get("ranking")
        .and_then(Value::as_array)
        .map(|a| a.as_slice())
        .unwrap_or(&[])
        .iter()
        .map(|e| {
            let (signal, why) = provider_signal(e);
            let text = |k: &str| e.get(k).and_then(Value::as_str).unwrap_or("").to_string();
            ProviderEnergy {
                name: text("name"),
                window: text("window"),
                remaining_percent: e.get("remaining_percent").and_then(Value::as_f64),
                reset_at: text("reset_at"),
                signal,
                why,
            }
        })
        .collect();
    let greens = providers
        .iter()
        .filter(|p| p.signal == Signal::Green)
        .count();
    let known = providers
        .iter()
        .filter(|p| p.signal != Signal::Unknown)
        .count();
    let signal = match (known, greens) {
        (0, _) => Signal::Unknown,
        (_, g) if g >= 2 => Signal::Green,
        (_, 1) => Signal::Yellow,
        _ => Signal::Red,
    };
    Energy {
        signal,
        advice: advice(signal).into(),
        providers,
        source: source.into(),
        blocking: false,
    }
}

pub fn advice(signal: Signal) -> &'static str {
    match signal {
        Signal::Green => "Quota is loose: parallel waves or a frontier model are fine.",
        Signal::Yellow => "Quota is getting tight: open the X-ray of the running wave before dispatching more.",
        Signal::Red => "Do not dispatch new API waves now. Go Free Surf (zero cost), collect QA tags for the next reset, or hand the wave to a local model.",
        Signal::Unknown => "No usage reading: the arbiter cannot advise. Dispatch is never blocked.",
    }
}

pub fn read(path: &str) -> Energy {
    match std::fs::read_to_string(path)
        .ok()
        .and_then(|t| serde_json::from_str::<Value>(&t).ok())
    {
        Some(v) => evaluate(&v, path),
        None => evaluate(&Value::Null, path),
    }
}
