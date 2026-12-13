//! Minimal async client for WebDriverAgent's HTTP API (same process, 127.0.0.1).
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use anyhow::{anyhow, bail, Result};
use base64::Engine;
use reqwest::Method;
use serde_json::{json, Value};

const REVOKED_MARKERS: [&str; 2] = ["not authorized for performing ui testing", "automation is not enabled"];
pub const REVOKED_MSG: &str = "iOS stopped phone control (screen lock or buttons), so AI control is now OFF. \
Call the tool again: the user gets a notification to allow it again.";

pub struct Wda {
    http: reqwest::Client,
    base: String,
    session: tokio::sync::Mutex<Option<String>>,
    window: std::sync::Mutex<Option<(i64, i64)>>,
    pub revoked: AtomicBool,
}

fn clip(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

impl Wda {
    pub fn new(base: &str) -> Wda {
        Wda {
            http: reqwest::Client::builder()
                .no_proxy()
                .connect_timeout(Duration::from_secs(3))
                .build()
                .expect("reqwest client"),
            base: base.trim_end_matches('/').to_string(),
            session: tokio::sync::Mutex::new(None),
            window: std::sync::Mutex::new(None),
            revoked: AtomicBool::new(false),
        }
    }

    /// Raw call; returns the whole JSON body.
    async fn raw(&self, method: Method, path: &str, body: Option<Value>, timeout: u64) -> Result<Value> {
        let mut rb = self.http.request(method.clone(), format!("{}{}", self.base, path)).timeout(Duration::from_secs(timeout));
        if let Some(b) = body {
            rb = rb.json(&b);
        }
        let r = rb.send().await.map_err(|e| {
            anyhow!("WebDriverAgent isn't answering yet ({e}). It may still be starting; retry in a few seconds.")
        })?;
        let code = r.status().as_u16();
        let text = r.text().await.unwrap_or_default();
        let data: Value = serde_json::from_str(&text)
            .map_err(|_| anyhow!("{method} {path}: HTTP {code} {}", clip(&text, 200)))?;
        let val = data.get("value").cloned().unwrap_or(Value::Null);
        let err = val.get("error").and_then(Value::as_str).map(str::to_string);
        if code >= 400 || err.is_some() {
            let msg = val.get("message").and_then(Value::as_str).unwrap_or_default().to_string();
            let low = msg.to_lowercase();
            if REVOKED_MARKERS.iter().any(|m| low.contains(m)) {
                self.revoked.store(true, Ordering::SeqCst);
                *self.session.lock().await = None;
                // A revoked engine can't get automation back: switch control off
                // (which shuts the engine down); the next allow starts a fresh one.
                if let Some(st) = crate::state() {
                    st.approvals.turn_off("iOS stopped phone control", true);
                }
                bail!(REVOKED_MSG);
            }
            bail!("{}: {}", err.unwrap_or_else(|| format!("HTTP {code}")), clip(&msg, 300));
        }
        self.revoked.store(false, Ordering::SeqCst);
        Ok(data)
    }

    pub async fn get(&self, path: &str) -> Result<Value> {
        Ok(self.raw(Method::GET, path, None, 60).await?["value"].take())
    }

    pub async fn post(&self, path: &str, body: Value) -> Result<Value> {
        Ok(self.raw(Method::POST, path, Some(body), 60).await?["value"].take())
    }

    async fn sid(&self) -> Result<String> {
        let mut g = self.session.lock().await;
        if let Some(s) = g.as_ref() {
            return Ok(s.clone());
        }
        let caps = json!({"capabilities": {"alwaysMatch": {"shouldWaitForQuiescence": false, "waitForIdleTimeout": 0}}});
        let d = self.raw(Method::POST, "/session", Some(caps), 60).await?;
        let sid = d["value"]["sessionId"]
            .as_str()
            .or(d["sessionId"].as_str())
            .ok_or_else(|| anyhow!("WDA did not return a session id"))?
            .to_string();
        let _ = self
            .raw(
                Method::POST,
                &format!("/session/{sid}/appium/settings"),
                Some(json!({"settings": {"mjpegServerFramerate": 20, "mjpegScalingFactor": 60,
                    "mjpegServerScreenshotQuality": 60, "waitForIdleTimeout": 0, "animationCoolOffTimeout": 0}})),
                20,
            )
            .await;
        *g = Some(sid.clone());
        Ok(sid)
    }

    /// Session-scoped call; recreates the session once if WDA forgot it.
    pub async fn s(&self, method: Method, path: &str, body: Option<Value>) -> Result<Value> {
        let sid = self.sid().await?;
        match self.raw(method.clone(), &format!("/session/{sid}{path}"), body.clone(), 60).await {
            Err(e) if e.to_string().to_lowercase().contains("invalid session") => {
                *self.session.lock().await = None;
                let sid = self.sid().await?;
                Ok(self.raw(method, &format!("/session/{sid}{path}"), body, 60).await?["value"].take())
            }
            r => Ok(r?["value"].take()),
        }
    }

    pub async fn sp(&self, path: &str, body: Value) -> Result<Value> {
        self.s(Method::POST, path, Some(body)).await
    }

    /// Is WDA's HTTP server up? (cheap, no session)
    pub async fn ping(&self) -> bool {
        matches!(self.http.get(format!("{}/status", self.base)).timeout(Duration::from_secs(4)).send().await,
                 Ok(r) if r.status().is_success())
    }

    // ---- API --------------------------------------------------------------------

    pub async fn window(&self) -> Result<(i64, i64)> {
        if let Some(w) = *self.window.lock().unwrap() {
            return Ok(w);
        }
        let v = self.get("/window/size").await?;
        let w = (v["width"].as_f64().unwrap_or(0.0) as i64, v["height"].as_f64().unwrap_or(0.0) as i64);
        if w.0 > 0 && w.1 > 0 {
            *self.window.lock().unwrap() = Some(w);
        }
        Ok(w)
    }

    pub async fn screenshot_png(&self) -> Result<Vec<u8>> {
        let v = self.get("/screenshot").await?;
        let b64 = v.as_str().ok_or_else(|| anyhow!("screenshot: unexpected response"))?;
        Ok(base64::engine::general_purpose::STANDARD.decode(b64.trim())?)
    }

    pub async fn source_xml(&self) -> Result<String> {
        // `visible` is by far the slowest attribute for WDA to compute (it checks
        // every element against the screen); skip it and filter by frame instead.
        let v = self.get("/source?format=xml&excluded_attributes=visible,accessible,index,traits").await?;
        Ok(v.as_str().unwrap_or_default().to_string())
    }

    /// A touch gesture, recorded in the trace with its coordinates and timing.
    async fn touch(&self, kind: &str, path: &str, body: Value, from: (f64, f64), to: Option<(f64, f64)>) -> Result<()> {
        let t0 = crate::trace::now();
        let r = self.sp(path, body).await.map(drop);
        crate::trace::touch(kind, from, to, t0, r.is_ok());
        r
    }

    pub async fn tap(&self, x: f64, y: f64) -> Result<()> {
        self.touch("tap", "/wda/tap", json!({"x": x, "y": y}), (x, y), None).await
    }

    pub async fn double_tap(&self, x: f64, y: f64) -> Result<()> {
        self.touch("double_tap", "/wda/doubleTap", json!({"x": x, "y": y}), (x, y), None).await
    }

    pub async fn long_press(&self, x: f64, y: f64, secs: f64) -> Result<()> {
        self.touch("long_press", "/wda/touchAndHold", json!({"x": x, "y": y, "duration": secs}), (x, y), None).await
    }

    pub async fn drag(&self, x1: f64, y1: f64, x2: f64, y2: f64, secs: f64) -> Result<()> {
        let body = json!({"fromX": x1, "fromY": y1, "toX": x2, "toY": y2, "duration": secs});
        self.touch("drag", "/wda/dragfromtoforduration", body, (x1, y1), Some((x2, y2))).await
    }

    pub async fn flick(&self, x1: f64, y1: f64, x2: f64, y2: f64, velocity: f64) -> Result<()> {
        let body = json!({"fromX": x1, "fromY": y1, "toX": x2, "toY": y2, "pressDuration": 0.0, "holdDuration": 0.0, "velocity": velocity});
        self.touch("flick", "/wda/pressAndDragWithVelocity", body, (x1, y1), Some((x2, y2))).await
    }

    pub async fn keys(&self, text: &str) -> Result<()> {
        let t0 = crate::trace::now();
        let chars: Vec<String> = text.chars().map(|c| c.to_string()).collect();
        let r = self.sp("/wda/keys", json!({"value": chars})).await.map(drop);
        crate::trace::other("type", text, t0);
        r
    }

    pub async fn press_button(&self, name: &str) -> Result<()> {
        let t0 = crate::trace::now();
        let r = self.sp("/wda/pressButton", json!({"name": name})).await.map(drop);
        crate::trace::other("button", name, t0);
        r
    }

    pub async fn home(&self) -> Result<()> {
        let t0 = crate::trace::now();
        let r = self.post("/wda/homescreen", json!({})).await.map(drop);
        crate::trace::other("button", "home", t0);
        r
    }

    pub async fn lock_screen(&self) -> Result<()> {
        self.post("/wda/lock", json!({})).await.map(drop)
    }

    pub async fn unlock(&self) -> Result<()> {
        self.post("/wda/unlock", json!({})).await.map(drop)
    }

    pub async fn is_locked(&self) -> Result<bool> {
        Ok(self.get("/wda/locked").await?.as_bool().unwrap_or(false))
    }

    pub async fn launch(&self, bundle_id: &str) -> Result<()> {
        let t0 = crate::trace::now();
        let r = self.sp("/wda/apps/launch", json!({"bundleId": bundle_id, "shouldWaitForQuiescence": false})).await.map(drop);
        crate::trace::other("open_app", bundle_id, t0);
        r
    }

    pub async fn open_url(&self, url: &str) -> Result<()> {
        let t0 = crate::trace::now();
        let r = self.sp("/url", json!({"url": url})).await.map(drop);
        if !url.starts_with(crate::engine::HOME_URL) {
            crate::trace::other("open_url", url, t0);
        }
        r
    }

    pub async fn active_app(&self) -> Result<Value> {
        self.get("/wda/activeAppInfo").await
    }

    pub async fn battery(&self) -> Result<Value> {
        self.s(Method::GET, "/wda/batteryInfo", None).await
    }
}

#[derive(Clone, Debug)]
pub struct El {
    pub kind: String,
    pub name: String,
    pub label: String,
    pub value: String,
    pub w: i64,
    pub h: i64,
    pub cx: i64,
    pub cy: i64,
}

/// Visible elements with a frame, in document order.
pub fn parse_tree(xml: &str) -> Vec<El> {
    use quick_xml::events::Event;
    let mut out = Vec::new();
    let mut rd = quick_xml::Reader::from_str(xml);
    loop {
        match rd.read_event() {
            Ok(Event::Start(e)) | Ok(Event::Empty(e)) => {
                let mut a = std::collections::HashMap::<String, String>::new();
                for at in e.attributes().flatten() {
                    let k = String::from_utf8_lossy(at.key.as_ref()).into_owned();
                    let v = at.unescape_value().map(|c| c.into_owned()).unwrap_or_default();
                    a.insert(k, v);
                }
                let num = |k: &str| a.get(k).and_then(|s| s.parse::<f64>().ok()).map(|f| f as i64);
                let (Some(x), Some(y), Some(w), Some(h)) = (num("x"), num("y"), num("width"), num("height")) else {
                    continue;
                };
                if w <= 0 || h <= 0 || a.get("visible").map(String::as_str) == Some("false") {
                    continue;
                }
                let tag = String::from_utf8_lossy(e.name().as_ref()).into_owned();
                let g = |k: &str| a.get(k).cloned().unwrap_or_default();
                out.push(El {
                    kind: a.get("type").cloned().unwrap_or(tag),
                    name: g("name"),
                    label: g("label"),
                    value: g("value"),
                    w,
                    h,
                    cx: x + w / 2,
                    cy: y + h / 2,
                });
            }
            Ok(Event::Eof) | Err(_) => break,
            _ => {}
        }
    }
    out
}
