# Troubleshooting

Start with `uv run logs`. It shows each tool call the phone received, how long it took and what happened with approvals.

| What you see | Why | What to do |
|---|---|---|
| Setup says "No iPhone found" | The Mac can't see the phone | Use a cable, unlock the phone, tap Trust, turn on Developer Mode. |
| The build fails at signing | Xcode has no account or certificate | Xcode > Settings > Accounts: add your Apple ID, then Manage Certificates > + > Apple Development. Run setup again. |
| "Untrusted Developer" when opening the app, or setup asks you to trust the developer | First install from this Apple account | Settings > General > VPN & Device Management, tap your Apple ID under Developer App, then Trust, and press Enter in setup. |
| The agent says the phone isn't responding | Inkbox Remote isn't running | Open Inkbox Remote on the phone. Don't swipe it away in the app switcher. |
| It works, then stops during a call | Location wasn't allowed, so iOS paused the app | Open Inkbox Remote and allow Location (While Using). `uv run logs` should show "location on". |
| "AI control is OFF" over and over | Nobody tapped Allow | Tap the notification (check Notification Center), or flip the switch in Inkbox Remote. |
| No notification arrives | Notifications are off for Inkbox Remote | Settings > Notifications > Inkbox Remote > Allow. |
| "The phone is still locked: it needs Face ID or the passcode" | The agent can wake the phone and swipe up, but not pass Face ID or a passcode | Unlock the phone, then let the agent try again. |
| "engine is still starting" and it never starts | The phone restarted, or UI Automation is off | Connect the phone to the Mac once after a restart. Check Settings > Developer > Enable UI Automation. |
| Apps won't open after a week | The 7-day signature expired (free account) | `uv run install` |
| "tunnel agent did not respond" | One tool call took longer than 30 seconds | Have the agent use screenshots instead of `phone_ui_elements` on busy screens. |
| Unauthorized (401) | Wrong token | `uv run token` and give it to the agent again. After `--rotate-tokens` you must also reinstall, which setup does. |
| The agent is slow | Too many small steps | Give it the skill. It teaches deep links and `phone_batch`. |
