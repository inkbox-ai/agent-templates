//! The automation engine: a plain WebDriverAgent runner app ("Inkbox Engine").
//! It runs only while AI control is ON, because iOS shows "Automation Running"
//! for as long as it runs. Inkbox Remote (this app) stays up the whole time.
use std::io::{Read, Write};
use std::net::TcpStream;
use std::time::Duration;

#[cfg(target_os = "ios")]
extern "C" {
    fn pb_open_url(url: *const std::os::raw::c_char);
}

pub const ENGINE_URL: &str = "inkboxengine://start";
pub const HOME_URL: &str = "inkboxremote://back";

/// Blocking tiny HTTP call to WDA on localhost; returns the status line.
fn wda_call(method: &str, path: &str) -> Option<String> {
    let addr = crate::state()?.cfg.wda_url.trim_start_matches("http://").trim_end_matches('/').to_string();
    let mut s = TcpStream::connect_timeout(&addr.parse().ok()?, Duration::from_secs(2)).ok()?;
    s.set_read_timeout(Some(Duration::from_secs(5))).ok()?;
    // WDA (GCDWebServer) rejects a GET that announces a body
    let extra = if method == "GET" { String::new() } else { "Content-Type: application/json\r\nContent-Length: 2\r\n".into() };
    let body = if method == "GET" { "" } else { "{}" };
    let req = format!("{method} {path} HTTP/1.1\r\nHost: {addr}\r\n{extra}Connection: close\r\n\r\n{body}");
    s.write_all(req.as_bytes()).ok()?;
    let mut buf = [0u8; 256];
    let n = s.read(&mut buf).ok()?;
    Some(String::from_utf8_lossy(&buf[..n]).lines().next().unwrap_or("").to_string())
}

/// True from the moment the engine is asked to start until Inkbox Remote is
/// back in front. Tools wait for this: an action sent earlier would be covered
/// up when Inkbox Remote comes forward.
static STARTING: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

pub fn starting() -> bool {
    STARTING.load(std::sync::atomic::Ordering::SeqCst)
}

pub fn running() -> bool {
    wda_call("GET", "/status").map(|l| l.contains(" 200")).unwrap_or(false)
}

/// Open the engine app, then come back to Inkbox Remote once it's serving.
pub fn start() {
    if running() {
        return;
    }
    crate::log("engine: starting");
    STARTING.store(true, std::sync::atomic::Ordering::SeqCst);
    #[cfg(target_os = "ios")]
    {
        let u = std::ffi::CString::new(ENGINE_URL).unwrap();
        unsafe { pb_open_url(u.as_ptr()) };
    }
    std::thread::spawn(|| {
        for _ in 0..60 {
            std::thread::sleep(Duration::from_millis(500));
            if running() {
                crate::log("engine: running");
                if let Some(st) = crate::state() {
                    st.wda.revoked.store(false, std::sync::atomic::Ordering::SeqCst);
                    let st = st.clone();
                    crate::spawn(async move {
                        let _ = st.wda.open_url(HOME_URL).await;
                        tokio::time::sleep(Duration::from_millis(600)).await;
                        STARTING.store(false, std::sync::atomic::Ordering::SeqCst);
                        crate::log("engine: ready");
                    });
                } else {
                    STARTING.store(false, std::sync::atomic::Ordering::SeqCst);
                }
                return;
            }
            if !crate::state().map(|s| s.approvals.is_on()).unwrap_or(false) {
                STARTING.store(false, std::sync::atomic::Ordering::SeqCst);
                return; // turned off meanwhile
            }
        }
        STARTING.store(false, std::sync::atomic::Ordering::SeqCst);
        crate::log("engine: didn't come up (after a phone restart it needs the Mac once)");
    });
}

/// Shut the engine down so the "Automation Running" banner goes away.
pub fn stop() {
    std::thread::spawn(|| {
        let r = wda_call("GET", "/wda/shutdown");
        crate::log(format!("engine: shutdown -> {}", r.unwrap_or_else(|| "not running".into())));
    });
}
