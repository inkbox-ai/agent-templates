//! Live view: latest MJPEG frame from WDA (127.0.0.1:9100) + agent action log.
//! Viewers long-poll /live/frame and /live/events (the tunnel buffers HTTP
//! responses, so a multipart stream wouldn't get through).
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use bytes::Bytes;
use serde_json::{json, Value};
use tokio::io::{AsyncReadExt, AsyncWriteExt};

use crate::State;

pub struct Live {
    addr: String,
    frame: Mutex<(u64, Option<Bytes>)>,
    notify: tokio::sync::Notify,
    last_viewer: Mutex<Option<Instant>>,
    events: Mutex<(u64, Vec<Value>)>,
}

impl Live {
    pub fn new(addr: &str) -> Live {
        Live {
            addr: addr.to_string(),
            frame: Mutex::new((0, None)),
            notify: tokio::sync::Notify::new(),
            last_viewer: Mutex::new(None),
            events: Mutex::new((0, Vec::new())),
        }
    }

    fn viewing(&self) -> bool {
        self.last_viewer.lock().unwrap().map(|t| t.elapsed() < Duration::from_secs(15)).unwrap_or(false)
    }

    pub fn event(&self, text: &str, at: Option<(f64, f64)>, w: i64, h: i64) {
        let mut g = self.events.lock().unwrap();
        g.0 += 1;
        let (x, y) = at.map(|(x, y)| (json!(x), json!(y))).unwrap_or((Value::Null, Value::Null));
        let ev = json!({"seq": g.0, "type": "action", "text": text, "x": x, "y": y, "w": w, "h": h,
                        "t": std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)});
        g.1.push(ev);
        if g.1.len() > 100 {
            g.1.remove(0);
        }
    }

    pub fn events_since(&self, since: u64) -> Value {
        let g = self.events.lock().unwrap();
        json!({"seq": g.0, "events": g.1.iter().filter(|e| e["seq"].as_u64().unwrap_or(0) > since).cloned().collect::<Vec<_>>()})
    }

    /// Wait (up to `wait`) for a frame newer than `after`.
    pub async fn frame_after(&self, after: u64, wait: Duration) -> Option<(u64, Bytes)> {
        *self.last_viewer.lock().unwrap() = Some(Instant::now());
        let deadline = Instant::now() + wait;
        loop {
            let notified = self.notify.notified();
            {
                let g = self.frame.lock().unwrap();
                if let (seq, Some(b)) = (g.0, g.1.as_ref()) {
                    if seq > after {
                        return Some((seq, b.clone()));
                    }
                }
            }
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() || tokio::time::timeout(left, notified).await.is_err() {
                return None;
            }
        }
    }

    fn put(&self, jpg: Bytes) {
        let mut g = self.frame.lock().unwrap();
        g.0 += 1;
        g.1 = Some(jpg);
        drop(g);
        self.notify.notify_waiters();
    }
}

fn find(hay: &[u8], needle: &[u8], from: usize) -> Option<usize> {
    if from >= hay.len() {
        return None;
    }
    hay[from..].windows(needle.len()).position(|w| w == needle).map(|p| p + from)
}

/// Reads WDA's MJPEG stream while someone is watching.
pub async fn mjpeg_reader(st: Arc<State>) {
    let live = &st.live;
    loop {
        if !live.viewing() {
            tokio::time::sleep(Duration::from_millis(400)).await;
            continue;
        }
        let r: anyhow::Result<()> = async {
            let mut sock = tokio::time::timeout(Duration::from_secs(3), tokio::net::TcpStream::connect(&live.addr)).await??;
            sock.write_all(format!("GET / HTTP/1.1\r\nHost: {}\r\n\r\n", live.addr).as_bytes()).await?;
            let mut buf: Vec<u8> = Vec::with_capacity(1 << 18);
            let mut chunk = vec![0u8; 1 << 16];
            while live.viewing() {
                let n = tokio::time::timeout(Duration::from_secs(10), sock.read(&mut chunk)).await??;
                if n == 0 {
                    break;
                }
                buf.extend_from_slice(&chunk[..n]);
                loop {
                    let Some(s) = find(&buf, b"\xff\xd8", 0) else {
                        let keep = buf.len().saturating_sub(1);
                        buf.drain(..keep);
                        break;
                    };
                    let Some(e) = find(&buf, b"\xff\xd9", s + 2) else {
                        buf.drain(..s);
                        break;
                    };
                    live.put(Bytes::copy_from_slice(&buf[s..e + 2]));
                    buf.drain(..e + 2);
                }
                if buf.len() > 8 << 20 {
                    buf.clear();
                }
            }
            Ok(())
        }
        .await;
        if let Err(e) = r {
            crate::log(format!("mjpeg: {e:#}"));
            tokio::time::sleep(Duration::from_secs(1)).await;
        }
    }
}

pub const HTML: &str = include_str!("live.html");
