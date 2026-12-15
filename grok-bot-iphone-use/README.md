# Grok Bot iPhone use

Lets Grok Bot, or any agent that speaks MCP, see and use your real iPhone: open apps, search, read the screen, tap, type and scroll. You talk to the agent (for example on a Grok Bot voice call) and the phone does the work in your hand.

Nothing but the phone is in the control path. The MCP server and the Inkbox tunnel run inside an app on the iPhone itself, so your Mac is only needed to build and install.

![Grok Bot or any cloud agent calls MCP tools through a tunnel to the MCP server on the iPhone, which drives WebDriverAgent; the Mac is setup only and a human taps Allow](docs/architecture.png)

This template uses the Inkbox tunnel and has been run with Grok Bot. Other MCP agents and other tunnels fit the same shape but are untested here.

The same path, with addresses:

```
Grok Bot ──HTTPS + Bearer token──▶ https://<agent>.inkboxwire.com/mcp
                                    │ Inkbox tunnel (runs on the phone)
                                    ▼
              Inkbox Remote (iPhone app) ── MCP tools, approvals, status screen
                                    │ localhost
                                    ▼
              Inkbox Engine (iPhone app) ── WebDriverAgent: taps, typing, screenshots
```

- **Inkbox Remote** is a normal app. It stays running in the background, holds the tunnel and asks your permission with notifications.
- **Inkbox Engine** does the actual tapping. It only runs while you've allowed control, because iOS shows an "Automation Running" banner whenever it runs.

## You stay in control

- **Off by default.** Every time Inkbox Remote starts, AI control is off. The agent can't see or touch anything.
- **Allow / Don't allow.** When the agent needs the phone, you get a notification. Allow turns control on. There's also a switch in the app.
- **Easy to stop.** While control is on, a notification with a **Turn off AI control** button stays on your lock screen. Control also turns off after 10 minutes with no activity, and when the agent says it's done.
- **Per-action questions.** The agent is told to ask before anything it can't undo, such as sending a message or buying something ("Send 'hi' to Ray?").
- **One secret.** Whoever holds the control token can ask for control of your phone, so treat it like a password. It lives in `.env` (mode 600) and inside the app on your phone.

## What you need

- A Mac with [Xcode](https://apps.apple.com/app/xcode/id497799835), [Rust](https://rustup.rs) and [uv](https://docs.astral.sh/uv/).
- An iPhone on iOS 17 or later with a cable for the first install.
- An Apple ID added in Xcode (Settings > Accounts). A free account works; see [Limits](#limits).
- An Inkbox agent and its API key from the [Inkbox console](https://console.inkbox.ai).

## Setup

**1. Prepare the iPhone** (once):

1. Plug it into the Mac, unlock it and tap **Trust**.
2. Turn on **Settings > Privacy & Security > Developer Mode** (the phone restarts).
3. In Xcode, open **Window > Devices and Simulators** once so it prepares the phone.

**2. Run the wizard:**

```bash
git clone https://github.com/inkbox-ai/agent-templates && cd agent-templates/grok-bot-iphone-use
uv run setup
```

It asks for your Inkbox agent API key (input is hidden), finds your iPhone and signing team, then does the rest:

- makes sure the agent has a tunnel
- generates the access tokens and writes `.env` (mode 600)
- downloads WebDriverAgent (pinned version) into `.build/`
- compiles the phone code, builds both apps, signs them with your Apple account, installs and opens Inkbox Remote

The first build takes several minutes. Running setup again is safe: it reuses saved answers.

**3. Finish on the iPhone:**

1. The first time you install from an Apple account, iOS won't open the apps until you trust the developer: **Settings > General > VPN & Device Management**, tap your Apple ID under Developer App, then **Trust**. Setup shows these steps, then opens Inkbox Remote when you press Enter.
2. In **Inkbox Remote**, allow **Notifications** and **Location (While Using the App)**. Location is only used to keep the app awake in the background, including during calls. It isn't stored or sent anywhere.
3. Turn on **Settings > Developer > Enable UI Automation**.

**4. Connect Grok Bot:**

```bash
uv run prompt   # prints the full prompt to paste into Grok Bot (no secrets in it)
uv run token    # copies the control token to your clipboard for Grok Bot's secret prompt
```

The prompt ([`prompt/grok-prompt.md`](prompt/grok-prompt.md)) is everything Grok Bot needs: the rules, the tools, deep links and app recipes. `uv run prompt | pbcopy` puts it on your clipboard.

For agents that load skills, use [`skill/inkbox-iphone/SKILL.md`](skill/inkbox-iphone/SKILL.md) instead. The same text is served by the `phone_guide` tool, so any agent can read it from the phone.

**5. Try it.** Ask: "Open Amazon on my phone and find a Canon camera." Tap **Allow** when the notification arrives.

## Commands

| Command | What it does |
|---|---|
| `uv run setup` | First-time setup. Safe to run again. `--rotate-tokens` makes new tokens. |
| `uv run install` | Rebuild and reinstall with the saved settings. |
| `uv run prompt` | Print the prompt to paste into Grok Bot. |
| `uv run token` | Copy the control token to the clipboard without printing it. |
| `uv run logs` | Show what the phone did: every tool call, how long it took, approvals. |
| `uv run cursor <video>` | Draw the agent's cursor onto a screen recording from the phone. See below. |

Run `uv run install` when:

- the apps stop opening after 7 days (free Apple accounts; see below)
- you changed the code, a playbook or the skill
- you installed new apps on the phone and want the agent to open them by name

## Show the agent's cursor in a video

iOS doesn't let an app draw over other apps, so there's no live cursor on the phone. For demo videos you can add one afterwards:

1. Start a screen recording on the iPhone (Control Center), let the agent work, stop the recording.
2. Get the video onto your Mac (AirDrop works).
3. Run `uv run cursor recording.mp4`. Add `--name Grok --badge logo.png` to put your agent's name and logo on the cursor. `--style` picks the look: `tag` (default), `bubble`, `pin` or `arrow`.

The phone app records every touch the agent makes with its exact position and time. The command fetches that record, lines it up with the recording, and writes `recording-cursor.mp4` with a cursor that glides to each tap and follows each scroll. It needs [ffmpeg](https://ffmpeg.org) (`brew install ffmpeg`).

The record is kept in the app's memory only. Run the command before you reinstall or restart Inkbox Remote, or the touches are gone.

## Tools the agent gets

| Tool | What it does |
|---|---|
| `phone_guide` | The skill: how to drive the phone fast. |
| `phone_screenshot`, `phone_ui_elements`, `phone_status` | Look at the screen, list its elements, check lock/battery. |
| `phone_recent` | The last few screen states from the phone's 90-second memory, as text. Answers in about half a second. |
| `phone_open_url`, `phone_open_app`, `phone_list_apps` | Jump straight to a screen with a link, or open an app. |
| `phone_tap`, `phone_tap_text`, `phone_double_tap`, `phone_long_press` | Tap by coordinates or by visible text. |
| `phone_type`, `phone_scroll`, `phone_swipe`, `phone_press_button` | Type, scroll, drag, home/lock/volume. |
| `phone_batch` | Run up to 12 of the steps above in one call. |
| `phone_request_approval` | Ask you Allow / Don't allow on the phone. |
| `phone_release` | Turn AI control off. |
| `phone_app_playbook` | Per-app notes from [`playbooks/`](playbooks). |

## Limits

- **Free Apple accounts sign apps for 7 days.** After that, run `uv run install` again. A paid developer account lasts a year.
- **After a phone restart**, Inkbox Remote opens on its own, but the engine won't start until the Mac connects to the phone once (plug it in, or be on the same Wi-Fi with Xcode's "Connect via network"). This is Apple's rule for apps installed from Xcode.
- **Don't swipe Inkbox Remote away** in the app switcher. If you do, the agent can't reach the phone until you open the app again.
- **Screen lock and hardware buttons stop automation.** Control then turns off, and the next request asks you again.
- **The banner.** iOS shows "Automation Running" while control is on. It goes away when control turns off.
- **One request at a time, 30 seconds each.** A single tool call that takes longer than 30 seconds is cut off by the tunnel.
- **Battery.** The app stays awake in the background, which uses some battery. You'll see the location indicator while it runs.

## Safety notes

- The agent sees whatever is on your screen while control is on, including messages and notifications. Turn control off when you're done.
- The control token is baked into the Inkbox Remote app bundle together with the agent's API key. Anyone with your unlocked phone and developer tools could extract them. Use an API key scoped to this one agent, and rotate with `uv run setup --rotate-tokens` if you think a token leaked.
- Payment sheets, Face ID and passcode screens are left to you. The skill tells the agent never to work around them.
- `.env` and `.build/` hold secrets and are git-ignored. Don't commit them.

## More

- [How it works](docs/how-it-works.md): the two apps, permission flow and code layout.
- [Troubleshooting](docs/troubleshooting.md): what to do when something doesn't work.
- [Playbooks](playbooks/README.md): add per-app notes for your agent.
