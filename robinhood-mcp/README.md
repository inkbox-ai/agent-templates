# Robinhood MCP for Inkbox call agents

Gives an Inkbox agent's phone calls access to your Robinhood account: portfolio, positions, quotes, research and, if you allow it, orders.

```
caller ─▶ Inkbox call agent ──HTTPS + Bearer key──▶ https://<agent>.inkboxwire.com/mcp
                                                     │ Inkbox tunnel
                                                     ▼
                                    this bridge (127.0.0.1) ──mcp-remote / OAuth──▶ agent.robinhood.com/mcp/trading
```

## Setup

```bash
git clone https://github.com/inkbox-ai/agent-templates && cd agent-templates/robinhood-mcp
npm install && npm run setup
```

The wizard does three things, then sets everything up:

1. **Prints a Robinhood sign-in link.** Open it and approve access.
2. **Asks for the callback URL.** After you approve, the browser lands on a `http://localhost:43335/oauth/callback?code=…` page. That page may not load, which is fine. Copy the URL from the address bar and paste it in. You don't need SSH port forwarding.
3. **Asks for your Inkbox agent API key.** If you don't have an agent yet, it prints a console link that opens the "create agent" dialog, plus the API keys page for minting a key scoped to the agent. Input is hidden, so the key stays out of screen recordings.

Then it:

- finds the agent and makes sure it has a tunnel
- generates a bridge key and writes `.env` (mode 600)
- starts the bridge in the background on the agent's tunnel
- adds the endpoint and key to the agent's hosted call MCP connections, then tests it and syncs the tool list
- serves Robinhood's icon at `/favicon.ico` so the Inkbox console shows it
- ends with a link to the agent's page in the console

Running setup again is safe. It keeps the existing bridge key unless you pass `--rotate-key`, and it updates the existing connection rather than adding a second one.

| Flag | Effect |
|---|---|
| `--all-tools` | Allow trading tools. The default is read-only. |
| `--rotate-key` | Generate a new bridge key and update the connection with it. |
| `--fresh-login` | Delete the saved Robinhood sign-in and sign in again. |

## Running it

- `./restart.sh` (re)starts the bridge, and `./stop.sh` stops it. Logs go to `bridge.log`.
- After a reboot, run `./restart.sh`. The Robinhood sign-in is saved in `.mcp-auth/`, so you don't sign in again.
- `npm run call -- <tool> '<json>'` calls one Robinhood tool directly. This skips the bridge's tool filter, so it's for operator use, such as placing a one-off order yourself.

## Safety

- **Read-only by default.** Only tools Robinhood marks `readOnlyHint` are exposed, which is 57 of 87 today. Order, cancel, exercise and watchlist/alert writes are hidden and blocked.
- **Hosted call agents run MCP tools without asking first.** With `--all-tools`, anyone the agent's contact rules let through could have it place an order. Lock down contact rules before you enable trading, and consider Robinhood's own trade-approval setting.
- Robinhood only lets the agent trade in the one account it marks agent-enabled (`agentic_allowed`). Other accounts are read-only to it.
- `/mcp` requires `Authorization: Bearer <BRIDGE_API_KEY>`. Only `/healthz` and `/favicon.ico` are public. Tool arguments are never logged.
