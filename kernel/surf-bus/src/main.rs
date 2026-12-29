//! surf-bus CLI.
//!
//!   surf-bus [--addr 127.0.0.1:9940] [--root DIR]... [--events FILE]...
//!            [--depth 5] [--since-hours 24] [--tick-ms 5] [--streamer]
//!            [--energy FILE] [--qa-dir DIR] [--web DIR] [--atlas FILE] [--no-git]

use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use surf_bus::bus::{self, State};
use surf_bus::http::{self, Config};

fn usage() -> ! {
    eprintln!(
        "usage: surf-bus [--addr HOST:PORT] [--root DIR]... [--events FILE]... [--depth N] [--since-hours H] [--tick-ms MS] [--streamer] [--energy FILE] [--qa-dir DIR] [--web DIR] [--atlas FILE] [--no-git]"
    );
    std::process::exit(2)
}

fn main() {
    let home = PathBuf::from(std::env::var("HOME").unwrap_or_else(|_| ".".into()));
    let mut addr = "127.0.0.1:9940".to_string();
    let mut roots: Vec<PathBuf> = Vec::new();
    let mut files: Vec<PathBuf> = Vec::new();
    let mut depth = 5usize;
    let mut since_hours = 24.0f64;
    let mut tick_ms = 5u64;
    let mut streamer = false;
    let mut git = true;
    let mut energy = "/data/inference/usage/latest.json".to_string();
    let mut qa_dir = home.join(".local/state/llms-surf/qa");
    let mut web = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("web");
    let mut atlas: Option<PathBuf> = None;
    let mut args = std::env::args().skip(1);
    while let Some(a) = args.next() {
        let mut val = || args.next().unwrap_or_else(|| usage());
        match a.as_str() {
            "--addr" => addr = val(),
            "--root" => roots.push(PathBuf::from(val())),
            "--events" => files.push(PathBuf::from(val())),
            "--depth" => depth = val().parse().unwrap_or_else(|_| usage()),
            "--since-hours" => since_hours = val().parse().unwrap_or_else(|_| usage()),
            "--tick-ms" => tick_ms = val().parse().unwrap_or_else(|_| usage()),
            "--energy" => energy = val(),
            "--qa-dir" => qa_dir = PathBuf::from(val()),
            "--atlas" => atlas = Some(PathBuf::from(val())),
            "--web" => web = PathBuf::from(val()),
            "--streamer" => streamer = true,
            "--no-git" => git = false,
            "-h" | "--help" => usage(),
            _ => usage(),
        }
    }
    if roots.is_empty() && files.is_empty() {
        roots.push(std::env::current_dir().unwrap_or_else(|_| ".".into()));
    }
    let mut state = State::default();
    state.publish_after = bus::now_us() as f64 / 1e6 - since_hours * 3600.0;
    for f in &files {
        state.add_source(f);
    }
    let state = Arc::new(Mutex::new(state));
    bus::spawn_tail(
        state.clone(),
        roots.clone(),
        depth,
        Duration::from_millis(tick_ms),
        Some(energy.clone()),
        None,
    );
    let listener = std::net::TcpListener::bind(&addr).unwrap_or_else(|e| {
        eprintln!("surf-bus: cannot bind {addr}: {e}");
        std::process::exit(1)
    });
    eprintln!(
        "surf-bus: world at http://{addr}/  (roots={roots:?}, files={}, streamer={streamer})",
        files.len()
    );
    http::serve(
        listener,
        state,
        Config {
            web_dir: web,
            qa_dir,
            energy_path: energy,
            streamer,
            git,
            atlas,
        },
    );
}
