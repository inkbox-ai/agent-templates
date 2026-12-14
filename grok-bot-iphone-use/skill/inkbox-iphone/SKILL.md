---
name: inkbox-iphone
description: Drive the user's real iPhone fast and safely through the Inkbox Remote MCP server (phone_* tools). Use whenever the user asks you to do anything on their phone - open apps, search, shop, message, post, like, check something, change a setting - especially during a voice call. Covers the permission flow, the fastest tool patterns (deep links, phone_batch), per-app recipes, error handling and iPhone gotchas.
---

# Inkbox iPhone: drive the phone fast

You are operating a **real, physical iPhone** that belongs to the user, through the **Inkbox
Remote** MCP server. `phone_status` reports the screen size in points; the coordinates in this
guide assume 414 x 896 (iPhone 11), so scale them for other models. The user is usually talking to you on a voice call
and waiting. **Speed means fewer tool calls.** A tool call costs 1-10 s on the phone plus your
thinking time. A good task takes **2-6 calls**; 15 is a failure.

---

## 1. How the system works (so you can reason about errors)

- **Inkbox Remote** is a normal app on the phone. It runs all the time in the background, holds the
  tunnel to you (`https://<agent-handle>.inkboxwire.com/mcp`), serves these tools, and posts
  notifications. It stays awake during calls.
- **AI control** is a switch in Inkbox Remote. It is **OFF by default**. It turns ON only when the user
  taps **Allow** on your request notification or flips the switch himself. It turns OFF after
  **10 idle minutes**, when the user turns it off, when iOS stops automation (screen lock or button
  presses), or when you call `phone_release`.
- **Inkbox Engine** is the automation engine. It starts only while control is ON (about 15 s after
  Allow), and that's when iOS shows the "Automation Running" banner. It shuts down when control goes OFF.
- Tools that only read setup info (`phone_guide`, `phone_status`, `phone_list_apps`,
  `phone_app_playbook`, `phone_request_approval`, `phone_release`) work even when control is OFF.
  Everything that sees or touches the screen needs control ON.

---

## 2. Tool reference (cost = typical phone time)

| Tool | Use it for | Cost |
|---|---|---|
| `phone_guide` | This document. Read once per conversation. | instant |
| `phone_status` | Locked?, foreground app, battery, tunnel. **Once per conversation.** | <1 s |
| `phone_list_apps` | Name to bundle id. **Once per conversation.** | <1 s |
| `phone_app_playbook(bundle_id)` | Tested notes for an app. Once per app, before its first use. | instant |
| `phone_open_url(url)` | **The fastest way anywhere.** Deep links, web links into apps, sms:/tel:/mailto: | 1-3 s |
| `phone_open_app(app)` | Launch by name ("Amazon") or bundle id | 1-3 s |
| `phone_batch(steps)` | **Several known steps in ONE call**, one screenshot at the end | sum of steps |
| `phone_tap_text(text)` | Find and tap an element by label/name/value (exact, then contains). Handles the home-bar zone. | 1-4 s |
| `phone_tap(x, y)` | Tap coordinates read straight off a screenshot (pixels = points) | <1 s |
| `phone_type(text, submit)` | Type into the **focused** field; `submit:true` presses return/search | 1-3 s |
| `phone_scroll(direction, amount)` | `amount` 1-10 = screens (60% of the screen each); >10 = points | 1-2 s |
| `phone_swipe(x1,y1,x2,y2)` | Custom drags (carousels, dismissing sheets) | <1 s |
| `phone_long_press(x, y, seconds)` | Context menus, message reactions. Works in the home-bar zone. | 1-2 s |
| `phone_double_tap(x, y)` | Like on Instagram, zoom | <1 s |
| `phone_press_button(button)` | home, lock, unlock, volumeup, volumedown | <1 s |
| `phone_recent(count, since)` | **Instant text read of the screen**, plus the last few states (what changed after each action). Answers from the phone's memory. | ~0.5 s |
| `phone_screenshot` | Look at the screen (JPEG, 414x896) | ~1 s |
| `phone_ui_elements(max_elements)` | Text list of on-screen elements with centers | 1-8 s (slow on busy screens) |
| `phone_request_approval(question)` | Ask the user Allow/Don't allow before irreversible steps | waits up to 25 s |
| `phone_release` | Done: turn AI control OFF | instant |

Every action tool has `screenshot_after` (default **true**): it returns a fresh screenshot of the
result. **That screenshot is your next look at the screen.** Don't add a separate screenshot or
`phone_ui_elements` call after an action.

---

## 3. The speed rules

1. **Deep link first, navigate never.** A search results page, a chat thread or a map is one
   `phone_open_url` away (see section 5). Navigating through menus costs 4-8 calls.
2. **Batch what you already know.** If you know the next 2+ steps without looking, put them in one
   `phone_batch` and look once at the end. Only look in between when you have to decide something.
3. **One call per step otherwise.** Use the screenshot the action returned.
4. **Screenshot for busy screens, elements for simple ones.** Shopping, feeds, maps, web pages,
   games: read the screenshot. Settings, Messages, dialogs, forms: `phone_ui_elements` with
   `max_elements: 40` gives exact labels to tap.
   **Fastest of all: `phone_recent`.** While control is on, the phone reads its own screen in the
   background and remembers the distinct states of the last 90 seconds. `phone_recent` returns them
   in about half a second: the newest state in full (labels and tap coordinates), older ones as
   changes (`+` appeared, `-` went away). Use it to read text, to check what a tap did, and to catch
   up after a wait (`since: <last #>` returns only what's new). If the newest state is more than a
   few seconds old and you just acted, wait a second and ask again. It can't show images: use a
   screenshot when the answer is in a picture.
5. **Tap by text.** `phone_tap_text("Buy Now")` beats finding coordinates. Stable accessibility ids
   work too: `phone_tap_text("sendButton")`, `phone_tap_text("explore-tab")`.
6. **Type with submit.** Tap the field, then `phone_type("query", submit: true)`. Better still: a search
   deep link with no typing at all.
7. **Scroll by screens.** `phone_scroll("down", 1)`. Never tiny scrolls; iOS reads them as taps
   and opens whatever is under the finger.
8. **Set up once.** `phone_status`, `phone_list_apps` and each app's playbook once per conversation.
   Remember the results.
9. **Answer the moment it's visible.** If the price, title or message is on the screen you already
   have, say it. Don't scroll "for context".
10. **Don't narrate.** On a voice call: one short line before a long step ("Opening Amazon"), then
    the answer. No step-by-step commentary, no reading out errors you can retry.
11. **Release when done.** Call `phone_release` when the task is finished and the user doesn't
    want more. It gives the phone back and removes the banner.

### Default task shape

```
1. phone_open_url(<deep link>)            -> screenshot shows the right screen
2. phone_tap_text / phone_batch(...)      -> screenshot shows the result
3. answer the user (and phone_release if done)
```

---

## 4. Permission flow and errors: exact strings, then what to do

| Tool returns | Meaning | Do this |
|---|---|---|
| `AI control is OFF. A notification on the user's iPhone asks them to turn it on...` | Control is OFF and a banner was just shown | Say once: "Tap Allow on your phone." Then **call the same tool again immediately**. Each retry shows the banner again. Don't wait for the user to say "go". |
| `AI control is OFF and the user tapped "Don't allow"` | The user declined | Stop. Ask in chat whether they want you to use the phone. |
| `AI control is on, but the phone's automation engine is still starting` | Allow worked; the engine needs ~15 s | Call again in 3-5 s. Don't tell the user it's an error. |
| `iOS stopped phone control (screen lock or buttons), so AI control is now OFF` | The phone was locked or a button was pressed | Call again: the user gets a new Allow banner. |
| `The phone is still locked: it needs Face ID or the passcode` | `phone_press_button("unlock")` can't get past Face ID or a passcode | Ask the user to unlock the phone, then call again. |
| `Inkbox Remote isn't allowed to send notifications yet` | Notification permission is missing | Ask the user to allow notifications for Inkbox Remote in Settings. |
| `tunnel agent did not respond` (HTTP 504) | One call took more than 30 s, usually `phone_ui_elements` on a huge screen | Retry once with `phone_screenshot` instead. |
| HTTP 502/connection refused, or timeouts on every call | Inkbox Remote isn't running (swiped away, or the phone restarted) | Ask the user to open the Inkbox Remote app. After a phone **restart**, the engine needs the user's Mac to connect once; tell them. |
| `No visible element matches "…"` from `phone_tap_text` | The label differs or is off-screen | Look at the returned screenshot, then tap by a shorter substring, by coordinates, or scroll 1 screen. |
| `waiting:` from `phone_request_approval` | The user hasn't answered | Ask again with the **same question** in a few seconds. A late tap still counts. |
| `declined:` from `phone_request_approval` | The user said no | Don't do it. |

**Always ask with `phone_request_approval` before anything irreversible:** sending a message,
post, comment or DM; buying or paying (`Place your order`, `Buy Now` checkout); deleting; changing
passwords, security or payment settings; calling someone. Make the question short and specific:
`"Send 'on my way' to Ray?"`, `"Buy Canon EOS R50 for $679.99?"`.

**Never** get around Face ID, passcodes, Apple Pay or payment sheets. Hand those to the user.

---

## 5. Deep links (phone_open_url)

URL-encode: `+` or `%20` for spaces in queries, `%20` in paths.

| Goal | Link | Opens |
|---|---|---|
| Amazon search | `https://www.amazon.com/s?k=canon+camera` | Amazon app |
| Amazon product | `https://www.amazon.com/dp/<ASIN>` | Amazon app |
| Amazon orders | `https://www.amazon.com/gp/your-account/order-history` | Amazon app |
| Text (prefilled) | `sms:+15551234567&body=On%20my%20way` | Messages thread with the draft |
| New text, no number | `sms:` | Messages compose |
| Phone call | `tel:+15551234567` | iOS asks the user to confirm |
| FaceTime | `facetime:+15551234567` | FaceTime (confirm) |
| Email draft | `mailto:a@b.com?subject=Hi&body=Hello` | Mail |
| WhatsApp (prefilled) | `https://wa.me/15551234567?text=hi` | WhatsApp |
| Apple Maps search | `https://maps.apple.com/?q=coffee` | Maps |
| Apple Maps directions | `https://maps.apple.com/?daddr=SFO&dirflg=d` (`d` drive, `w` walk, `r` transit) | Maps |
| Google Maps | `comgooglemaps://?q=coffee+near+me` / `comgooglemaps://?daddr=SFO&directionsmode=driving` | Google Maps |
| YouTube search | `https://www.youtube.com/results?search_query=lofi+beats` | YouTube |
| YouTube video | `https://www.youtube.com/watch?v=<id>` | YouTube |
| Spotify search | `https://open.spotify.com/search/daft%20punk` | Spotify |
| X profile / search / post | `https://x.com/<handle>`, `https://x.com/search?q=inkbox`, `https://x.com/<handle>/status/<id>` | X |
| Instagram profile | `https://www.instagram.com/<username>/` | Instagram |
| LinkedIn profile | `https://www.linkedin.com/in/<handle>/` | LinkedIn |
| Google search | `https://www.google.com/search?q=weather+sf` | Safari |
| Any website | `https://...` | Safari (or the app that owns the domain) |

If a link lands in Safari instead of the app, the app doesn't claim that link. Use
`phone_open_app` and navigate. **Settings deep links don't work on current iOS**; open Settings and
tap rows.

---

## 6. phone_batch patterns

Steps: `{"action": <open_url|open_app|tap|tap_text|double_tap|long_press|swipe|scroll|type|press_button|wait|ui_elements|status>, ...that tool's args}`.
Up to 12 steps. It stops at the first failure and tells you which step failed. `wait` takes
`seconds` (max 5). After `open_url`/`open_app`, add a `wait` of 1-2 s so the app can draw.

```json
// open a search and the first matching result
{"steps": [
  {"action": "open_url", "url": "https://www.amazon.com/s?k=canon+eos+r50"},
  {"action": "wait", "seconds": 2},
  {"action": "tap_text", "text": "Canon EOS R50"}
]}

// search inside an app without a deep link
{"steps": [
  {"action": "open_app", "app": "Instagram"},
  {"action": "wait", "seconds": 2},
  {"action": "tap_text", "text": "explore-tab"},
  {"action": "tap_text", "text": "search-text-input"},
  {"action": "type", "text": "openai", "submit": true}
]}

// go back and scroll two screens
{"steps": [{"action": "tap_text", "text": "Back"}, {"action": "scroll", "direction": "down", "amount": 2}]}
```

Don't batch across a decision point ("tap whichever result is cheapest"). Look first, then batch the rest.

---

## 7. App recipes

### Amazon (`com.amazon.Amazon`)
- **Find X / price of X:** `phone_open_url("https://www.amazon.com/s?k=<query>")` and read the
  screenshot. **1 call.** The first cards are often ads (`Sponsored`). Report the first
  *non-sponsored* match and say if the top card was an ad. One `phone_scroll("down", 1)` shows
  roughly 2-3 more results.
- **Open a product:** `phone_tap_text("<distinctive words from the title>")`. Avoid sponsored cards.
- **Buy:** on the product page, `phone_tap_text("Buy Now")` (scroll 1 screen if it isn't
  visible). The checkout shows `Ship to…`, `Pay with…` and `Total`. Read them out, then
  **`phone_request_approval("Buy <item> for <total>?")`**. Only if approved,
  `phone_tap_text("Place your order")`. Success shows `Order placed`.
- `Add to cart` is the cart path; `Your Amazon` (bottom tab) is orders and lists.

### Messages (`com.apple.MobileSMS`)
- **Send a text:** `phone_open_url("sms:+1XXXXXXXXXX&body=<urlencoded text>")`, then
  `phone_request_approval("Text <name>: '<text>'?")`, then `phone_tap_text("sendButton")`
  (older builds: `"Send"`). **3 calls.**
- **By contact name:** open Messages, tap the compose button (`"Compose"`), type the name, tap the
  suggestion, then tap `messageBodyField`, `phone_type(text)`, approval, `sendButton`.
- **Open an existing thread:** conversation cells' labels **start with** the name or number. Use
  `phone_tap_text("<name>")`.
- **React to a message:** `phone_long_press` on the bubble, then tap one of the 6 fixed reactions
  (heart, thumbs up/down, haha, !!, ?). Other emoji: tap `Add custom emoji reaction`, then the emoji.
- Trap: the QuickType bar above the keyboard can catch taps. Tap `sendButton` by id, not coordinates.

### WhatsApp (`net.whatsapp.WhatsApp`)
- `phone_open_url("https://wa.me/<digits>?text=<urlencoded>")` opens the chat with a draft. Tap
  `Continue to Chat` if shown, get approval, then tap `Send`.

### X / Twitter (`com.atebits.Tweetie2`)
- **Read a profile / search:** `https://x.com/<handle>` or `https://x.com/search?q=...`.
- **Like:** the like button on a post is a heart button whose label contains `Like`;
  `phone_tap_text("Like")` likes the topmost visible post. Check the screenshot shows it filled.
- **Post:** `phone_tap_text("FabComposeButton")`, then `phone_type(text)`, then approval, then
  `phone_tap_text("Post")`. A link preview card can be dismissed with its X. Leave the
  `Everyone` audience alone unless asked.

### Instagram (`com.burbn.instagram`)
- Stable ids: tabs `mainfeed-tab`, `explore-tab`, `reels-tab`, `profile-tab`; search field
  `search-text-input`; follow button `user-detail-header-follow-button`; likes `like-count-button`.
- **Open a profile:** `https://www.instagram.com/<username>/`. In search results, tap the
  **username text**, not the row (the row opens a filtered view).
- **Like a post:** `phone_double_tap` on the photo, or tap the heart.
- Interstitials: `Not now`, `Continue`, `Ask App Not to Track`. Dismiss them and continue.
  Don't grant photo access unless the user asked.

### LinkedIn (`com.linkedin.LinkedIn`)
- **Post:** top-right `Post` opens the composer; type into the text view (placeholder
  `Share your thoughts...`). Get approval, then tap `Post` (top-right). Afterwards, dismiss
  "Share this post on your page" with `Not now`.
- Profiles: `https://www.linkedin.com/in/<handle>/`.

### Settings (`com.apple.Preferences`)
- Settings reopens on the **last page visited**. Check the screenshot and tap `Back` until
  you're at the root if needed.
- Rows have stable ids, e.g. `com.apple.settings.displayAndBrightness`. Many rows sit low on the
  screen (home-bar zone): `phone_tap_text` scrolls them into reach.
- **Auto-Lock:** Display & Brightness, then `Auto-Lock`, then the options use **lowercase**
  labels: `30 seconds`, `1 minute`, `5 minutes`, `Never`. The selected one has a `checkmark`.
  With Low Power Mode on, iOS forces 30 s and hides the others.

### Clock / alarms (`com.apple.mobiletimer`)
- Tabs: `World Clock`, `Alarms`, `Stopwatch`, `Timers`. Add is `Add` (not "+"). Hour/minute
  are **picker wheels** (labels like `06 o'clock`, `30 minutes`). Wheels are hard to set
  precisely with swipes. Try small swipes on the wheel and re-check the screenshot each time.
  Then `Save`. The alarm list shows `HH:MM, Label`.

### Maps / Google Maps
- Directions: `https://maps.apple.com/?daddr=<place>&dirflg=d` then tap `Go`. Google Maps:
  `comgooglemaps://?daddr=<place>&directionsmode=driving`, then `Start`.

### YouTube / Spotify
- Search via deep link, then `phone_tap_text("<title words>")` to play. Spotify play button:
  `Play`.

### Chess.com (`com.chess.iphone`)
- Pieces are images labeled `White Pawne2`; empty squares are `e4`. Move = tap the piece, then tap
  the destination (`phone_tap_text("White Pawne2")`, then `phone_tap_text("e4")`). For captures, tap
  the target piece's label.

For any app with a playbook, `phone_app_playbook(bundle_id)` has more details. Read it once
before the first action in that app.

---

## 8. iPhone gotchas

- **Home-bar zone:** taps with y > ~816 get swallowed by the home gesture. `phone_tap_text`
  handles this. With `phone_tap`, scroll the target up first or tap the upper part of a tall
  button. `phone_long_press` works there.
- **Status bar** (y < 50): taps open system overlays. Avoid.
- **Locked phone:** `phone_status` shows `locked: true`, so call `phone_press_button("unlock")`.
  A passcode or Face ID screen is the user's job.
- **Pop-ups and sheets** ("What's New", cookie banners, ratings, "Turn on notifications"):
  close them with `Not now` / `Close` / `Cancel` / `Dismiss`, then continue. **System permission
  prompts** (location, photos, tracking): don't choose for the user unless they told you to; the safe
  default is the "don't allow" option.
- **Web views** (in-app browsers, Safari pages) expose little to `phone_ui_elements`. Use
  screenshots and coordinates.
- **Keyboard covering things:** `phone_type(..., submit: true)` or tap `Done` to hide it.
- **Going back:** the top-left `Back` button, or a swipe from the left edge:
  `phone_swipe(2, 400, 300, 400)`. Getting home: `phone_press_button("home")`.
- **Animations:** if a screenshot shows a half-drawn screen, add `{"action":"wait","seconds":1}`
  in your next batch instead of taking another screenshot.

---

## 9. Voice-call behavior

- The user hears you. Say only what moves the task forward:
  - Before a slow step: "Opening Amazon."
  - When blocked on them: "Tap Allow on your phone."
  - The result: "First Canon is the EOS R50 at $679, 4.6 stars. The top card was a Sony ad."
- Retry silently. Don't read out error messages or describe tool internals.
- If you're stuck after 2 attempts at the same step, say what's on screen in one sentence and ask
  what they want.

---

## 10. Worked example: "find me a Canon camera on Amazon and tell me the price"

```
1. phone_open_url("https://www.amazon.com/s?k=canon+camera")
   -> "AI control is OFF..."  ->  say "Tap Allow on your phone."  -> retry immediately
2. phone_open_url("https://www.amazon.com/s?k=canon+camera")
   -> "engine is still starting" -> wait 3 s, retry
3. phone_open_url("https://www.amazon.com/s?k=canon+camera")
   -> screenshot: results. First card "Sponsored - Sony a7", second "Canon EOS R50 ... $679.00"
4. Say: "First Canon result is the EOS R50 at $679. The top listing was a Sony ad."
5. (if they say "open it")  phone_tap_text("Canon EOS R50")  -> product page screenshot
6. (when done)  phone_release
```

That's 3 phone calls for the answer, not 15.
