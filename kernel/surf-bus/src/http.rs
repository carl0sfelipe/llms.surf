//! Minimal HTTP/1.1 server on std only (no new dependencies): static world
//! files, SSE stream, X-ray, energy and QA tag endpoints. Binds to loopback
//! by default; the world is local-first.

use crate::bus::Shared;
use crate::semantic::{Draft, Kind, WorldEvent};
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::mpsc::{sync_channel, RecvTimeoutError};
use std::time::Duration;

/// Largest request body accepted (QA tag with a screenshot).
pub const MAX_BODY: usize = 3_000_000;

#[derive(Clone)]
pub struct Config {
    pub web_dir: PathBuf,
    pub qa_dir: PathBuf,
    pub energy_path: String,
    pub streamer: bool,
    pub git: bool,
    pub atlas: Option<PathBuf>,
}

pub struct Request {
    pub method: String,
    pub path: String,
    pub query: String,
    pub headers: Vec<(String, String)>,
    pub body: Vec<u8>,
}

impl Request {
    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case(name))
            .map(|(_, v)| v.as_str())
    }
    pub fn param(&self, name: &str) -> Option<&str> {
        self.query
            .split('&')
            .filter_map(|kv| kv.split_once('='))
            .find(|(k, _)| *k == name)
            .map(|(_, v)| v)
    }
}

pub fn read_request(stream: &mut TcpStream) -> Option<Request> {
    let mut reader = BufReader::new(stream.try_clone().ok()?);
    let mut line = String::new();
    reader.read_line(&mut line).ok()?;
    let mut parts = line.split_whitespace();
    let method = parts.next()?.to_string();
    let target = parts.next()?.to_string();
    let (path, query) = target
        .split_once('?')
        .map(|(p, q)| (p.to_string(), q.to_string()))
        .unwrap_or((target, String::new()));
    let mut headers = Vec::new();
    loop {
        let mut h = String::new();
        if reader.read_line(&mut h).ok()? == 0 || h.trim().is_empty() {
            break;
        }
        if let Some((k, v)) = h.split_once(':') {
            headers.push((k.trim().to_string(), v.trim().to_string()));
        }
    }
    let len: usize = headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("content-length"))
        .and_then(|(_, v)| v.parse().ok())
        .unwrap_or(0);
    if len > MAX_BODY {
        return None;
    }
    let mut body = vec![0; len];
    reader.read_exact(&mut body).ok()?;
    Some(Request {
        method,
        path,
        query,
        headers,
        body,
    })
}

fn respond(stream: &mut TcpStream, status: &str, ctype: &str, body: &[u8]) {
    let head = format!(
        "HTTP/1.1 {status}\r\nContent-Type: {ctype}\r\nContent-Length: {}\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n",
        body.len()
    );
    let _ = stream.write_all(head.as_bytes());
    let _ = stream.write_all(body);
}

fn json_out(stream: &mut TcpStream, status: &str, v: &Value, cfg: &Config) {
    let text = serde_json::to_string(v).unwrap_or_else(|_| "{}".into());
    let text = if cfg.streamer {
        crate::mask::mask(&text, &crate::mask::home())
    } else {
        text
    };
    respond(
        stream,
        status,
        "application/json; charset=utf-8",
        text.as_bytes(),
    );
}

fn content_type(path: &str) -> &'static str {
    match path.rsplit('.').next() {
        Some("html") => "text/html; charset=utf-8",
        Some("js") => "text/javascript; charset=utf-8",
        Some("css") => "text/css; charset=utf-8",
        Some("json") => "application/json",
        Some("svg") => "image/svg+xml",
        Some("png") => "image/png",
        Some("glb") => "model/gltf-binary",
        _ => "application/octet-stream",
    }
}

fn serve_static(stream: &mut TcpStream, cfg: &Config, path: &str) {
    let rel = if path == "/" {
        "index.html"
    } else {
        path.trim_start_matches('/')
    };
    if rel
        .split('/')
        .any(|seg| seg == ".." || seg.starts_with('.'))
    {
        return respond(stream, "403 Forbidden", "text/plain", b"forbidden");
    }
    match std::fs::read(cfg.web_dir.join(rel)) {
        Ok(bytes) => respond(stream, "200 OK", content_type(rel), &bytes),
        Err(_) => respond(stream, "404 Not Found", "text/plain", b"not found"),
    }
}

fn sse_frame(ev: &WorldEvent, cfg: &Config) -> String {
    let data = serde_json::to_string(ev).unwrap_or_default();
    let data = if cfg.streamer {
        crate::mask::mask(&data, &crate::mask::home())
    } else {
        data
    };
    format!("id: {}\nevent: world\ndata: {}\n\n", ev.seq, data)
}

fn serve_sse(mut stream: TcpStream, state: Shared, cfg: &Config, req: &Request) {
    let last: u64 = req
        .header("Last-Event-ID")
        .or(req.param("since"))
        .and_then(|v| v.parse().ok())
        .unwrap_or(0);
    let replay_limit: usize = req
        .param("replay")
        .and_then(|v| v.parse().ok())
        .unwrap_or(400);
    let (tx, rx) = sync_channel::<WorldEvent>(4096);
    let backlog = {
        let mut st = state.lock().unwrap_or_else(|p| p.into_inner());
        st.subscribe(tx);
        let all = st.since(last);
        let skip = all.len().saturating_sub(replay_limit);
        all[skip..].to_vec()
    };
    let _ = stream.set_nodelay(true);
    let head = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-store\r\nConnection: keep-alive\r\nX-Accel-Buffering: no\r\n\r\nretry: 1000\n\n";
    if stream.write_all(head.as_bytes()).is_err() {
        return;
    }
    let mut seen = last;
    for ev in backlog {
        seen = ev.seq;
        let frame = sse_frame(&ev, cfg).replacen("event: world", "event: replay", 1);
        if stream.write_all(frame.as_bytes()).is_err() {
            return;
        }
    }
    loop {
        match rx.recv_timeout(Duration::from_secs(15)) {
            Ok(ev) if ev.seq > seen => {
                seen = ev.seq;
                if stream.write_all(sse_frame(&ev, cfg).as_bytes()).is_err() {
                    return;
                }
            }
            Ok(_) => {}
            Err(RecvTimeoutError::Timeout) => {
                if stream.write_all(b": ping\n\n").is_err() {
                    return;
                }
            }
            Err(RecvTimeoutError::Disconnected) => return,
        }
    }
}

fn runs(state: &Shared) -> Value {
    let st = state.lock().unwrap_or_else(|p| p.into_inner());
    let mut out: Vec<Value> = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for ev in st.history.iter().rev() {
        if ev.run_id.is_empty() || !seen.insert(ev.run_id.clone()) {
            continue;
        }
        out.push(
            json!({"run_id": ev.run_id, "last_kind": ev.kind, "last_label": ev.label, "ts": ev.ts}),
        );
    }
    json!({"runs": out, "sources": st.source_count()})
}

/// Browsers send Origin on cross-site POSTs; refuse anything not from us.
fn same_origin(req: &Request) -> bool {
    let host = req.header("Host").unwrap_or("");
    req.header("Origin")
        .map(|o| o.ends_with(&format!("//{host}")))
        .unwrap_or(true)
}

/// Deep Surf intervention (FR-A3) through the HITL inbox the runners already
/// read: orient = queue a message for the next attempt; pause = queue it and
/// touch the interrupt file; take_over = only tells how, writes nothing.
pub fn intervene(
    events_file: &std::path::Path,
    run_id: &str,
    body: &Value,
) -> Result<Value, String> {
    if run_id.is_empty()
        || !run_id
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
    {
        return Err("invalid run_id".into());
    }
    let action = body.get("action").and_then(Value::as_str).unwrap_or("");
    let text = body
        .get("text")
        .and_then(Value::as_str)
        .unwrap_or("")
        .trim()
        .to_string();
    let workdir = crate::xray::workdir_of(events_file).ok_or("no workdir")?;
    if action == "take_over" {
        return Ok(
            json!({"ok": true, "action": action, "workdir": workdir.display().to_string(),
            "hint": format!("cd {} && oracfit resume {run_id} \"<your message>\"", workdir.display())}),
        );
    }
    let interrupt = match action {
        "orient" => false,
        "pause" => true,
        _ => return Err("action must be orient, pause or take_over".into()),
    };
    let text = if text.is_empty() && interrupt {
        "Paused by the owner from the world view. Stop and wait for guidance.".to_string()
    } else {
        text
    };
    if text.is_empty() || text.chars().count() > 4000 {
        return Err("text must have 1..4000 characters".into());
    }
    let inbox = events_file.parent().ok_or("no logs dir")?.join("inbox");
    std::fs::create_dir_all(&inbox).map_err(|e| e.to_string())?;
    let entry = json!({"ts": crate::bus::now_us() as f64 / 1e6, "text": text, "interrupt": interrupt, "via": "surf-bus"});
    let mut f = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(inbox.join(format!("{run_id}.jsonl")))
        .map_err(|e| e.to_string())?;
    writeln!(f, "{entry}").map_err(|e| e.to_string())?;
    if interrupt {
        std::fs::File::create(inbox.join(format!("{run_id}.interrupt")))
            .map_err(|e| e.to_string())?;
    }
    Ok(json!({"ok": true, "action": action, "interrupt": interrupt}))
}

fn handle(mut stream: TcpStream, state: Shared, cfg: Config) {
    let Some(req) = read_request(&mut stream) else {
        return respond(&mut stream, "400 Bad Request", "text/plain", b"bad request");
    };
    match (req.method.as_str(), req.path.as_str()) {
        ("GET", "/events") => serve_sse(stream, state, &cfg, &req),
        ("GET", "/energy") => {
            let e = crate::energy::read(&cfg.energy_path);
            json_out(
                &mut stream,
                "200 OK",
                &serde_json::to_value(e).unwrap_or(Value::Null),
                &cfg,
            );
        }
        ("GET", "/runs") => json_out(&mut stream, "200 OK", &runs(&state), &cfg),
        ("GET", "/atlas.json") => match cfg
            .atlas
            .as_ref()
            .and_then(|p| std::fs::read_to_string(p).ok())
            .and_then(|t| serde_json::from_str::<Value>(&t).ok())
        {
            Some(v) => json_out(&mut stream, "200 OK", &v, &cfg),
            None => respond(
                &mut stream,
                "404 Not Found",
                "text/plain",
                b"no atlas: start with bin/llms-surf-world",
            ),
        },
        ("GET", "/health") => {
            let st = state.lock().unwrap_or_else(|p| p.into_inner());
            let v = json!({"ok": true, "sources": st.source_count(), "events": st.history.len(), "streamer": cfg.streamer});
            drop(st);
            json_out(&mut stream, "200 OK", &v, &cfg);
        }
        ("GET", p) if p.starts_with("/xray/") => {
            let run_id = &p["/xray/".len()..];
            let file = state
                .lock()
                .unwrap_or_else(|p| p.into_inner())
                .run_files
                .get(run_id)
                .cloned();
            match file {
                Some(f) => {
                    let x = crate::xray::build(&f, run_id, cfg.git);
                    json_out(
                        &mut stream,
                        "200 OK",
                        &serde_json::to_value(x).unwrap_or(Value::Null),
                        &cfg,
                    );
                }
                None => json_out(
                    &mut stream,
                    "404 Not Found",
                    &json!({"error": "unknown run"}),
                    &cfg,
                ),
            }
        }
        ("GET", "/qa") => json_out(
            &mut stream,
            "200 OK",
            &json!({"tags": crate::qa::list(&cfg.qa_dir, 50)}),
            &cfg,
        ),
        ("POST", "/qa") => {
            if !same_origin(&req) {
                return json_out(
                    &mut stream,
                    "403 Forbidden",
                    &json!({"error": "cross-origin"}),
                    &cfg,
                );
            }
            let parsed =
                serde_json::from_slice::<crate::qa::TagIn>(&req.body).map_err(|e| e.to_string());
            match parsed.and_then(|t| crate::qa::save(&cfg.qa_dir, t)) {
                Ok(tag) => {
                    let mut attrs = serde_json::Map::new();
                    attrs.insert("qa_id".into(), Value::String(tag.id.clone()));
                    attrs.insert("tag_kind".into(), Value::String(tag.kind.clone()));
                    attrs.insert("tokens_spent".into(), json!(0));
                    let label = format!(
                        "QA {}: {}",
                        tag.kind,
                        tag.note.chars().take(60).collect::<String>()
                    );
                    state.lock().unwrap_or_else(|p| p.into_inner()).publish(
                        &tag.run_id,
                        Draft {
                            kind: Kind::QaTag,
                            label,
                            attrs,
                        },
                        "qa_tag",
                    );
                    json_out(
                        &mut stream,
                        "201 Created",
                        &serde_json::to_value(tag).unwrap_or(Value::Null),
                        &cfg,
                    );
                }
                Err(e) => json_out(&mut stream, "400 Bad Request", &json!({"error": e}), &cfg),
            }
        }
        ("POST", "/intervene") => {
            if !same_origin(&req) {
                return json_out(
                    &mut stream,
                    "403 Forbidden",
                    &json!({"error": "cross-origin"}),
                    &cfg,
                );
            }
            let body: Value = serde_json::from_slice(&req.body).unwrap_or(Value::Null);
            let run_id = body.get("run_id").and_then(Value::as_str).unwrap_or("");
            let file = state
                .lock()
                .unwrap_or_else(|p| p.into_inner())
                .run_files
                .get(run_id)
                .cloned();
            let result = match file {
                None => Err("unknown run".to_string()),
                Some(f) => intervene(&f, run_id, &body),
            };
            match result {
                Ok(v) => json_out(&mut stream, "200 OK", &v, &cfg),
                Err(e) => json_out(&mut stream, "400 Bad Request", &json!({"error": e}), &cfg),
            }
        }
        ("GET", p) => serve_static(&mut stream, &cfg, p),
        _ => respond(
            &mut stream,
            "405 Method Not Allowed",
            "text/plain",
            b"method not allowed",
        ),
    }
}

pub fn serve(listener: TcpListener, state: Shared, cfg: Config) {
    for stream in listener.incoming().flatten() {
        let (st, c) = (state.clone(), cfg.clone());
        std::thread::spawn(move || handle(stream, st, c));
    }
}
