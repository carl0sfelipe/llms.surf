//! QA tags (FR-C2): B = bug, I = idea. Captured from the browser and written
//! to a local append-only queue. No model is called: the cost is zero tokens.

use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::io::Write;
use std::path::Path;

/// Largest screenshot accepted (decoded data URL bytes, roughly).
pub const MAX_SHOT_BYTES: usize = 2_000_000;

#[derive(Debug, Deserialize)]
pub struct TagIn {
    pub kind: String,
    #[serde(default)]
    pub note: String,
    #[serde(default)]
    pub world: String,
    #[serde(default)]
    pub run_id: String,
    #[serde(default)]
    pub state: Value,
    #[serde(default)]
    pub screenshot: String,
}

#[derive(Debug, Serialize)]
pub struct TagOut {
    pub id: String,
    pub ts: String,
    pub kind: String,
    pub note: String,
    pub world: String,
    pub run_id: String,
    pub state: Value,
    pub screenshot_file: String,
    pub tokens_spent: u32,
}

pub fn iso_now() -> String {
    let us = crate::bus::now_us();
    let secs = (us / 1_000_000) as i64;
    let (days, rem) = (secs.div_euclid(86400), secs.rem_euclid(86400));
    // Civil from days (Howard Hinnant).
    let z = days + 719468;
    let era = z.div_euclid(146097);
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = yoe + era * 400 + if m <= 2 { 1 } else { 0 };
    format!(
        "{y:04}-{m:02}-{d:02}T{:02}:{:02}:{:02}.{:06}+00:00",
        rem / 3600,
        rem % 3600 / 60,
        rem % 60,
        us % 1_000_000
    )
}

pub fn validate(t: &TagIn) -> Result<(), String> {
    if t.kind != "bug" && t.kind != "idea" {
        return Err("kind must be bug or idea".into());
    }
    if t.note.chars().count() > 2000 {
        return Err("note is longer than 2000 characters".into());
    }
    if !t.screenshot.is_empty() && !t.screenshot.starts_with("data:image/") {
        return Err("screenshot must be an image data URL".into());
    }
    if t.screenshot.len() * 3 / 4 > MAX_SHOT_BYTES {
        return Err("screenshot is too large".into());
    }
    Ok(())
}

fn b64_decode(s: &str) -> Option<Vec<u8>> {
    let val = |c: u8| -> Option<u32> {
        Some(match c {
            b'A'..=b'Z' => c - b'A',
            b'a'..=b'z' => c - b'a' + 26,
            b'0'..=b'9' => c - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            _ => return None,
        } as u32)
    };
    let bytes: Vec<u8> = s
        .bytes()
        .filter(|c| *c != b'=' && !c.is_ascii_whitespace())
        .collect();
    let mut out = Vec::with_capacity(bytes.len() * 3 / 4);
    for chunk in bytes.chunks(4) {
        let mut n = 0u32;
        for (i, c) in chunk.iter().enumerate() {
            n |= val(*c)? << (18 - 6 * i);
        }
        let take = chunk.len().saturating_sub(1);
        for i in 0..take {
            out.push((n >> (16 - 8 * i)) as u8);
        }
    }
    Some(out)
}

/// Append the tag to `<dir>/qa-tags.jsonl`; a screenshot goes next to it.
pub fn save(dir: &Path, t: TagIn) -> Result<TagOut, String> {
    validate(&t)?;
    std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    let ts = iso_now();
    let id = format!("qa-{}", crate::bus::now_us());
    let mut screenshot_file = String::new();
    if let Some((head, data)) = t.screenshot.split_once(',') {
        let ext = if head.contains("jpeg") { "jpg" } else { "png" };
        let bytes = b64_decode(data).ok_or("screenshot is not valid base64")?;
        let p = dir.join(format!("{id}.{ext}"));
        std::fs::write(&p, bytes).map_err(|e| e.to_string())?;
        screenshot_file = p.display().to_string();
    }
    let out = TagOut {
        id,
        ts,
        kind: t.kind,
        note: t.note,
        world: t.world,
        run_id: t.run_id,
        state: t.state,
        screenshot_file,
        tokens_spent: 0,
    };
    let mut f = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(dir.join("qa-tags.jsonl"))
        .map_err(|e| e.to_string())?;
    writeln!(
        f,
        "{}",
        serde_json::to_string(&out).map_err(|e| e.to_string())?
    )
    .map_err(|e| e.to_string())?;
    Ok(out)
}

pub fn list(dir: &Path, limit: usize) -> Vec<Value> {
    let all: Vec<Value> = std::fs::read_to_string(dir.join("qa-tags.jsonl"))
        .unwrap_or_default()
        .lines()
        .filter_map(|l| serde_json::from_str(l).ok())
        .collect();
    all[all.len().saturating_sub(limit)..].to_vec()
}
