# Messages: send a text

- **Known number:** `phone_open_url("sms:+15551234567&body=<url-encoded text>")` opens the thread with the draft typed in.
- Then `phone_request_approval("Text <name>: '<text>'?")`.
- If approved, `phone_tap_text("sendButton")` (older iOS: `"Send"`). Tap it by id, not by coordinates: the suggestion bar above the keyboard can catch nearby taps.
- **Only a name:** open Messages, tap `Compose`, `phone_type("<name>")`, tap the matching suggestion, tap `messageBodyField`, type, ask for approval, send.
- **Existing thread:** conversation rows are labeled starting with the contact name or number, so `phone_tap_text("<name>")` opens it.
- **React to a message:** `phone_long_press` on the bubble, then tap one of the six reactions. For another emoji tap `Add custom emoji reaction`.
