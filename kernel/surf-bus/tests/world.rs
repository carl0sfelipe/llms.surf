//! Acceptance mechanisms for PRD v2.0 Phase 1 (section 11).

use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use surf_bus::bus::{self, State};
use surf_bus::energy::{self, Signal};
use surf_bus::http::{self, Config};
use surf_bus::semantic::{Kind, Translator};

fn ev(ty: &str, extra: Value) -> Value {
    let mut v =
        json!({"v": 1, "ts": "2026-12-20T12:00:00.000000+00:00", "run_id": "r1", "type": ty});
    v.as_object_mut()
        .unwrap()
        .extend(extra.as_object().unwrap().clone());
    v
}

fn kinds(t: &mut Translator, v: Value) -> Vec<Kind> {
    t.translate(&v).into_iter().map(|d| d.kind).collect()
}

#[test]
fn run_lifecycle_maps_to_the_canonical_world() {
    let mut t = Translator::new();
    assert_eq!(
        kinds(
            &mut t,
            ev("run_started", json!({"task": "x", "model_id": "glm"}))
        ),
        vec![Kind::Wave, Kind::Swell]
    );
    assert_eq!(
        kinds(&mut t, ev("attempt_started", json!({"attempt": "1"}))),
        vec![Kind::TubeIn]
    );
    assert_eq!(
        kinds(&mut t, ev("oracle_result", json!({"exit": "1"}))),
        vec![Kind::Wipeout]
    );
    assert_eq!(
        kinds(&mut t, ev("oracle_result", json!({"exit": "0"}))),
        Vec::<Kind>::new()
    );
    assert_eq!(
        kinds(&mut t, ev("attempt_started", json!({"attempt": "2"}))),
        vec![Kind::Rescue, Kind::TubeIn]
    );
    assert_eq!(
        kinds(&mut t, ev("run_finished", json!({"status": "pass"}))),
        vec![Kind::Arrival]
    );
    assert_eq!(
        kinds(&mut t, ev("run_finished", json!({"status": "fail"}))),
        vec![Kind::Wipeout]
    );
    assert_eq!(
        kinds(&mut t, ev("owner_question", json!({}))),
        vec![Kind::DeepSurfAlert]
    );
}

#[test]
fn unknown_event_types_never_break_the_world() {
    let mut t = Translator::new();
    assert!(t
        .translate(&ev("a_type_from_the_future", json!({"x": 1})))
        .is_empty());
    assert!(t.translate(&json!("not even an object")).is_empty());
}

#[test]
fn three_identical_tool_calls_raise_deep_surf_once() {
    let mut t = Translator::new();
    let call = ev(
        "tool_call",
        json!({"tool": "bash", "input": {"command": "make test"}}),
    );
    let mut alerts = 0;
    for _ in 0..5 {
        alerts += kinds(&mut t, call.clone())
            .iter()
            .filter(|k| **k == Kind::DeepSurfAlert)
            .count();
    }
    assert_eq!(alerts, 1);
    let other = ev(
        "tool_call",
        json!({"tool": "bash", "input": {"command": "ls"}}),
    );
    assert!(!kinds(&mut t, other).contains(&Kind::DeepSurfAlert));
}

#[test]
fn wind_follows_tool_call_rate() {
    let mut t = Translator::new();
    let mut winds = Vec::new();
    for i in 0..20 {
        let v = ev(
            "tool_call",
            json!({"tool": "read", "ts": format!("2026-12-20T12:00:{:02}.000000+00:00", i), "input": {"n": i}}),
        );
        for d in t.translate(&v) {
            if d.kind == Kind::Wind {
                winds.push(d.attrs["bucket"].as_str().unwrap().to_string());
            }
        }
    }
    assert_eq!(winds, vec!["calm", "breeze", "offshore"]);
}

#[test]
fn timestamps_parse_with_offsets() {
    let a = surf_bus::semantic::parse_ts("2026-12-20T12:00:00.5+00:00").unwrap();
    let b = surf_bus::semantic::parse_ts("2026-12-20T09:00:00.5-03:00").unwrap();
    assert_eq!(a, b);
    assert_eq!(
        surf_bus::semantic::parse_ts("1970-01-01T00:00:00Z"),
        Some(0.0)
    );
}

#[test]
fn energy_is_advice_never_a_block() {
    let snap = |r: &[Option<f64>]| json!({"ranking": r.iter().map(|x| json!({"name": "p", "remaining_percent": x})).collect::<Vec<_>>()});
    assert_eq!(
        energy::evaluate(&snap(&[Some(80.0), Some(60.0)]), "t").signal,
        Signal::Green
    );
    assert_eq!(
        energy::evaluate(&snap(&[Some(80.0), Some(20.0)]), "t").signal,
        Signal::Yellow
    );
    let red = energy::evaluate(&snap(&[Some(10.0), Some(20.0)]), "t");
    assert_eq!(red.signal, Signal::Red);
    assert!(red.advice.contains("Free Surf"));
    assert!(!red.blocking);
    assert_eq!(energy::evaluate(&json!({}), "t").signal, Signal::Unknown);
    let exhausted =
        json!({"ranking": [{"name": "c", "remaining_percent": 64.0, "session_exhausted": true}]});
    assert_eq!(
        energy::evaluate(&exhausted, "t").providers[0].signal,
        Signal::Red
    );
}

#[test]
fn streamer_mask_hides_home_and_credentials() {
    let m = surf_bus::mask::mask(
        "open /home/alice/x.rs token=abcdef1234567890xyz sk-ant-abcdefghijklmnop ok",
        "/home/alice",
    );
    assert!(m.contains("~/x.rs"), "{m}");
    assert!(!m.contains("/home/alice"));
    assert!(!m.contains("abcdef1234567890xyz"), "{m}");
    assert!(!m.contains("sk-ant-abcdefghijklmnop"), "{m}");
    assert!(m.ends_with(" ok"));
}

fn tmpdir(name: &str) -> PathBuf {
    let d = std::env::temp_dir().join(format!("surf-bus-test-{name}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(d.join(".dispatch/logs")).unwrap();
    d
}

fn start(dir: &std::path::Path) -> (String, Arc<Mutex<State>>) {
    let state = Arc::new(Mutex::new(State::default()));
    bus::spawn_tail(
        state.clone(),
        vec![dir.to_path_buf()],
        2,
        Duration::from_millis(2),
        None,
        None,
    );
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let addr = listener.local_addr().unwrap().to_string();
    let cfg = Config {
        web_dir: PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("web"),
        qa_dir: dir.join("qa"),
        energy_path: "/nonexistent".into(),
        streamer: false,
        git: false,
        atlas: None,
    };
    let st = state.clone();
    std::thread::spawn(move || http::serve(listener, st, cfg));
    let deadline = Instant::now() + Duration::from_secs(10);
    while state.lock().unwrap().source_count() == 0 {
        assert!(
            Instant::now() < deadline,
            "bus never discovered the events file"
        );
        std::thread::sleep(Duration::from_millis(5));
    }
    (addr, state)
}

fn append(file: &PathBuf, line: &str) {
    let mut f = std::fs::OpenOptions::new()
        .append(true)
        .create(true)
        .open(file)
        .unwrap();
    writeln!(f, "{line}").unwrap();
}

fn request(addr: &str, method: &str, path: &str, body: &str) -> (String, String) {
    let mut s = TcpStream::connect(addr).unwrap();
    write!(
        s,
        "{method} {path} HTTP/1.1\r\nHost: {addr}\r\nContent-Length: {}\r\n\r\n{body}",
        body.len()
    )
    .unwrap();
    let mut out = String::new();
    s.read_to_string(&mut out).unwrap();
    let (head, body) = out.split_once("\r\n\r\n").unwrap();
    (head.to_string(), body.to_string())
}

/// DoD: the kernel emits to the browser in real time with < 25 ms (local).
/// Measured from append() on the events file to the SSE frame on the socket.
#[test]
fn append_to_sse_latency_p95_under_25ms() {
    let dir = tmpdir("latency");
    let file = dir.join(".dispatch/logs/events.jsonl");
    std::fs::write(&file, "").unwrap();
    let (addr, _state) = start(&dir);
    let mut s = TcpStream::connect(&addr).unwrap();
    write!(s, "GET /events HTTP/1.1\r\nHost: {addr}\r\n\r\n").unwrap();
    s.set_read_timeout(Some(Duration::from_secs(5))).unwrap();
    let mut r = BufReader::new(s);
    let mut line = String::new();
    while line.trim() != "retry: 1000" {
        line.clear();
        r.read_line(&mut line).unwrap();
    }
    let mut lat = Vec::new();
    for i in 0..60 {
        let t0 = Instant::now();
        append(&file, &json!({"v":1,"ts": surf_bus::qa::iso_now(),"run_id":"lat","type":"tool_call","tool":"read","input":{"i":i}}).to_string());
        loop {
            line.clear();
            r.read_line(&mut line).unwrap();
            if line.starts_with("data:") && line.contains("\"maneuver\"") {
                break;
            }
        }
        lat.push(t0.elapsed().as_secs_f64() * 1000.0);
        std::thread::sleep(Duration::from_millis(3));
    }
    lat.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let p95 = lat[(lat.len() * 95) / 100 - 1];
    eprintln!(
        "append->SSE latency p50={:.2}ms p95={:.2}ms",
        lat[lat.len() / 2],
        p95
    );
    assert!(p95 < 25.0, "p95 {p95:.2} ms");
}

/// DoD: a QA tag is saved with zero tokens and shows up as a world event.
#[test]
fn qa_tag_is_saved_with_zero_tokens() {
    let dir = tmpdir("qa");
    std::fs::write(dir.join(".dispatch/logs/events.jsonl"), "").unwrap();
    let (addr, state) = start(&dir);
    let body = json!({"kind": "bug", "note": "board clips through the wave", "world": "surf", "state": {"x": 1.5},
        "screenshot": "data:image/png;base64,iVBORw0KGgo="}).to_string();
    let (head, resp) = request(&addr, "POST", "/qa", &body);
    assert!(head.starts_with("HTTP/1.1 201"), "{head}\n{resp}");
    let v: Value = serde_json::from_str(&resp).unwrap();
    assert_eq!(v["tokens_spent"], 0);
    let saved = std::fs::read_to_string(dir.join("qa/qa-tags.jsonl")).unwrap();
    assert!(saved.contains("board clips through the wave"));
    assert!(std::fs::read(v["screenshot_file"].as_str().unwrap())
        .unwrap()
        .starts_with(&[0x89, b'P', b'N', b'G']));
    assert_eq!(state.lock().unwrap().count(Kind::QaTag), 1);
    let (bad, _) = request(&addr, "POST", "/qa", &json!({"kind": "rant"}).to_string());
    assert!(bad.starts_with("HTTP/1.1 400"));
}

/// DoD: clicking a wipeout opens the X-ray with the real log and cost.
#[test]
fn xray_returns_the_raw_truth_of_a_wipeout() {
    let dir = tmpdir("xray");
    let file = dir.join(".dispatch/logs/events.jsonl");
    let lines = [
        json!({"v":1,"ts":"2026-12-20T12:00:00+00:00","run_id":"rx","type":"run_started","task":"fix-bug","model_id":"glm-5"}),
        json!({"v":1,"ts":"2026-12-20T12:00:01+00:00","run_id":"rx","type":"tool_call","tool":"bash","detail":"[bash] cargo test","input":{"command":"cargo test"}}),
        json!({"v":1,"ts":"2026-12-20T12:00:05+00:00","run_id":"rx","type":"oracle_result","exit":"1","attempt":"1"}),
        json!({"v":1,"ts":"2026-12-20T12:00:06+00:00","run_id":"rx","type":"metric","model_id":"glm-5","estimated_cost":"0.012","flash_work_s":"5"}),
    ];
    std::fs::write(
        &file,
        lines
            .iter()
            .map(|l| l.to_string() + "\n")
            .collect::<String>(),
    )
    .unwrap();
    let (addr, state) = start(&dir);
    let deadline = Instant::now() + Duration::from_secs(5);
    while state.lock().unwrap().count(Kind::Wipeout) == 0 {
        assert!(Instant::now() < deadline);
        std::thread::sleep(Duration::from_millis(5));
    }
    let (head, body) = request(&addr, "GET", "/xray/rx", "");
    assert!(head.starts_with("HTTP/1.1 200"), "{head}");
    let x: Value = serde_json::from_str(&body).unwrap();
    assert_eq!(x["model"], "glm-5");
    assert_eq!(x["cost"]["estimated_cost"], "0.012");
    assert_eq!(x["last_tool_call"]["tool"], "bash");
    assert_eq!(x["oracle"][0]["exit"], "1");
    assert_eq!(x["raw_events"].as_array().unwrap().len(), 4);
    assert!(x["summary"].as_str().unwrap().contains("1 failed oracle"));
    let (missing, _) = request(&addr, "GET", "/xray/nope", "");
    assert!(missing.starts_with("HTTP/1.1 404"));
}

#[test]
fn static_files_refuse_path_traversal() {
    let dir = tmpdir("static");
    std::fs::write(dir.join(".dispatch/logs/events.jsonl"), "").unwrap();
    let (addr, _) = start(&dir);
    let (ok, _) = request(&addr, "GET", "/", "");
    assert!(ok.starts_with("HTTP/1.1 200"));
    let (no, _) = request(&addr, "GET", "/../Cargo.toml", "");
    assert!(no.starts_with("HTTP/1.1 403"));
}

/// FR-A3: interventions go through the HITL inbox the runners already read.
#[test]
fn deep_surf_intervention_writes_the_run_inbox() {
    let dir = tmpdir("intervene");
    let file = dir.join(".dispatch/logs/events.jsonl");
    std::fs::write(&file, json!({"v":1,"ts":"2026-12-20T12:00:00+00:00","run_id":"ri-1","type":"run_started","task":"t"}).to_string() + "\n").unwrap();
    let (addr, state) = start(&dir);
    let deadline = Instant::now() + Duration::from_secs(5);
    while state.lock().unwrap().count(Kind::Wave) == 0 {
        assert!(Instant::now() < deadline);
        std::thread::sleep(Duration::from_millis(5));
    }
    let (h, _) = request(
        &addr,
        "POST",
        "/intervene",
        &json!({"run_id": "ri-1", "action": "orient", "text": "use the existing helper"})
            .to_string(),
    );
    assert!(h.starts_with("HTTP/1.1 200"), "{h}");
    let inbox = dir.join(".dispatch/logs/inbox");
    assert!(std::fs::read_to_string(inbox.join("ri-1.jsonl"))
        .unwrap()
        .contains("use the existing helper"));
    assert!(!inbox.join("ri-1.interrupt").exists());
    let (h, _) = request(
        &addr,
        "POST",
        "/intervene",
        &json!({"run_id": "ri-1", "action": "pause"}).to_string(),
    );
    assert!(h.starts_with("HTTP/1.1 200"));
    assert!(inbox.join("ri-1.interrupt").exists());
    let (h, _) = request(
        &addr,
        "POST",
        "/intervene",
        &json!({"run_id": "ghost", "action": "pause"}).to_string(),
    );
    assert!(h.starts_with("HTTP/1.1 400"));
    let (h, _) = request(
        &addr,
        "POST",
        "/intervene",
        &json!({"run_id": "ri-1", "action": "rm -rf"}).to_string(),
    );
    assert!(h.starts_with("HTTP/1.1 400"));
}

/// The X-ray diff shows files the agent created, and never touches the real index.
#[test]
fn xray_diff_includes_new_files_without_touching_the_index() {
    let dir = tmpdir("diff");
    let git = |args: &[&str]| {
        assert!(std::process::Command::new("git")
            .arg("-C")
            .arg(&dir)
            .args(args)
            .status()
            .unwrap()
            .success())
    };
    git(&["init", "-q"]);
    std::fs::write(dir.join(".gitignore"), ".dispatch/\n").unwrap();
    std::fs::write(dir.join("a.txt"), "one\n").unwrap();
    git(&["add", "-A"]);
    git(&[
        "-c",
        "user.email=t@t",
        "-c",
        "user.name=t",
        "commit",
        "-qm",
        "init",
    ]);
    std::fs::write(dir.join("a.txt"), "two\n").unwrap();
    std::fs::write(dir.join("new.py"), "print('new')\n").unwrap();
    let (stat, diff) = surf_bus::xray::worktree_diff(&dir);
    assert!(stat.contains("new.py") && stat.contains("a.txt"), "{stat}");
    assert!(
        diff.contains("+print('new')") && diff.contains("+two"),
        "{diff}"
    );
    let status = std::process::Command::new("git")
        .arg("-C")
        .arg(&dir)
        .args(["status", "--porcelain"])
        .output()
        .unwrap();
    assert!(
        String::from_utf8_lossy(&status.stdout).contains("?? new.py"),
        "real index was touched"
    );
}

/// Real tokens: the X-ray reads opencode's own session row (read-only).
#[test]
fn xray_reads_real_opencode_tokens() {
    let dir = tmpdir("tokens");
    let logs = dir.join(".dispatch/logs");
    std::fs::create_dir_all(logs.join("inbox")).unwrap();
    std::fs::write(logs.join("inbox/rt.opencode-session"), "ses_test123\n").unwrap();
    let db = dir.join("oc.db");
    let sql = "create table session_v2(id text, tokens_input int, tokens_output int, tokens_reasoning int, tokens_cache_read int, tokens_cache_write int, cost real, time_created int, time_updated int); insert into session_v2 values('ses_test123', 1000, 300, 100, 50, 0, 0.0, 1000, 11000);";
    assert!(std::process::Command::new("sqlite3")
        .arg(&db)
        .arg(sql)
        .status()
        .unwrap()
        .success());
    std::env::set_var("OPENCODE_DB", &db);
    let t = surf_bus::xray::opencode_tokens(&logs.join("events.jsonl"), "rt").unwrap();
    assert_eq!(t["input"], 1000.0);
    assert_eq!(t["tok_s"], 40.0);
    std::fs::write(
        logs.join("inbox/bad.opencode-session"),
        "x'; drop table session_v2; --",
    )
    .unwrap();
    assert!(surf_bus::xray::opencode_tokens(&logs.join("events.jsonl"), "bad").is_none());
}
