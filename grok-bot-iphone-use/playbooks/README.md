# Playbooks

Short, tested notes per app that the agent can fetch with `phone_app_playbook("<bundle id>")`.

- One folder per app, named by bundle id: `playbooks/com.amazon.Amazon/search.md`.
- All `.md` files in a folder are joined and baked into the Inkbox Remote app at build time. Run `uv run install` after editing.
- Write them for the tools the agent has (`phone_open_url`, `phone_tap_text`, `phone_batch`…). Prefer button labels and accessibility ids over coordinates, which change between phone models.
- Say where the agent must stop and ask (`phone_request_approval`), for example before sending or paying.
- Don't put names, phone numbers, addresses or other personal details in playbooks you share.

Find an app's bundle id with `phone_list_apps`.
