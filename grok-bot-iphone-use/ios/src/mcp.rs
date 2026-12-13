//! Stateless MCP (Streamable HTTP, JSON responses) for the phone tools.
use std::sync::Arc;
use std::time::Duration;

use anyhow::{anyhow, Result};
use base64::Engine;
use serde_json::{json, Value};

use crate::{device, State};

pub const GUIDE: &str = include_str!("../../skill/inkbox-iphone/SKILL.md");

const INSTRUCTIONS: &str = "You are controlling a real, physical iPhone that belongs to the user. Act like a careful person using it.

SPEED (the user is usually waiting on a voice call): call phone_guide once at the start of a conversation and follow it.
Short version: deep-link with phone_open_url instead of navigating; chain known steps in ONE phone_batch call; one call per step (action tools already return a
screenshot, so don't follow them with phone_screenshot/phone_ui_elements/phone_status); screenshots for busy screens
(shopping, feeds, web), phone_ui_elements only for simple native screens; phone_tap_text over coordinates; scroll by
screens (amount 1-3), never tiny scrolls; check status/apps/playbooks once per conversation; answer as soon as the
answer is visible; phone_release when done. If control is OFF, tell the user once to tap Allow and retry immediately.

Loop: phone_screenshot (or phone_ui_elements) -> one action -> look at the result -> next action.
Action tools return a fresh screenshot by default, so you rarely need a separate phone_screenshot call.

Coordinates: the screenshot is scaled to iOS logical points, so a pixel (x, y) in the screenshot is
exactly what phone_tap(x, y) expects. phone_ui_elements gives each element's center; prefer
phone_tap_text(\"Send\") or center coordinates over guessing from pixels.

Gotchas:
- iOS ignores taps in the bottom ~80 points (home bar). Scroll the target up first.
- Type only after a text field is focused (keyboard visible). Use submit=true to press return.
- Before using an app, call phone_app_playbook(bundle_id): some apps have tested playbooks.
- If the phone is locked, use phone_press_button(\"unlock\").

Permission: AI control on the phone is OFF until the user turns it on. While it is OFF, the first tool call
that sees or touches the phone pops a notification asking the user to allow it. If a tool says control is
OFF / waiting, tell the user to tap the notification (or flip the switch in the Inkbox Remote app) and call
the tool again in a few seconds. If they tapped \"Don't allow\", stop. Control turns itself off after some
idle minutes and the user can turn it off anytime; then the next call asks again. When you're done with the
phone, call phone_release to turn control off.

Before anything irreversible or costly (sending a message or post, purchases, payments, deleting things,
changing passwords or security settings), call phone_request_approval with a short, specific question
(e.g. \"Send 'hi' to Ray?\") and only continue if it returns approved.";

const SETTLE: Duration = Duration::from_millis(800);
const VERSIONS: [&str; 4] = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"];

fn n(desc: &str) -> Value {
    json!({"type": "number", "description": desc})
}
fn shot_after() -> Value {
    json!({"type": "boolean", "default": true, "description": "Return a fresh screenshot after the action."})
}

fn tool(name: &str, desc: &str, props: Value, required: &[&str]) -> Value {
    json!({"name": name, "description": desc,
           "inputSchema": {"type": "object", "properties": props, "required": required}})
}

fn tools() -> Value {
    json!([
        tool("phone_screenshot", "See the iPhone screen. Image pixels are iOS points: tap (x, y) exactly where you see things.", json!({}), &[]),
        tool("phone_ui_elements", "List visible on-screen elements (type, label, center coordinates). Cheaper and more precise than a screenshot for finding buttons and text fields.",
             json!({"max_elements": {"type": "integer", "default": 150}}), &[]),
        tool("phone_recent", "INSTANT (answers from the phone's memory, no screen read): the last few distinct screen states from the past 90 seconds, oldest first, as text. The newest state is listed in full with tap coordinates; older ones show what changed (+ appeared, - went away). Use it instead of phone_ui_elements to read the screen, to see what an action changed, or to catch up after a wait. Recorded only while AI control is on.",
             json!({"count": {"type": "integer", "default": 5, "description": "How many states, 1-15"},
                    "since": {"type": "integer", "default": 0, "description": "Only states newer than this # (from an earlier phone_recent)"},
                    "full": {"type": "boolean", "default": false, "description": "List every state in full instead of changes"}}), &[]),
        tool("phone_guide", "READ FIRST, once per conversation: how to drive this iPhone fast (deep links, one call per step, permission flow, gotchas).", json!({}), &[]),
        tool("phone_batch", "Do several phone steps in ONE call (much faster than one call per step). Steps run in order and stop at the first failure; one screenshot is returned at the end. Each step is {\"action\": <name>, ...that tool's arguments}. Actions: open_url, open_app, tap, tap_text, double_tap, long_press, swipe, scroll, type, press_button, wait (seconds, max 5), ui_elements, status. Example: [{\"action\":\"open_url\",\"url\":\"https://www.amazon.com/s?k=canon+camera\"},{\"action\":\"wait\",\"seconds\":1.5},{\"action\":\"tap_text\",\"text\":\"Canon EOS\"}]",
             json!({"steps": {"type": "array", "items": {"type": "object"}, "description": "1-12 steps"},
                    "screenshot_after": shot_after()}), &["steps"]),
        tool("phone_status", "Lock state, foreground app, battery, screen size and tunnel status.", json!({}), &[]),
        tool("phone_tap", "Tap at (x, y) in screen points.", json!({"x": n("x in points"), "y": n("y in points"), "screenshot_after": shot_after()}), &["x", "y"]),
        tool("phone_tap_text", "Tap the visible element whose label, name or value matches `text` (exact match first, then contains). Handles the home-bar zone automatically.",
             json!({"text": {"type": "string"}, "screenshot_after": shot_after()}), &["text"]),
        tool("phone_double_tap", "Double-tap at (x, y).", json!({"x": n("x"), "y": n("y"), "screenshot_after": shot_after()}), &["x", "y"]),
        tool("phone_long_press", "Touch and hold at (x, y), e.g. for context menus.",
             json!({"x": n("x"), "y": n("y"), "seconds": {"type": "number", "default": 1.0}, "screenshot_after": shot_after()}), &["x", "y"]),
        tool("phone_swipe", "Drag a finger from (x1, y1) to (x2, y2).",
             json!({"x1": n("start x"), "y1": n("start y"), "x2": n("end x"), "y2": n("end y"),
                    "seconds": {"type": "number", "default": 0.4}, "screenshot_after": shot_after()}), &["x1", "y1", "x2", "y2"]),
        tool("phone_scroll", "Scroll content: direction is up, down, left or right. `amount` (up/down only): 1-10 = that many screens (60% of the screen each), larger = points.",
             json!({"direction": {"type": "string", "enum": ["up", "down", "left", "right"], "default": "down"},
                    "amount": {"type": "integer", "default": 1}, "screenshot_after": shot_after()}), &[]),
        tool("phone_type", "Type into the focused text field. Tap the field first. submit=true presses return afterwards.",
             json!({"text": {"type": "string"}, "submit": {"type": "boolean", "default": false}, "screenshot_after": shot_after()}), &["text"]),
        tool("phone_press_button", "Hardware-style buttons: home, lock, unlock, volumeup, volumedown.",
             json!({"button": {"type": "string", "enum": ["home", "lock", "unlock", "volumeup", "volumedown"]}, "screenshot_after": shot_after()}), &["button"]),
        tool("phone_open_app", "Launch an app by name (\"Messages\", \"Instagram\") or bundle id (\"com.burbn.instagram\").",
             json!({"app": {"type": "string"}, "screenshot_after": shot_after()}), &["app"]),
        tool("phone_list_apps", "Installed apps as name -> bundle id.", json!({}), &[]),
        tool("phone_open_url", "Open a URL or deep link (https://..., sms:..., tel:..., app schemes) on the phone.",
             json!({"url": {"type": "string"}, "screenshot_after": shot_after()}), &["url"]),
        tool("phone_request_approval", "Ask the user on their iPhone (notification with Allow / Don't allow) before an irreversible or costly step. Returns approved, declined, or waiting (call again in a few seconds with the same question).",
             json!({"question": {"type": "string", "description": "Short and specific, e.g. \"Send 'hi' to Ray?\""}}), &["question"]),
        tool("phone_release", "Done with the phone: turns AI control OFF. The next tool that touches the phone will ask the user again.", json!({}), &[]),
        tool("phone_app_playbook", "Tested how-to notes for an app (selectors, flows, traps). Empty bundle_id lists apps that have one.",
             json!({"bundle_id": {"type": "string", "default": ""}}), &[]),
    ])
}

fn text(t: impl Into<String>) -> Value {
    json!({"type": "text", "text": t.into()})
}

fn f(a: &Value, k: &str) -> Result<f64> {
    a.get(k).and_then(Value::as_f64).ok_or_else(|| anyhow!("missing number argument `{k}`"))
}
fn s<'a>(a: &'a Value, k: &str) -> Result<&'a str> {
    a.get(k).and_then(Value::as_str).ok_or_else(|| anyhow!("missing string argument `{k}`"))
}

async fn shot(st: &State) -> Result<Value> {
    let (jpg, _, _) = device::screenshot_jpeg(st).await?;
    Ok(json!({"type": "image", "mimeType": "image/jpeg",
              "data": base64::engine::general_purpose::STANDARD.encode(jpg)}))
}

async fn after(st: &State, args: &Value, summary: String, at: Option<(f64, f64)>) -> Result<Vec<Value>> {
    let (w, h) = st.wda.window().await.unwrap_or((0, 0));
    st.live.event(&summary, at, w, h);
    st.history.note(&summary);
    crate::trace::label(&summary, w, h);
    if !args.get("screenshot_after").and_then(Value::as_bool).unwrap_or(true) {
        return Ok(vec![text(summary)]);
    }
    tokio::time::sleep(SETTLE).await;
    Ok(vec![text(summary), shot(st).await?])
}

const NO_GATE: [&str; 8] = ["phone_recent", "phone_batch", "phone_guide", "phone_status", "phone_list_apps", "phone_app_playbook", "phone_request_approval", "phone_release"];

const BATCHABLE: [&str; 12] = ["open_url", "open_app", "tap", "tap_text", "double_tap", "long_press", "swipe",
    "scroll", "type", "press_button", "ui_elements", "status"];

async fn batch(st: &State, a: &Value) -> Result<Vec<Value>> {
    let steps = a.get("steps").and_then(Value::as_array).cloned().ok_or_else(|| anyhow!("missing `steps` array"))?;
    if steps.is_empty() || steps.len() > 12 {
        anyhow::bail!("`steps` must have 1-12 steps");
    }
    let mut report = Vec::new();
    let mut done = 0;
    for (i, step) in steps.iter().enumerate() {
        let act = step.get("action").and_then(Value::as_str).unwrap_or("").trim_start_matches("phone_").to_string();
        if act == "wait" {
            let secs = step.get("seconds").and_then(Value::as_f64).unwrap_or(1.0).clamp(0.0, 5.0);
            tokio::time::sleep(Duration::from_secs_f64(secs)).await;
            report.push(format!("{}. wait {secs}s", i + 1));
            done += 1;
            continue;
        }
        if !BATCHABLE.contains(&act.as_str()) {
            report.push(format!("{}. {act}: unknown action, stopped", i + 1));
            break;
        }
        let mut args = step.clone();
        args["screenshot_after"] = json!(false);
        match Box::pin(call(st, &format!("phone_{act}"), &args)).await {
            Ok(content) => {
                let out: String = content.iter().filter_map(|c| c.get("text").and_then(Value::as_str)).collect::<Vec<_>>().join("\n");
                let out: String = out.chars().take(4000).collect();
                report.push(if out.is_empty() { format!("{}. {act}: ok", i + 1) } else { format!("{}. {act}: ok\n{out}", i + 1) });
                done += 1;
            }
            Err(e) => {
                report.push(format!("{}. {act}: FAILED: {e:#}", i + 1));
                break;
            }
        }
    }
    report.push(format!("{done}/{} steps done.", steps.len()));
    let mut out = vec![text(report.join("\n"))];
    if done > 0 && a.get("screenshot_after").and_then(Value::as_bool).unwrap_or(true) {
        let _guard = st.device.lock().await;
        tokio::time::sleep(SETTLE).await;
        if let Ok(img) = shot(st).await {
            out.push(img);
        }
    }
    Ok(out)
}

async fn call(st: &State, name: &str, a: &Value) -> Result<Vec<Value>> {
    if name == "phone_request_approval" {
        let q = s(a, "question")?.trim().to_string();
        let ans = st
            .approvals
            .ask(&format!("q:{q}"), "Your AI agent is asking", &format!("{q}\nTap to allow. Press and hold to choose Don't allow."), Duration::from_secs(25))
            .await?;
        let (word, ev) = match ans {
            crate::notify::Answer::Yes => ("approved: the user tapped Allow. Go ahead.", "approved"),
            crate::notify::Answer::No => ("declined: the user tapped Don't allow. Do not do it.", "declined"),
            crate::notify::Answer::Waiting => ("waiting: the notification is on the phone but the user hasn't answered. Call again with the same question in a few seconds.", "waiting"),
        };
        st.live.event(&format!("asked \"{q}\": {ev}"), None, 0, 0);
        return Ok(vec![text(word)]);
    }
    if name == "phone_batch" {
        return batch(st, a).await;
    }
    if name == "phone_recent" {
        if !st.approvals.is_on() {
            return Ok(vec![text("AI control is OFF, so nothing is remembered. Call a tool that touches the phone (e.g. phone_screenshot) to ask the user.")]);
        }
        let count = a.get("count").and_then(Value::as_u64).unwrap_or(5).clamp(1, 15) as usize;
        let since = a.get("since").and_then(Value::as_u64).unwrap_or(0);
        return Ok(vec![text(st.history.render(count, since, a.get("full").and_then(Value::as_bool).unwrap_or(false)))]);
    }
    if name == "phone_guide" {
        return Ok(vec![text(GUIDE)]);
    }
    if name == "phone_release" {
        st.approvals.turn_off("the agent said it's done", false);
        return Ok(vec![text("Released: AI control is OFF. Next time a tool touches the phone, the user gets asked again.")]);
    }
    if !NO_GATE.contains(&name) {
        st.approvals.gate().await?;
        // The automation engine only starts once control is on: give it a moment.
        let t0 = std::time::Instant::now();
        while crate::engine::starting() || !st.wda.ping().await {
            if t0.elapsed() > Duration::from_secs(25) {
                anyhow::bail!("AI control is on, but the phone's automation engine is still starting (or didn't start: after a phone restart it needs the user's Mac once). Call again in a few seconds.");
            }
            tokio::time::sleep(Duration::from_millis(700)).await;
        }
    }
    let t_lock = std::time::Instant::now();
    let _guard = st.device.lock().await; // one finger on the glass at a time
    if t_lock.elapsed() > Duration::from_millis(150) {
        crate::log(format!("tool {name} waited {} ms for the phone to be free", t_lock.elapsed().as_millis()));
    }
    match name {
        "phone_screenshot" => {
            let (w, h) = st.wda.window().await?;
            st.live.event("looked at the screen", None, w, h);
            Ok(vec![shot(st).await?, text(format!("Screen is {w}x{h} points."))])
        }
        "phone_ui_elements" => {
            let max = a.get("max_elements").and_then(Value::as_u64).unwrap_or(150) as usize;
            Ok(vec![text(device::format_elements(&device::ui_elements(st, max).await?))])
        }
        "phone_status" => Ok(vec![text(serde_json::to_string_pretty(&device::status(st).await)?)]),
        "phone_tap" => {
            let (x, y) = (f(a, "x")?, f(a, "y")?);
            st.wda.tap(x, y).await?;
            after(st, a, format!("tap ({x:.0}, {y:.0})"), Some((x, y))).await
        }
        "phone_tap_text" => {
            let t = s(a, "text")?;
            let el = device::tap_element(st, t).await?;
            let shown = if !el.label.is_empty() { el.label.clone() } else if !el.name.is_empty() { el.name.clone() } else { t.to_string() };
            after(st, a, format!("tap \"{shown}\" at ({}, {})", el.cx, el.cy), Some((el.cx as f64, el.cy as f64))).await
        }
        "phone_double_tap" => {
            let (x, y) = (f(a, "x")?, f(a, "y")?);
            st.wda.double_tap(x, y).await?;
            after(st, a, format!("double-tap ({x:.0}, {y:.0})"), Some((x, y))).await
        }
        "phone_long_press" => {
            let (x, y) = (f(a, "x")?, f(a, "y")?);
            st.wda.long_press(x, y, a.get("seconds").and_then(Value::as_f64).unwrap_or(1.0)).await?;
            after(st, a, format!("long-press ({x:.0}, {y:.0})"), Some((x, y))).await
        }
        "phone_swipe" => {
            let (x1, y1, x2, y2) = (f(a, "x1")?, f(a, "y1")?, f(a, "x2")?, f(a, "y2")?);
            st.wda.drag(x1, y1, x2, y2, a.get("seconds").and_then(Value::as_f64).unwrap_or(0.4)).await?;
            after(st, a, format!("swipe ({x1:.0},{y1:.0}) -> ({x2:.0},{y2:.0})"), Some((x2, y2))).await
        }
        "phone_scroll" => {
            let dir = a.get("direction").and_then(Value::as_str).unwrap_or("down");
            device::scroll(st, dir, a.get("amount").and_then(Value::as_i64).unwrap_or(400)).await?;
            after(st, a, format!("scroll {dir}"), None).await
        }
        "phone_type" => {
            let t = s(a, "text")?;
            let submit = a.get("submit").and_then(Value::as_bool).unwrap_or(false);
            st.wda.keys(&format!("{t}{}", if submit { "\n" } else { "" })).await?;
            let shown: String = if t.chars().count() <= 40 { t.to_string() } else { t.chars().take(37).collect::<String>() + "..." };
            after(st, a, format!("type \"{shown}\"{}", if submit { " + return" } else { "" }), None).await
        }
        "phone_press_button" => {
            let b = s(a, "button")?;
            device::press(st, b).await?;
            after(st, a, format!("press {b}"), None).await
        }
        "phone_open_app" => {
            let app = s(a, "app")?;
            let bid = device::resolve_app(st, app)?;
            st.wda.launch(&bid).await?;
            after(st, a, format!("open {app} ({bid})"), None).await
        }
        "phone_list_apps" => Ok(vec![text(serde_json::to_string_pretty(&device::list_apps(st))?)]),
        "phone_open_url" => {
            let url = s(a, "url")?;
            st.wda.open_url(url).await?;
            after(st, a, format!("open {url}"), None).await
        }
        "phone_app_playbook" => Ok(vec![text(device::playbook(st, a.get("bundle_id").and_then(Value::as_str).unwrap_or("")))]),
        _ => Err(anyhow!("unknown tool {name}")),
    }
}

/// Handle one JSON-RPC message. None for notifications.
pub async fn handle(st: &Arc<State>, msg: &Value) -> Option<Value> {
    let id = msg.get("id")?.clone();
    let method = msg.get("method").and_then(Value::as_str).unwrap_or("");
    let params = msg.get("params").cloned().unwrap_or(json!({}));
    let ok = |result: Value| Some(json!({"jsonrpc": "2.0", "id": id, "result": result}));
    let err = |code: i64, m: &str| Some(json!({"jsonrpc": "2.0", "id": id, "error": {"code": code, "message": m}}));
    match method {
        "initialize" => {
            let asked = params.get("protocolVersion").and_then(Value::as_str).unwrap_or("");
            let v = if VERSIONS.contains(&asked) { asked } else { VERSIONS[1] };
            ok(json!({"protocolVersion": v,
                      "capabilities": {"tools": {"listChanged": false}},
                      "serverInfo": {"name": "iphone", "version": env!("CARGO_PKG_VERSION")},
                      "instructions": INSTRUCTIONS}))
        }
        "ping" => ok(json!({})),
        "tools/list" => ok(json!({"tools": tools()})),
        "resources/list" => ok(json!({"resources": []})),
        "prompts/list" => ok(json!({"prompts": []})),
        "tools/call" => {
            let name = params.get("name").and_then(Value::as_str).unwrap_or("").to_string();
            let args = params.get("arguments").cloned().unwrap_or(json!({}));
            crate::log(format!("tool {name} {}", serde_json::to_string(&args).unwrap_or_default().chars().take(160).collect::<String>()));
            let t0 = std::time::Instant::now();
            match call(st, &name, &args).await {
                Ok(content) => {
                    crate::log(format!("tool {name} done in {} ms", t0.elapsed().as_millis()));
                    ok(json!({"content": content, "isError": false}))
                }
                Err(e) => {
                    crate::log(format!("tool {name} failed after {} ms: {e:#}", t0.elapsed().as_millis()));
                    ok(json!({"content": [text(format!("Error: {e:#}"))], "isError": true}))
                }
            }
        }
        _ => err(-32601, "method not found"),
    }
}
