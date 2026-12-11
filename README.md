# agent-templates

Ready-made setups that plug outside services into an Inkbox agent. Each template is a top-level folder with its own README and a `uv run setup` wizard.

| Template | What it does |
|---|---|
| [`grok-bot-iphone-use`](grok-bot-iphone-use) | Lets Grok Bot (or any MCP agent) see and use your real iPhone. The MCP server and tunnel run on the phone itself, and you approve control with a notification. |
| [`robinhood-mcp`](robinhood-mcp) | Gives an agent's phone calls Robinhood tools (portfolio, quotes, orders). The Robinhood MCP is served through the agent's tunnel and protected by a bearer key. |

## Adding a template

1. Create a top-level `<name>/` folder with a `README.md` that covers what it does, the setup steps and the safety notes.
2. Make setup one command: `uv run setup` (Python 3.12, managed by [uv](https://docs.astral.sh/uv/)).
3. Keep secrets in a git-ignored `.env` (mode 600). Never commit keys, OAuth tokens, logs or third-party assets.
