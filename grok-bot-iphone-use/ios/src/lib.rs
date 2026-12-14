//! Inkbox Remote: the phone side of the template.
//!
//! Linked into the Inkbox Remote app. When that app starts on the iPhone, a
//! load-time constructor reads `phonebridge.json` from the app
//! bundle and starts, in background threads:
//!   - a tiny HTTP server on 127.0.0.1 (MCP tools at /mcp, live view at /live)
//!   - the Inkbox tunnel, forwarding the public URL to that server
//! The tools drive WebDriverAgent (the separate Inkbox Engine app) over
//! 127.0.0.1:8100, so nothing outside the phone is in the control path.

mod device;
mod history;
pub mod engine;
mod http;
mod live;
mod mcp;
pub mod notify;
mod trace;
pub mod wda;

use std::collections::VecDeque;
use std::path::Path;
use std::sync::{Arc, Mutex, OnceLock};

use serde_json::{Map, Value};

#[derive(Clone)]
pub struct Config {
    pub api_key: String,
    pub tunnel: String,
    pub control: String,
    pub view: String,
    pub port: u16,
    pub wda_url: String,
    pub mjpeg_addr: String,
    pub apps: Map<String, Value>,
    pub playbooks: Map<String, Value>,
    pub approvals: bool,
    pub approval_minutes: u64,
}

impl Config {
    pub fn load(path: &Path) -> anyhow::Result<Config> {
        let v: Value = serde_json::from_slice(&std::fs::read(path)?)?;
        let s = |k: &str| v.get(k).and_then(Value::as_str).unwrap_or_default().to_string();
        let cfg = Config {
            api_key: s("api_key"),
            tunnel: s("tunnel"),
            control: s("control"),
            view: s("view"),
            port: v.get("port").and_then(Value::as_u64).unwrap_or(8788) as u16,
            wda_url: v.get("wda_url").and_then(Value::as_str).unwrap_or("http://127.0.0.1:8100").to_string(),
            mjpeg_addr: v.get("mjpeg_addr").and_then(Value::as_str).unwrap_or("127.0.0.1:9100").to_string(),
            apps: v.get("apps").and_then(Value::as_object).cloned().unwrap_or_default(),
            playbooks: v.get("playbooks").and_then(Value::as_object).cloned().unwrap_or_default(),
            approvals: v.get("approvals").and_then(Value::as_bool).unwrap_or(true),
            approval_minutes: v.get("approval_minutes").and_then(Value::as_u64).unwrap_or(10),
        };
        anyhow::ensure!(cfg.control.len() >= 16 && cfg.view.len() >= 16, "control/view tokens missing");
        Ok(cfg)
    }
}

// ---- log ring (served at /debug/log to the control token) -------------------

static LOG: OnceLock<Mutex<VecDeque<String>>> = OnceLock::new();

pub fn log(msg: impl AsRef<str>) {
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let line = format!("[{secs}] {}", msg.as_ref());
    eprintln!("phonebridge: {line}");
    let mut q = LOG.get_or_init(Default::default).lock().unwrap();
    q.push_back(line);
    while q.len() > 400 {
        q.pop_front();
    }
}

pub fn log_text() -> String {
    LOG.get_or_init(Default::default).lock().unwrap().iter().cloned().collect::<Vec<_>>().join("\n")
}

// ---- shared state -------------------------------------------------------------

pub struct State {
    pub cfg: Config,
    pub wda: wda::Wda,
    pub device: tokio::sync::Mutex<()>,
    pub live: live::Live,
    pub tunnel_status: Mutex<String>,
    pub approvals: notify::Approvals,
    pub history: history::History,
    pub wda_ready: std::sync::atomic::AtomicBool,
}

static STATE: OnceLock<Arc<State>> = OnceLock::new();

pub(crate) fn state() -> Option<&'static Arc<State>> {
    STATE.get()
}

/// JSON snapshot for the on-phone status screen (pb_ui.m). Free with pb_string_free.
#[no_mangle]
pub extern "C" fn pb_status_json() -> *mut std::os::raw::c_char {
    use std::sync::atomic::Ordering;
    let Some(st) = STATE.get() else { return std::ptr::null_mut() };
    let mut evs = st.live.events_since(0)["events"].as_array().cloned().unwrap_or_default();
    evs.reverse();
    evs.truncate(6);
    let v = serde_json::json!({
        "tunnel": st.tunnel_status.lock().unwrap().clone(),
        "host": format!("{}.inkboxwire.com", st.cfg.tunnel),
        "session_until": st.approvals.session_until_secs(),
        "on": st.approvals.is_on(),
        "minutes": st.approvals.minutes(),
        "approvals": st.approvals.enabled,
        "wda_ready": st.wda_ready.load(Ordering::SeqCst),
        "revoked": st.wda.revoked.load(Ordering::SeqCst),
        "events": evs,
    });
    std::ffi::CString::new(v.to_string()).map(|c| c.into_raw()).unwrap_or(std::ptr::null_mut())
}

#[no_mangle]
pub extern "C" fn pb_string_free(p: *mut std::os::raw::c_char) {
    if !p.is_null() {
        unsafe { drop(std::ffi::CString::from_raw(p)) }
    }
}

/// Status screen controls: "on"/"off" is the AI-control switch. The app itself keeps running.
#[no_mangle]
pub extern "C" fn pb_ui_action(a: *const std::os::raw::c_char) {
    if a.is_null() {
        return;
    }
    let a = unsafe { std::ffi::CStr::from_ptr(a) }.to_string_lossy().into_owned();
    let Some(st) = STATE.get() else { return };
    match a.as_str() {
        "on" => st.approvals.turn_on("you flipped the switch"),
        "off" | "revoke" => st.approvals.turn_off("you flipped the switch", false),
        _ => {}
    }
}

#[cfg(target_os = "ios")]
extern "C" {
    fn pb_ui_start();
    fn pb_keepalive_start();
}

static RT: OnceLock<tokio::runtime::Handle> = OnceLock::new();

/// Run a future on the app's runtime from any thread.
pub fn spawn<F: std::future::Future<Output = ()> + Send + 'static>(f: F) {
    if let Some(h) = RT.get() {
        h.spawn(f);
    }
}

/// Run everything. Blocks forever. `with_tunnel=false` is for local testing.
pub fn run(cfg: Config, with_tunnel: bool) {
    notify::setup();
    let st = Arc::new(State {
        approvals: notify::Approvals::new(cfg.approvals, cfg.approval_minutes),
        wda: wda::Wda::new(&cfg.wda_url),
        live: live::Live::new(&cfg.mjpeg_addr),
        device: tokio::sync::Mutex::new(()),
        history: history::History::default(),
        wda_ready: std::sync::atomic::AtomicBool::new(false),
        tunnel_status: Mutex::new(if with_tunnel { "starting".into() } else { "disabled".into() }),
        cfg,
    });

    let _ = STATE.set(st.clone());
    #[cfg(target_os = "ios")]
    unsafe {
        pb_keepalive_start(); // stay alive in the background (silent audio)
        pb_ui_start()
    }

    if with_tunnel {
        let st2 = st.clone();
        std::thread::Builder::new()
            .name("pb-tunnel".into())
            .spawn(move || tunnel_forever(st2))
            .expect("spawn tunnel thread");
    }

    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .thread_name("pb-http")
        .build()
        .expect("tokio runtime");
    let _ = RT.set(rt.handle().clone());
    rt.block_on(async move {
        engine::stop(); // a leftover engine from an earlier run would keep the banner up
        tokio::spawn(live::mjpeg_reader(st.clone()));
        tokio::spawn(history::sampler(st.clone()));
        let st4 = st.clone();
        tokio::spawn(async move {
            // idle time-out for the AI-control switch
            loop {
                st4.approvals.tick();
                tokio::time::sleep(std::time::Duration::from_secs(2)).await;
            }
        });
        let st3 = st.clone();
        tokio::spawn(async move {
            // keep the status screen's "Phone control" row honest
            loop {
                let ok = st3.wda.ping().await;
                st3.wda_ready.store(ok, std::sync::atomic::Ordering::SeqCst);
                tokio::time::sleep(std::time::Duration::from_secs(if ok { 5 } else { 2 })).await;
            }
        });
        loop {
            if let Err(e) = http::serve(st.clone()).await {
                log(format!("http server error: {e:#}; restarting in 2s"));
            }
            tokio::time::sleep(std::time::Duration::from_secs(2)).await;
        }
    });
}

fn tunnel_forever(st: Arc<State>) {
    let forward = format!("http://127.0.0.1:{}", st.cfg.port);
    loop {
        let st_cb = st.clone();
        let cb: inkbox::tunnels::client::runtime::StatusCallback = Box::new(move |s: &str| {
            log(format!("tunnel: {s}"));
            *st_cb.tunnel_status.lock().unwrap() = s.to_string();
        });
        let res = inkbox::Inkbox::new(st.cfg.api_key.clone())
            .and_then(|ib| ib.tunnels().connect_with_status(&st.cfg.tunnel, &forward, cb));
        match res {
            Ok(()) => log("tunnel closed; reconnecting in 5s"),
            Err(e) => log(format!("tunnel error: {e}; retrying in 10s")),
        }
        *st.tunnel_status.lock().unwrap() = "down (retrying)".into();
        std::thread::sleep(std::time::Duration::from_secs(10));
    }
}

// ---- load-time start (iOS only) --------------------------------------------
//
// The static lib is force-loaded into WebDriverAgent; this constructor runs
// when the runner app's image loads. Several images may carry a copy, so the
// first one to run marks the process via an env var and the rest bail out.

#[cfg(target_os = "ios")]
#[used]
#[link_section = "__DATA,__mod_init_func"]
static PB_INIT: extern "C" fn() = pb_init;

#[cfg(target_os = "ios")]
extern "C" fn pb_init() {
    if std::env::var_os("PB_STARTED").is_some() {
        return;
    }
    let Ok(exe) = std::env::current_exe() else { return };
    let Some(dir) = exe.parent() else { return };
    let path = dir.join("phonebridge.json");
    if !path.exists() {
        return;
    }
    std::env::set_var("PB_STARTED", "1");
    // The tunnel keeps state under $HOME/.inkbox, but the test runner's HOME
    // isn't writable. Point it at the app's own container (parent of tmp/).
    let tmp = std::env::temp_dir();
    let mut homes = vec![];
    if let Some(root) = tmp.parent() {
        homes.push(root.join("Library"));
        homes.push(root.join("Documents"));
    }
    homes.push(tmp.clone());
    let mut chosen = None;
    for h in homes {
        match std::fs::create_dir_all(h.join(".inkbox").join("tunnels")) {
            Ok(()) => {
                chosen = Some(h);
                break;
            }
            Err(e) => log(format!("state home {} not usable: {e}", h.display())),
        }
    }
    match chosen {
        Some(h) => {
            log(format!("state home: {}", h.display()));
            std::env::set_var("HOME", h);
        }
        None => log("no writable state home found"),
    }
    let _ = std::thread::Builder::new().name("pb-main".into()).spawn(move || {
        match Config::load(&path) {
            Ok(cfg) => {
                log(format!("starting: tunnel={} port={}", cfg.tunnel, cfg.port));
                run(cfg, true)
            }
            Err(e) => log(format!("bad phonebridge.json: {e:#}")),
        }
    });
}

/// Manual start for hosts that prefer to call in explicitly (C ABI).
#[no_mangle]
pub extern "C" fn phonebridge_start(config_path: *const std::os::raw::c_char) -> i32 {
    if config_path.is_null() || std::env::var_os("PB_STARTED").is_some() {
        return -1;
    }
    let p = unsafe { std::ffi::CStr::from_ptr(config_path) }.to_string_lossy().into_owned();
    match Config::load(Path::new(&p)) {
        Ok(cfg) => {
            std::env::set_var("PB_STARTED", "1");
            std::thread::spawn(move || run(cfg, true));
            0
        }
        Err(_) => -2,
    }
}
