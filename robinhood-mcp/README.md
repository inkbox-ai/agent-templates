# Robinhood MCP for Inkbox call agents

Gives an Inkbox agent's phone calls access to your Robinhood account: portfolio, positions, quotes, research and, if you allow it, orders.

```
caller ─▶ Inkbox call agent ──HTTPS + Bearer key──▶ https://<agent>.inkboxwire.com/mcp
                                                     │ Inkbox tunnel (in-process, no local port)
                                                     ▼
                                    bridge (Python) ──MCP + OAuth──▶ agent.robinhood.com/mcp/trading
```

## Setup

Requires [uv](https://docs.astral.sh/uv/). uv installs Python 3.12 if you don't have it.

```bash
git clone https://github.com/inkbox-ai/agent-templates && cd agent-templates/robinhood-mcp
uv run setup
```

![Robinhood sign-in step](docs/setup-sign-in.png)

The wizard asks for three things:

1. **Robinhood sign-in.** It prints a link. Open it and approve access.
2. **The callback URL.** After you approve, your browser lands on a `http://localhost:43335/oauth/callback?code=…` page. That page may not load, which is fine. Copy the URL from the address bar and paste it in. You don't need port forwarding.
3. **Your Inkbox agent API key.** If you don't have an agent yet, it links to the console's "create agent" dialog and the API keys page. Input is hidden, so the key stays out of screen recordings.

Then it does the rest:

- finds the agent and makes sure it has a tunnel
- generates a bridge key and writes `.env` (mode 600)
- starts the bridge in the background on the agent's tunnel
- adds the endpoint and key to the agent's hosted call MCP connections, then tests it and syncs the tool list
- serves Robinhood's icon at `/favicon.ico` so the Inkbox console shows it
- ends with a link to the agent in the console

![Completed setup](docs/setup-complete.png)

Running setup again is safe. It reuses the saved Robinhood sign-in and bridge key, and updates the existing connection rather than adding a second one.

| Flag | Effect |
|---|---|
| `--all-tools` | Allow trading tools. The default is read-only. |
| `--rotate-key` | Generate a new bridge key and update the connection with it. |
| `--fresh-login` | Forget the saved Robinhood sign-in and sign in again. |

## Running it

| Command | What it does |
|---|---|
| `./restart.sh` | (Re)start the bridge in the background. Logs go to `bridge.log`. |
| `./stop.sh` | Stop the bridge. |
| `uv run serve` | Run the bridge in the foreground. |
| `uv run call <tool> '<json>'` | Call one Robinhood tool directly. This skips the bridge's tool filter, so it's for operator use, such as placing a one-off order yourself. |

After a reboot, run `./restart.sh`. The Robinhood sign-in is saved in `.auth/` and refreshes itself, so you don't sign in again.

## How it works

- `src/robinhood_mcp/auth.py`: OAuth to Robinhood using the MCP Python SDK. The pasted callback URL is handed straight to the SDK, so nothing listens on `localhost`. Tokens are saved in `.auth/` (owner-only).
- `src/robinhood_mcp/server.py`: a stateless streamable-HTTP MCP server that forwards tools and resources to one long-lived Robinhood session. A bearer-key gateway sits in front, and the Inkbox tunnel drives the app in-process.
- `src/robinhood_mcp/wizard.py`: the setup wizard ([rich](https://github.com/Textualize/rich)).
- `template.json`: the service name, URLs, icon and colors. Copy this folder and edit it to build a template for another MCP server.

## Safety

- **Read-only by default.** Only tools Robinhood marks `readOnlyHint` are exposed, which is 57 of 87 today. Order, cancel, exercise and watchlist/alert writes are hidden and blocked.
- **Hosted call agents run MCP tools without asking first.** With `--all-tools`, anyone the agent's contact rules let through could have it place an order. Lock down contact rules before you enable trading, and consider Robinhood's own trade-approval setting.
- Robinhood only lets the agent trade in the one account it marks agent-enabled (`agentic_allowed`). Other accounts are read-only to it.
- `/mcp` requires `Authorization: Bearer <BRIDGE_API_KEY>`. Only `/healthz` and `/favicon.ico` are public. Tool arguments are never logged.
