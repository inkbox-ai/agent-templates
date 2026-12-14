//! Phone operations behind the MCP tools (ported from the Python bridge).
use std::time::Duration;

use anyhow::{anyhow, bail, Result};
use serde_json::{json, Value};

use crate::wda::{parse_tree, El};
use crate::State;

const HOME_BAR_PT: i64 = 80;

pub const APPLE_APPS: &[(&str, &str)] = &[
    ("messages", "com.apple.MobileSMS"), ("safari", "com.apple.mobilesafari"),
    ("settings", "com.apple.Preferences"), ("photos", "com.apple.mobileslideshow"),
    ("camera", "com.apple.camera"), ("mail", "com.apple.mobilemail"), ("maps", "com.apple.Maps"),
    ("phone", "com.apple.mobilephone"), ("clock", "com.apple.mobiletimer"),
    ("notes", "com.apple.mobilenotes"), ("calendar", "com.apple.mobilecal"),
    ("app store", "com.apple.AppStore"), ("music", "com.apple.Music"),
    ("facetime", "com.apple.facetime"), ("reminders", "com.apple.reminders"),
    ("weather", "com.apple.weather"), ("contacts", "com.apple.MobileAddressBook"),
    ("calculator", "com.apple.calculator"), ("files", "com.apple.DocumentsApp"),
    ("wallet", "com.apple.Passbook"), ("health", "com.apple.Health"),
    ("find my", "com.apple.findmy"), ("shortcuts", "com.apple.shortcuts"),
];

const BORING: [&str; 3] = ["XCUIElementTypeOther", "XCUIElementTypeWindow", "XCUIElementTypeApplication"];
const INPUTS: [&str; 7] = [
    "XCUIElementTypeButton", "XCUIElementTypeTextField", "XCUIElementTypeSecureTextField",
    "XCUIElementTypeTextView", "XCUIElementTypeSwitch", "XCUIElementTypeCell", "XCUIElementTypeSearchField",
];
const PREFER: [&str; 7] = [
    "XCUIElementTypeButton", "XCUIElementTypeCell", "XCUIElementTypeLink", "XCUIElementTypeIcon",
    "XCUIElementTypeTextField", "XCUIElementTypeSearchField", "XCUIElementTypeStaticText",
];

/// Screenshot scaled to logical points (pixels == tap coordinates), as JPEG.
pub async fn screenshot_jpeg(st: &State) -> Result<(Vec<u8>, i64, i64)> {
    let png = st.wda.screenshot_png().await?;
    let (w, h) = st.wda.window().await?;
    let out = tokio::task::spawn_blocking(move || -> Result<Vec<u8>> {
        let img = image::load_from_memory_with_format(&png, image::ImageFormat::Png)?.to_rgb8();
        let small = image::imageops::resize(&img, w as u32, h as u32, image::imageops::FilterType::Triangle);
        let mut buf = Vec::new();
        image::codecs::jpeg::JpegEncoder::new_with_quality(&mut buf, 70).encode_image(&small)?;
        Ok(buf)
    })
    .await??;
    Ok((out, w, h))
}

pub async fn ui_elements(st: &State, max: usize) -> Result<Vec<El>> {
    Ok(ui_elements_app(st, max).await?.1)
}

/// Foreground app name plus its on-screen elements, from one read of the screen.
pub async fn ui_elements_app(st: &State, max: usize) -> Result<(String, Vec<El>)> {
    let xml = st.wda.source_xml().await?;
    let (sw, sh) = st.wda.window().await.unwrap_or((10_000, 10_000));
    let mut out: Vec<El> = Vec::new();
    let mut seen = std::collections::HashSet::new();
    let tree = parse_tree(&xml);
    let app = tree.iter().find(|e| e.kind == "XCUIElementTypeApplication").map(|e| if e.label.is_empty() { e.name.clone() } else { e.label.clone() }).unwrap_or_default();
    for el in tree {
        // on screen? (replaces WDA's slow `visible` attribute)
        if el.cx < 0 || el.cy < 0 || el.cx > sw as i64 || el.cy > sh as i64 {
            continue;
        }
        let has_text = !(el.label.is_empty() && el.name.is_empty() && el.value.is_empty());
        if BORING.contains(&el.kind.as_str()) && el.label.is_empty() {
            continue;
        }
        if !has_text && !INPUTS.contains(&el.kind.as_str()) {
            continue;
        }
        let key = (el.kind.clone(), el.label.clone(), el.name.clone(), el.cx, el.cy);
        if !seen.insert(key) {
            continue;
        }
        out.push(el);
        if out.len() >= max {
            break;
        }
    }
    Ok((app, out))
}

fn clip(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

pub fn format_elements(els: &[El]) -> String {
    let lines: Vec<String> = els
        .iter()
        .map(|el| {
            let mut p = vec![el.kind.replace("XCUIElementType", "")];
            if !el.label.is_empty() {
                p.push(format!("label=\"{}\"", clip(&el.label, 80)));
            }
            if !el.name.is_empty() && el.name != el.label {
                p.push(format!("name=\"{}\"", clip(&el.name, 60)));
            }
            if !el.value.is_empty() && el.value != el.label {
                p.push(format!("value=\"{}\"", clip(&el.value, 60)));
            }
            p.push(format!("center=({},{}) size={}x{}", el.cx, el.cy, el.w, el.h));
            p.join(" ")
        })
        .collect();
    if lines.is_empty() {
        "(no labelled elements visible; use the screenshot)".into()
    } else {
        lines.join("\n")
    }
}

pub async fn find_element(st: &State, text: &str) -> Result<Option<El>> {
    let q = text.trim().to_lowercase();
    let els = ui_elements(st, 2000).await?;
    let rank = |el: &El| PREFER.iter().position(|t| *t == el.kind).unwrap_or(PREFER.len());
    let fields = |el: &El| [el.label.to_lowercase(), el.name.to_lowercase(), el.value.to_lowercase()];
    let mut exact: Vec<&El> = els.iter().filter(|el| fields(el).contains(&q)).collect();
    if !exact.is_empty() {
        exact.sort_by_key(|el| rank(el));
        return Ok(Some(exact[0].clone()));
    }
    let mut partial: Vec<&El> = els.iter().filter(|el| fields(el).iter().any(|f| f.contains(&q))).collect();
    partial.sort_by_key(|el| rank(el));
    Ok(partial.first().map(|e| (*e).clone()))
}

pub async fn tap_element(st: &State, text: &str) -> Result<El> {
    let mut el = find_element(st, text)
        .await?
        .ok_or_else(|| anyhow!("No visible element matches {text:?}. Check phone_ui_elements or the screenshot."))?;
    let (w, h) = st.wda.window().await?;
    let mut tries = 0;
    while el.cy > h - HOME_BAR_PT && tries < 3 {
        let cx = (w / 2) as f64;
        let start = h as f64 * 0.7;
        st.wda.flick(cx, start, cx, start - (el.cy as f64 - h as f64 * 0.5), 600.0).await?;
        tokio::time::sleep(Duration::from_millis(1000)).await;
        if let Some(e2) = find_element(st, text).await? {
            el = e2;
        }
        tries += 1;
    }
    st.wda.tap(el.cx as f64, el.cy as f64).await?;
    Ok(el)
}

pub async fn status(st: &State) -> Value {
    let mut info = serde_json::Map::new();
    info.insert("connection".into(), json!("on-device (Inkbox tunnel inside the phone)"));
    info.insert("tunnel".into(), json!(st.tunnel_status.lock().unwrap().clone()));
    match st.wda.window().await {
        Ok((w, h)) => info.insert("window".into(), json!({"width": w, "height": h})),
        Err(e) => info.insert("window".into(), json!(format!("unavailable: {e}"))),
    };
    let r = |v: Result<Value>| v.unwrap_or_else(|e| json!(format!("unavailable: {e}")));
    info.insert("locked".into(), r(st.wda.is_locked().await.map(Value::Bool)));
    info.insert("active_app".into(), r(st.wda.active_app().await));
    info.insert("battery".into(), r(st.wda.battery().await));
    Value::Object(info)
}

pub async fn scroll(st: &State, dir: &str, amount: i64) -> Result<()> {
    let (w, h) = st.wda.window().await?;
    let (cx, cy) = ((w / 2) as f64, (h / 2) as f64);
    match dir {
        "down" | "up" => {
            // small numbers mean "screens" (agents send 1, 2, 3...); never a tiny
            // swipe, which iOS treats as a tap
            let amount = amount.abs();
            let amount = if amount <= 10 { amount.max(1) * (h as i64 * 6 / 10) } else { amount.max(150) };
            let start = if dir == "down" { h - 150 } else { 200 };
            let end = if dir == "down" { start - amount } else { start + amount };
            let end = end.clamp(50, h - 50);
            st.wda.flick(cx, start as f64, cx, end as f64, 1200.0).await?;
            tokio::time::sleep(Duration::from_millis(1000)).await;
        }
        "left" | "right" => {
            let (a, b) = (w as f64 * 0.85, w as f64 * 0.15);
            if dir == "left" {
                st.wda.drag(a, cy, b, cy, 0.3).await?
            } else {
                st.wda.drag(b, cy, a, cy, 0.3).await?
            }
        }
        _ => bail!("direction must be up, down, left or right"),
    }
    Ok(())
}

pub async fn press(st: &State, button: &str) -> Result<()> {
    match button.to_lowercase().as_str() {
        "home" => st.wda.home().await,
        b @ ("volumeup" | "volumedown") => st.wda.press_button(b).await,
        "lock" => st.wda.lock_screen().await,
        "unlock" => {
            // WebDriverAgent can wake and swipe up, but not pass Face ID or a passcode.
            const NEEDS_USER: &str =
                "The phone is still locked: it needs Face ID or the passcode, which you can't enter. Ask the user to unlock it, then call again.";
            st.wda.unlock().await.map_err(|e| if e.to_string().contains("unlocked") { anyhow!("{NEEDS_USER}") } else { e })?;
            tokio::time::sleep(Duration::from_millis(600)).await;
            if st.wda.is_locked().await.unwrap_or(false) {
                let (w, h) = st.wda.window().await?;
                st.wda.drag((w / 2) as f64, (h - 10) as f64, (w / 2) as f64, (h / 3) as f64, 0.3).await?;
                tokio::time::sleep(Duration::from_millis(600)).await;
                if st.wda.is_locked().await.unwrap_or(false) {
                    bail!("{NEEDS_USER}");
                }
            }
            Ok(())
        }
        _ => bail!("button must be home, lock, unlock, volumeup or volumedown"),
    }
}

pub fn list_apps(st: &State) -> serde_json::Map<String, Value> {
    let mut out = serde_json::Map::new();
    for (n, b) in APPLE_APPS {
        out.insert(n.to_string(), json!(b));
    }
    for (n, b) in &st.cfg.apps {
        out.insert(n.clone(), b.clone());
    }
    let mut v: Vec<_> = out.into_iter().collect();
    v.sort_by(|a, b| a.0.cmp(&b.0));
    v.into_iter().collect()
}

pub fn resolve_app(st: &State, app: &str) -> Result<String> {
    let a = app.trim();
    if a.contains('.') && !a.contains(' ') {
        return Ok(a.to_string());
    }
    let key = a.to_lowercase();
    let apps = list_apps(st);
    if let Some(b) = apps.get(&key).and_then(Value::as_str) {
        return Ok(b.to_string());
    }
    let close: Vec<_> = apps.iter().filter(|(n, _)| n.contains(&key)).collect();
    if close.len() == 1 {
        return Ok(close[0].1.as_str().unwrap_or_default().to_string());
    }
    bail!("Don't know app {app:?}. Call phone_list_apps, then pass the bundle id.")
}

pub fn playbook(st: &State, bundle_id: &str) -> String {
    if bundle_id.is_empty() {
        let mut names: Vec<&String> = st.cfg.playbooks.keys().collect();
        names.sort();
        return format!("Apps with playbooks:\n{}", names.into_iter().cloned().collect::<Vec<_>>().join("\n"));
    }
    match st.cfg.playbooks.get(bundle_id).and_then(Value::as_str) {
        Some(t) => t.chars().take(30000).collect(),
        None => format!("No playbook for {bundle_id}."),
    }
}
