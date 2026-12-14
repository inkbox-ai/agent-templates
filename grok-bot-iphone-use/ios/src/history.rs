//! Short memory of what was on screen.
//!
//! While AI control is on, a background task reads the screen's elements about
//! once a second and keeps the distinct states of the last 90 seconds. The
//! `phone_recent` tool answers from this memory, so it returns at once and
//! shows several states in a row (what changed after a tap, a page that was
//! still loading, a banner that came and went). Cleared when control turns off.
use std::collections::{BTreeSet, VecDeque};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use crate::wda::El;
use crate::{device, State};

const KEEP: Duration = Duration::from_secs(90);
const MAX_STATES: usize = 40;
const MAX_ELEMENTS: usize = 120;

pub struct Snap {
    pub seq: u64,
    pub first: Instant,
    pub last: Instant,
    pub app: String,
    pub after: String,
    pub read_ms: u128,
    pub els: Vec<El>,
    key: String,
}

#[derive(Default)]
struct Inner {
    seq: u64,
    snaps: VecDeque<Snap>,
    pending: Vec<String>,
}

#[derive(Default)]
pub struct History {
    inner: Mutex<Inner>,
    wake: tokio::sync::Notify,
}

fn line(el: &El) -> String {
    let kind = el.kind.replace("XCUIElementType", "");
    let t = if !el.label.is_empty() { &el.label } else if !el.name.is_empty() { &el.name } else { &el.value };
    let mut s = format!("{kind} \"{}\"", t.chars().take(70).collect::<String>());
    if !el.value.is_empty() && &el.value != t {
        s.push_str(&format!(" = \"{}\"", el.value.chars().take(40).collect::<String>()));
    }
    s
}

impl History {
    /// An action just happened: label the next new state with it and read the screen soon.
    pub fn note(&self, what: &str) {
        let mut g = self.inner.lock().unwrap();
        if g.pending.len() < 12 {
            g.pending.push(what.to_string());
        }
        drop(g);
        self.wake.notify_one();
    }

    pub fn clear(&self) {
        let mut g = self.inner.lock().unwrap();
        g.snaps.clear();
        g.pending.clear();
    }

    /// Returns true when this is a new state.
    fn push(&self, app: String, els: Vec<El>, read_ms: u128) -> bool {
        // Same texts in the same places = same state (ignores long texts that tick, like timers).
        let key = els.iter().map(|e| format!("{}@{},{}", line(e), e.cx, e.cy)).collect::<Vec<_>>().join("\n");
        let now = Instant::now();
        let mut g = self.inner.lock().unwrap();
        while g.snaps.front().is_some_and(|s| now.duration_since(s.last) > KEEP) || g.snaps.len() >= MAX_STATES {
            g.snaps.pop_front();
        }
        if let Some(last) = g.snaps.back_mut() {
            if last.key == key {
                last.last = now;
                return false;
            }
        }
        g.seq += 1;
        let after = std::mem::take(&mut g.pending).join(", ");
        let seq = g.seq;
        g.snaps.push_back(Snap { seq, first: now, last: now, app, after, read_ms, els, key });
        true
    }

    /// The last `count` distinct states (only those newer than `since`), oldest first.
    /// Older states are shown as what changed; the newest one in full with tap coordinates.
    pub fn render(&self, count: usize, since: u64, full: bool) -> String {
        let g = self.inner.lock().unwrap();
        let now = Instant::now();
        let fresh: Vec<&Snap> = g.snaps.iter().filter(|s| s.seq > since && now.duration_since(s.last) <= KEEP).collect();
        if fresh.is_empty() {
            return if since > 0 {
                format!("No new screen state since #{since}. The screen hasn't changed (or control is off).")
            } else {
                "No screen states remembered yet. States are recorded only while AI control is on; use phone_screenshot or phone_ui_elements first.".into()
            };
        }
        let shown = &fresh[fresh.len().saturating_sub(count.max(1))..];
        let mut out = vec![format!(
            "{} screen state(s), oldest first. Times are seconds ago. Pass since={} next time to get only newer ones.",
            shown.len(),
            shown.last().unwrap().seq
        )];
        let mut prev: Option<BTreeSet<String>> = None;
        for (i, s) in shown.iter().enumerate() {
            let newest = i + 1 == shown.len();
            let (a, b) = (now.duration_since(s.first).as_secs_f32(), now.duration_since(s.last).as_secs_f32());
            let mut head = format!("\n#{} | first seen {a:.1}s ago, last seen {b:.1}s ago | app: {} | read in {} ms", s.seq, if s.app.is_empty() { "?" } else { &s.app }, s.read_ms);
            if !s.after.is_empty() {
                head.push_str(&format!(" | after: {}", s.after));
            }
            out.push(head);
            let set: BTreeSet<String> = s.els.iter().map(line).collect();
            if newest || full {
                out.push(device::format_elements(&s.els));
            } else if let Some(p) = &prev {
                let added: Vec<&String> = set.difference(p).collect();
                let gone: Vec<&String> = p.difference(&set).collect();
                if added.is_empty() && gone.is_empty() {
                    out.push("(same content, moved or scrolled)".into());
                } else if added.len() + gone.len() > 60 {
                    out.push(format!("(different screen) {}", brief(&s.els)));
                } else {
                    out.extend(added.iter().map(|l| format!("+ {l}")));
                    out.extend(gone.iter().map(|l| format!("- {l}")));
                }
            } else {
                out.push(brief(&s.els));
            }
            prev = Some(set);
        }
        out.join("\n")
    }
}

/// One-paragraph version of a screen: its texts in reading order.
fn brief(els: &[El]) -> String {
    let mut seen = BTreeSet::new();
    let mut parts = Vec::new();
    for el in els {
        let t = if !el.label.is_empty() { &el.label } else if !el.value.is_empty() { &el.value } else { &el.name };
        let t: String = t.chars().take(60).collect();
        if !t.is_empty() && seen.insert(t.clone()) {
            parts.push(t);
        }
    }
    let s = parts.join(" | ");
    if s.chars().count() > 1500 { s.chars().take(1500).collect::<String>() + " ..." } else { s }
}

/// Background reader. Runs for the life of the app; idle while control is off.
pub async fn sampler(st: std::sync::Arc<State>) {
    let mut pause = Duration::from_millis(900);
    let mut still = 0u64; // reads in a row that found nothing new
    loop {
        // wake early when an action just happened, after the screen had time to settle
        if tokio::time::timeout(pause, st.history.wake.notified()).await.is_ok() {
            tokio::time::sleep(Duration::from_millis(350)).await;
            still = 0;
        }
        if !st.approvals.is_on() {
            st.history.clear();
            pause = Duration::from_millis(1500);
            continue;
        }
        if crate::engine::starting() || !st.wda_ready.load(std::sync::atomic::Ordering::SeqCst) {
            pause = Duration::from_millis(1500);
            continue;
        }
        // Never read while a tool is using the phone: tools come first.
        let Ok(_guard) = st.device.try_lock() else {
            pause = Duration::from_millis(400);
            continue;
        };
        let t0 = Instant::now();
        match device::ui_elements_app(&st, MAX_ELEMENTS).await {
            Ok((app, els)) => {
                let ms = t0.elapsed().as_millis();
                if ms > 1500 {
                    crate::log(format!("screen memory: slow read, {ms} ms"));
                }
                still = if st.history.push(app, els, ms) { 0 } else { still + 1 };
                // Reading keeps the engine busy, and tools have to wait for it. So read
                // quickly while the screen is changing, and rarely once it sits still.
                // Busy screens are slow to read: give them more room too.
                pause = Duration::from_millis(((ms as u64 * 2).max(900) * (1 + still.min(6))).min(8000));
            }
            Err(_) => pause = Duration::from_millis(2500),
        }
    }
}
