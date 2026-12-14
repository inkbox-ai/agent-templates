# How it works

![The control path: agent, tunnel, the two apps on the iPhone, with the Mac for setup only](architecture.png)

## Two apps

iOS only lets an app control other apps through Apple's UI-testing system (XCTest). An app that uses it shows an "Automation Running" banner for as long as it runs, and it can't be started quietly. So the template installs two apps:

| App | What it is | When it runs |
|---|---|---|
| **Inkbox Remote** | A normal app with the Rust library in [`ios/`](../ios) linked in. It runs the Inkbox tunnel, a small HTTP server on localhost (the MCP tools), the status screen and the notifications. | Always, in the background. It stays awake with a low-accuracy location session, which also survives phone and voice calls, plus silent audio as a backup. |
| **Inkbox Engine** | Stock [WebDriverAgent](https://github.com/appium/WebDriverAgent), unmodified. It does the taps, typing and screenshots over `127.0.0.1:8100`. | Only while AI control is on. |

When control turns on, Inkbox Remote opens the engine with a private link (`inkboxengine://`), waits for it to answer, then brings itself back to the front. When control turns off, it asks the engine to shut down, and the banner disappears.

## A request, end to end

1. The agent calls `https://<agent>.inkboxwire.com/mcp` with the control token.
2. Inkbox's edge forwards it through the tunnel to Inkbox Remote on the phone.
3. If AI control is off, Inkbox Remote posts the Allow / Don't allow notification and waits up to 25 seconds. If nobody answers, the tool returns "AI control is OFF", and the agent retries. Each retry shows the banner again, and a late tap on Allow still turns control on. An answer that arrives while nobody is waiting counts for the agent's next retry for up to 2 minutes; after that, and for a banner that was left for minutes, the next request asks again. The same holds for the per-action questions from `phone_request_approval`.
4. With control on, the tool talks to the engine on localhost and returns text plus (usually) a screenshot.

## Screen memory

While control is on, Inkbox Remote reads the screen's elements in the background: about once a second while the screen is changing, and every several seconds once it sits still. It keeps the distinct states of the last 90 seconds in memory. `phone_recent` answers from that memory, so the agent gets the current screen as text in about half a second, plus what changed after each of its actions. Tools always go first: the reader never starts while a tool is using the phone. The memory is wiped when control turns off, and nothing is written to disk.

## Notifications

No notification server is involved. The notifications are local ones the app posts itself, so they work on a free Apple account.

## Code layout

| Path | What's there |
|---|---|
| `ios/src/lib.rs` | Start-up, config, status for the app screen. |
| `ios/src/http.rs` | HTTP server and token checks. |
| `ios/src/mcp.rs` | The MCP tools, `phone_batch`, startup instructions. |
| `ios/src/notify.rs`, `pb_notify.m` | The control switch, approvals and notifications. |
| `ios/src/history.rs` | The 90-second screen memory behind `phone_recent`. |
| `ios/src/trace.rs` | The record of every touch (position and time) behind `uv run cursor`. |
| `ios/src/engine.rs` | Starting and stopping the engine app. |
| `ios/src/wda.rs`, `device.rs` | WebDriverAgent client and phone actions. |
| `ios/src/pb_ui.m` | The status screen. |
| `ios/src/pb_keepalive.m` | Staying awake in the background. |
| `ios/build-ios.sh` | Builds, renames, signs and installs both apps. |
| `ios/assets/` | Icon artwork and the script that renders it. |
| `src/grok_bot_iphone_use/` | The `uv run` commands. |
| `prompt/grok-prompt.md` | The prompt `uv run prompt` prints for Grok Bot. |
| `skill/inkbox-iphone/SKILL.md` | The agent skill. Also compiled into the app as `phone_guide`. |
| `playbooks/` | Per-app notes, baked into the app at build time. |

## Endpoints on the tunnel

| Path | Auth | What |
|---|---|---|
| `/mcp` | `Authorization: Bearer <control token>` | MCP (Streamable HTTP, JSON responses) |
| `/t/<control token>/mcp` | token in the path | Same, for clients that can't set headers |
| `/debug/log?k=<control token>` | control token | Recent activity (`uv run logs`) |
| `/debug/trace?k=<control token>` | control token | Every touch with position and time (`uv run cursor`) |
| `/healthz` | none | Returns `ok` when the app is reachable |

## Changing things

- **Idle timeout, port:** `approval_minutes` and `port` in the config written by `build.py` (`write_phone_config`).
- **App names:** set `IPH_APP_NAME` / `IPH_ENGINE_NAME` before `uv run install`.
- **iOS deployment target:** set `IPH_MIN_IOS` before `uv run install` (default 15.0, the lowest current Xcode accepts).
- **Skill text:** edit `skill/inkbox-iphone/SKILL.md`, then `uv run install`.
- **Testing the Rust code on the Mac:** `cargo build` in `ios/` builds a host version in which notifications auto-approve. See `ios/examples/host.rs`.
