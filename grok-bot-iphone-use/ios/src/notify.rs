//! Approvals via local notifications on the phone (see pb_notify.m).
//!
//! - Control switch: OFF every time the app starts. It turns ON only when the
//!   user flips the switch in the app or taps "Allow" on the agent's request
//!   notification. While ON, a notification with a "Turn off" button stays on
//!   the lock screen. It turns itself OFF after `approval_minutes` without
//!   agent activity (and says so with a notification).
//! - ON starts the automation engine app; OFF shuts it down (see engine.rs).
//! - Per-action asks: phone_request_approval("Send 'hi' to Ray?").
use std::collections::HashMap;
use std::ffi::{CStr, CString};
use std::os::raw::c_char;
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

#[cfg(target_os = "ios")]
extern "C" {
    fn pb_notify_setup();
    fn pb_notify_status() -> i32;
    fn pb_notify_request();
    fn pb_notify_post(id: *const c_char, title: *const c_char, body: *const c_char, cat: *const c_char, delay: f64) -> i32;
    fn pb_notify_remove(id: *const c_char);
}

/// Each answer with the time it arrived.
static ANSWERS: OnceLock<Mutex<HashMap<String, (i32, Instant)>>> = OnceLock::new();
static WAKE: OnceLock<tokio::sync::Notify> = OnceLock::new();
/// An answer that arrived while nobody was waiting still counts for the agent's next retry,
/// but not once it is this old: an old Allow must not approve a new action, and an old
/// Don't allow must not refuse a new request.
const STALE_ANSWER: Duration = Duration::from_secs(120);

fn answers() -> &'static Mutex<HashMap<String, (i32, Instant)>> {
    ANSWERS.get_or_init(Default::default)
}
fn wake() -> &'static tokio::sync::Notify {
    WAKE.get_or_init(tokio::sync::Notify::new)
}

/// Called from Objective-C when the user acts on a notification.
#[no_mangle]
pub extern "C" fn pb_notify_answer(id: *const c_char, value: i32) {
    if id.is_null() {
        return;
    }
    let id = unsafe { CStr::from_ptr(id) }.to_string_lossy().into_owned();
    crate::log(format!("notification {id}: answer {value}"));
    if let Some(st) = crate::state() {
        if id.starts_with("session-") && value != 0 {
            // "Allow" means ON, now: whether or not a tool call is still waiting
            // for the answer (agents give up after ~25 s; people tap later).
            st.approvals.turn_on("you tapped Allow");
        }
        if id.starts_with("active-") && value == 3 {
            st.approvals.turn_off("you turned it off from the notification", false);
        }
    }
    answers().lock().unwrap().insert(id, (value, Instant::now()));
    wake().notify_waiters();
}

#[no_mangle]
pub extern "C" fn pb_notify_log(msg: *const c_char) {
    if !msg.is_null() {
        crate::log(unsafe { CStr::from_ptr(msg) }.to_string_lossy());
    }
}

pub fn setup() {
    #[cfg(target_os = "ios")]
    unsafe {
        pb_notify_setup()
    }
}

fn authorized() -> bool {
    #[cfg(target_os = "ios")]
    {
        let st = unsafe { pb_notify_status() };
        if !matches!(st, 2 | 3 | 4) {
            crate::log(format!("notifications not allowed yet (status {st}); asking again"));
            unsafe { pb_notify_request() };
            return false;
        }
        true
    }
    #[cfg(not(target_os = "ios"))]
    true
}

fn post(id: &str, title: &str, body: &str, category: &str, delay: f64) -> bool {
    crate::log(format!("notify {id}: {title} / {body}"));
    #[cfg(target_os = "ios")]
    {
        let c = |s: &str| CString::new(s.replace('\0', "")).unwrap();
        let (i, t, b, k) = (c(id), c(title), c(body), c(category));
        unsafe { pb_notify_post(i.as_ptr(), t.as_ptr(), b.as_ptr(), k.as_ptr(), delay) == 0 }
    }
    #[cfg(not(target_os = "ios"))]
    {
        // Host testing: auto-allow after a moment.
        let _ = (title, body, category, delay);
        let id = CString::new(id).unwrap();
        std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(1500));
            pb_notify_answer(id.as_ptr(), 1);
        });
        true
    }
}

fn remove(id: &str) {
    #[cfg(target_os = "ios")]
    {
        let i = CString::new(id).unwrap();
        unsafe { pb_notify_remove(i.as_ptr()) }
    }
    #[cfg(not(target_os = "ios"))]
    let _ = id;
}

fn now_secs() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

pub enum Answer {
    Yes,
    No,
    Waiting,
}

struct Pending {
    id: String,
    at: Instant,
}

pub struct Approvals {
    pub enabled: bool,
    pub session: Duration,
    session_until: Mutex<u64>, // unix secs
    pending: Mutex<HashMap<String, Pending>>,
    denied: Mutex<HashMap<String, Instant>>,
    seq: Mutex<u64>,
    was_on: Mutex<bool>,
    active_note: Mutex<Option<String>>,
}

fn session_file() -> Option<std::path::PathBuf> {
    std::env::var_os("HOME").map(|h| std::path::PathBuf::from(h).join(".inkbox").join("pb-session"))
}

fn event(text: &str) {
    if let Some(st) = crate::state() {
        st.live.event(text, None, 0, 0);
    }
}

impl Approvals {
    /// Always starts OFF: opening the app never hands control to the agent.
    pub fn new(enabled: bool, minutes: u64) -> Approvals {
        if let Some(p) = session_file() {
            let _ = std::fs::remove_file(p); // leftover from older builds
        }
        Approvals {
            enabled,
            session: Duration::from_secs(minutes * 60),
            session_until: Mutex::new(0),
            pending: Mutex::new(HashMap::new()),
            denied: Mutex::new(HashMap::new()),
            seq: Mutex::new(0),
            was_on: Mutex::new(false),
            active_note: Mutex::new(None),
        }
    }

    pub fn minutes(&self) -> u64 {
        self.session.as_secs() / 60
    }

    fn extend_session(&self) {
        *self.session_until.lock().unwrap() = now_secs() + self.session.as_secs();
    }

    /// Switch ON (in-app switch or an "Allow" tap). Leaves a lock-screen
    /// notification with a "Turn off" button while control is on.
    pub fn turn_on(&self, why: &str) {
        self.extend_session();
        let mut was = self.was_on.lock().unwrap();
        if *was {
            return;
        }
        *was = true;
        drop(was);
        event(&format!("AI control ON ({why})"));
        crate::log(format!("control on: {why}"));
        let id = format!("active-{}", now_secs());
        post(
            &id,
            "AI agent control is ON",
            &format!(
                "Your AI agent can see and tap this iPhone. Press and hold to turn it off. It turns off by itself after {} min without activity.",
                self.minutes()
            ),
            "PB_ACTIVE",
            0.0,
        );
        if let Some(old) = self.active_note.lock().unwrap().replace(id) {
            remove(&old);
        }
        crate::engine::start();
    }

    /// Switch OFF. `announce` posts a notification saying so (for time-outs,
    /// when the user isn't looking at the app).
    pub fn turn_off(&self, why: &str, announce: bool) {
        *self.session_until.lock().unwrap() = 0;
        let mut was = self.was_on.lock().unwrap();
        let changed = *was;
        *was = false;
        drop(was);
        if let Some(old) = self.active_note.lock().unwrap().take() {
            remove(&old);
        }
        if changed {
            crate::engine::stop();
            event(&format!("AI control OFF ({why})"));
            crate::log(format!("control off: {why}"));
            if announce {
                post(
                    &format!("off-{}", now_secs()),
                    "AI agent control is OFF",
                    &format!("{why}. Your agent will ask again if it needs your iPhone."),
                    "PB_INFO",
                    0.0,
                );
            }
        }
    }

    /// Called every couple of seconds: notices the idle time-out.
    pub fn tick(&self) {
        let was = *self.was_on.lock().unwrap();
        if was && !self.session_active() {
            self.turn_off(&format!("Turned off after {} min without activity", self.minutes()), true);
        }
    }

    pub fn session_until_secs(&self) -> u64 {
        *self.session_until.lock().unwrap()
    }

    pub fn session_active(&self) -> bool {
        *self.session_until.lock().unwrap() > now_secs()
    }

    pub fn is_on(&self) -> bool {
        *self.was_on.lock().unwrap() && self.session_active()
    }

    /// Ask the user (once per `key` until answered); wait up to `wait` for the answer.
    pub async fn ask(&self, key: &str, title: &str, body: &str, wait: Duration) -> anyhow::Result<Answer> {
        if let Some(t) = self.denied.lock().unwrap().get(key) {
            if t.elapsed() < Duration::from_secs(20) {
                return Ok(Answer::No);
            }
        }
        if !authorized() {
            anyhow::bail!(
                "Inkbox Remote isn't allowed to send notifications yet, so it can't ask the user for permission. \
                 Ask the user to open Inkbox Remote and tap Allow on the notifications prompt \
                 (or turn them on in iPhone Settings > Notifications > Inkbox Remote), then call again."
            );
        }
        let id = {
            let mut p = self.pending.lock().unwrap();
            // An answer (Allow, or Don't allow / a swipe, which iOS reports the same way) counts
            // only if it came while the banner was current and is still recent: ask again instead.
            let answered = p
                .get(key)
                .and_then(|x| {
                    let t = answers().lock().unwrap().get(&x.id)?.1;
                    Some(t.duration_since(x.at) < STALE_ANSWER && t.elapsed() < STALE_ANSWER)
                })
                .unwrap_or(false);
            match p.get(key) {
                // still fresh, or already answered while nobody was waiting: use it
                Some(x) if answered || x.at.elapsed() < Duration::from_secs(15) => x.id.clone(),
                _ => {
                    let mut s = self.seq.lock().unwrap();
                    *s += 1;
                    let prefix = if key == "session" { "session" } else { "ask" };
                    let id = format!("{prefix}-{}-{}", now_secs(), *s);
                    // the agent asked again: show the banner again (and drop the old one)
                    if let Some(old) = p.get(key) {
                        remove(&old.id);
                        answers().lock().unwrap().remove(&old.id);
                    }
                    if !post(&id, title, body, "PB_APPROVAL", 0.0) {
                        anyhow::bail!("couldn't post the approval notification");
                    }
                    p.insert(key.to_string(), Pending { id: id.clone(), at: Instant::now() });
                    id
                }
            }
        };
        let deadline = Instant::now() + wait;
        loop {
            let notified = wake().notified();
            if let Some((v, _)) = answers().lock().unwrap().remove(&id) {
                self.pending.lock().unwrap().remove(key);
                remove(&id);
                return Ok(if v == 0 {
                    self.denied.lock().unwrap().insert(key.to_string(), Instant::now());
                    Answer::No
                } else {
                    Answer::Yes
                });
            }
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() || tokio::time::timeout(left, notified).await.is_err() {
                return Ok(Answer::Waiting);
            }
        }
    }

    /// Gate for tools that see or touch the phone.
    pub async fn gate(&self) -> anyhow::Result<()> {
        if !self.enabled {
            return Ok(());
        }
        if self.session_active() {
            self.extend_session();
            return Ok(());
        }
        match self
            .ask(
                "session",
                "Your AI agent wants to control your iPhone",
                "Allow turns on AI control so it can see and tap your screen. Press and hold to choose Don't allow. You can turn it off anytime.",
                Duration::from_secs(25),
            )
            .await?
        {
            Answer::Yes => {
                self.turn_on("you tapped Allow");
                Ok(())
            }
            Answer::No => anyhow::bail!(
                "AI control is OFF and the user tapped \"Don't allow\" on the phone. Do not retry; ask them in chat whether they want you to use their phone."
            ),
            Answer::Waiting => anyhow::bail!(
                "AI control is OFF. A notification on the user's iPhone asks them to turn it on. \
                 Tell the user to tap it, then call this tool again in a few seconds."
            ),
        }
    }
}
