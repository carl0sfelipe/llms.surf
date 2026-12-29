//! surf-bus: the semantic event bus of llms.surf v2.0 (PRD layer 6).
//!
//! Dispatch runs already write `.dispatch/logs/events.jsonl`. This crate tails
//! those files, translates each raw line into world events (wave, swell, wind,
//! maneuver, tube, wipeout, rescue, arrival), and serves them to the browser
//! over Server-Sent Events. Every world event points back to its raw line, so
//! the X-ray can always show the technical truth behind the metaphor.

pub mod bus;
pub mod energy;
pub mod http;
pub mod mask;
pub mod qa;
pub mod semantic;
pub mod xray;
