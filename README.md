# agent-templates

Ready-made setups that plug outside services into an Inkbox agent. Each template sits in its own folder under `templates/` and has its own README and a `npm run setup` wizard.

| Template | What it does |
|---|---|
| [`robinhood-mcp`](templates/robinhood-mcp) | Gives an agent's phone calls Robinhood tools (portfolio, quotes, orders). The Robinhood MCP is served through the agent's tunnel and protected by a bearer key. |

## Adding a template

1. Create `templates/<name>/` with a `README.md` that covers what it does, the setup steps and the safety notes.
2. Make setup one command: `npm install && npm run setup`.
3. Keep secrets in a git-ignored `.env` (mode 600). Never commit keys, OAuth tokens, logs or third-party assets.
