//! Exact record of what the agent did on the screen, for drawing a cursor onto
//! a screen recording afterwards (`/debug/trace`). Every touch is stored with
//! its coordinates (in points) and the phone's clock at start and end, so it
//! lines up with a recording made on the same phone. Kept in memory only.
use std::collections::VecDeque;
use std::sync::Mutex;

use serde_json::{json, Value};

const MAX: usize = 4000;

static EVENTS: Mutex<VecDeque<Value>> = Mutex::new(VecDeque::new());
static SCREEN: Mutex<(i64, i64)> = Mutex::new((0, 0));

pub fn now() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

fn push(v: Value) {
    let mut g = EVENTS.lock().unwrap();
    if g.len() >= MAX {
        g.pop_front();
    }
    g.push_back(v);
}

/// A touch: `kind` is tap, double_tap, long_press, drag or flick. `to` is set for moves.
pub fn touch(kind: &str, from: (f64, f64), to: Option<(f64, f64)>, t0: f64, ok: bool) {
    let mut v = json!({"kind": kind, "x": from.0, "y": from.1, "t0": t0, "t1": now(), "ok": ok});
    if let Some((x, y)) = to {
        v["x2"] = json!(x);
        v["y2"] = json!(y);
    }
    push(v);
}

/// Something without a position: typing, opening an app or link, a button.
pub fn other(kind: &str, text: &str, t0: f64) {
    push(json!({"kind": kind, "text": text.chars().take(80).collect::<String>(), "t0": t0, "t1": now()}));
}

/// The one-line summary of a finished tool call ("tap \"Buy Now\" at (200, 640)").
pub fn label(text: &str, w: i64, h: i64) {
    if w > 0 && h > 0 {
        *SCREEN.lock().unwrap() = (w, h);
    }
    push(json!({"kind": "label", "text": text.chars().take(120).collect::<String>(), "t0": now(), "t1": now()}));
}

/// Events at or after `since` (unix seconds), plus the screen size in points.
pub fn dump(since: f64) -> Value {
    let g = EVENTS.lock().unwrap();
    let (w, h) = *SCREEN.lock().unwrap();
    json!({"screen": {"w": w, "h": h}, "now": now(),
           "events": g.iter().filter(|e| e["t1"].as_f64().unwrap_or(0.0) >= since).cloned().collect::<Vec<_>>()})
}
