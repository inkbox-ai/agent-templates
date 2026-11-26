"""Setup wizard: sign in to the upstream service, connect an Inkbox agent, start the bridge on
the agent's tunnel, and register it as the agent's hosted call MCP connection.

Usage: uv run setup [--all-tools] [--rotate-key] [--fresh-login]
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import secrets
import select
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import anyio
from inkbox import Inkbox
from rich.console import Console, Group
from rich.padding import Padding
from rich.panel import Panel
from rich.prompt import IntPrompt, Prompt
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

from .auth import FileTokenStorage, make_provider, parse_callback
from .config import CALLBACK_URL, CONSOLE_URL, FAVICON_PATH, LOG_PATH, ROOT, SERVICE, TEMPLATE, TUNNEL_ZONE, read_env, write_env
from .upstream import list_all_tools, open_client

ACCENT = TEMPLATE.get("accentColor", "#00C805")
STEPS = 4
console = Console(
    record=True,
    highlight=False,
    theme=Theme({"accent": f"bold {ACCENT}", "ok": f"bold {ACCENT}", "muted": "grey58", "key": "grey70", "err": "bold red"}),
)


class _Quiet:
    """Stand-in for a spinner while recording a screenshot (live frames would be recorded)."""

    def __init__(self, *_: object, **__: object) -> None: ...
    def __enter__(self):
        return self

    def __exit__(self, *_: object) -> None: ...
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def update(self, *_: object, **__: object) -> None: ...


RECORDING = False


def spinner(message: str):
    """A dots spinner, or a silent stand-in while recording."""
    return _Quiet() if RECORDING else console.status(message, spinner="dots")


class SetupError(Exception):
    """A failure the user can act on; shown without a traceback."""


def _find(exc: BaseException, kinds: tuple[type[BaseException], ...]) -> BaseException | None:
    """Find the first exception of the given kinds inside groups and cause/context chains."""
    seen: set[int] = set()
    stack = [exc]
    while stack:
        cur = stack.pop()
        if id(cur) in seen:
            continue
        seen.add(id(cur))
        if isinstance(cur, kinds):
            return cur
        stack.extend(getattr(cur, "exceptions", ()))
        stack.extend(e for e in (cur.__cause__, cur.__context__) if e is not None)
    return None


# ---------- presentation ----------------------------------------------------------------


def banner() -> None:
    title = Text.assemble((SERVICE, "accent"), ("  ×  ", "muted"), ("Inkbox", "bold"))
    subtitle = Text(f"Give your call agent {SERVICE} tools", style="muted")
    console.print()
    console.print(Panel(Group(title, subtitle), border_style=ACCENT, padding=(1, 3), expand=False))


def step(n: int, title: str) -> None:
    console.print()
    console.rule(Text.assemble((f" {n}/{STEPS} ", f"bold black on {ACCENT}"), "  ", (title, "bold")), align="left", style="grey30")
    console.print()


def ok(message: str, detail: str | None = None) -> None:
    line = Text.assemble(("  ✓ ", "ok"), message)
    if detail:
        line.append(f"  {detail}", style="muted")
    console.print(line)


def note(message: str) -> None:
    console.print(Text(f"  {message}", style="muted"))


def link(url: str, label: str | None = None) -> Text:
    return Text(label or url, style=f"underline {ACCENT} link {url}", overflow="fold")


def copy_to_clipboard(text: str) -> bool:
    """Copy text to the clipboard: a local clipboard tool, else the terminal's OSC 52 (works over SSH).

    Args:
        text: What to copy.

    Returns:
        True if it was copied locally or the OSC 52 sequence was sent.
    """
    if RECORDING or not console.is_terminal:
        return False
    if not os.environ.get("SSH_CONNECTION"):
        for cmd in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"], ["clip.exe"]):
            try:
                subprocess.run(cmd, input=text.encode(), check=True, capture_output=True, timeout=5)
                return True
            except (OSError, subprocess.SubprocessError):
                continue
    # OSC 52: iTerm2, kitty, WezTerm, Windows Terminal, VS Code and tmux (with set-clipboard on) copy this locally.
    payload = base64.b64encode(text.encode()).decode()
    sequence = f"\033]52;c;{payload}\a"
    if os.environ.get("TMUX"):
        sequence = f"\033Ptmux;\033{sequence}\033\\"
    sys.stdout.write(sequence)
    sys.stdout.flush()
    return True


_APPROVED_PAGE = f"""<!doctype html><meta charset="utf-8"><title>{SERVICE} connected</title>
<body style="font-family:system-ui;background:#0b0b0b;color:#eee;display:grid;place-items:center;height:100vh;margin:0">
<div style="text-align:center"><div style="font-size:56px;color:{ACCENT}">✓</div>
<h2>{SERVICE} approved</h2><p style="color:#999">You can close this tab and go back to your terminal.</p></div>""".encode()


class CallbackCatcher:
    """Listens on the OAuth callback address so a browser on this machine hands the code over directly.

    Pasting the URL still works when the browser runs elsewhere (for example, over SSH).
    """

    def __init__(self, port: int | None) -> None:
        self.url: str | None = None
        self.event = threading.Event()
        self.server: ThreadingHTTPServer | None = None
        catcher = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - http.server API
                query = parse_qs(urlsplit(self.path).query)
                if "code" in query or "error" in query:
                    catcher.url = f"http://localhost:{port}{self.path}"
                    catcher.event.set()
                    body, status = _APPROVED_PAGE, 200
                else:
                    body, status = b"Waiting for the sign-in redirect.", 200
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_: object) -> None: ...

        if port and not RECORDING:
            try:
                self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
                threading.Thread(target=self.server.serve_forever, daemon=True).start()
            except OSError:
                self.server = None  # port taken (for example, by an SSH forward); pasting still works

    @property
    def listening(self) -> bool:
        return self.server is not None

    def reset(self) -> None:
        self.url = None
        self.event.clear()

    def close(self) -> None:
        if self.server:
            self.server.shutdown()
            self.server.server_close()


def read_line_or_browser(prompt: Text, catcher: CallbackCatcher) -> tuple[str, str]:
    """Prompt for a pasted URL, returning early if the browser delivers the callback first.

    Returns:
        ("paste", text) or ("browser", url).
    """
    if not catcher.listening or os.name == "nt" or not sys.stdin.isatty():
        return "paste", console.input(prompt)
    console.print(prompt, end="")
    while True:
        if catcher.event.is_set() and catcher.url:
            return "browser", catcher.url
        ready, _, _ = select.select([sys.stdin], [], [], 0.2)
        if ready:
            line = sys.stdin.readline()
            if not line:
                raise EOFError
            return "paste", line.strip()


def open_in_browser(url: str) -> bool:
    """Open the URL in a browser when running on a desktop (not over SSH)."""
    if RECORDING or os.environ.get("SSH_CONNECTION") or not console.is_terminal:
        return False
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        return webbrowser.open(url)
    except webbrowser.Error:
        return False


# ---------- step 1: sign in -------------------------------------------------------------


async def sign_in(fresh: bool) -> tuple[int, int]:
    """Sign in to the upstream service (or reuse the saved session) and count its tools.

    Args:
        fresh: Forget any saved session first.

    Returns:
        (total tools, read-only tools).
    """
    storage = FileTokenStorage()
    if fresh:
        storage.clear()
    expected_state: dict[str, str | None] = {}
    status = spinner(f"Connecting to {SERVICE}…")

    async def show_link(url: str) -> None:
        status.stop()
        expected_state["state"] = parse_qs(urlsplit(url).query).get("state", [None])[0]
        copied = copy_to_clipboard(url)
        opened = open_in_browser(url)
        body = [Text("Open this link and approve access:\n", style="bold"), link(url, f"→ Open {SERVICE} sign-in  ↗")]
        if opened:
            body.append(Text("\nOpened it in your browser.", style="muted"))
        if copied:
            body.append(Text("\n✓ Copied to your clipboard.", style="ok"))
        console.print(
            Padding(
                Panel(Group(*body), title=f"[accent]{SERVICE} sign-in[/]", title_align="left", border_style=ACCENT, padding=(1, 2)),
                (0, 2),
            )
        )
        # The full URL on its own, with no borders or hard line breaks, so a triple-click or drag copies it cleanly.
        note("Or copy it from here:")
        console.print()
        console.print(url, soft_wrap=True, highlight=False, markup=False)
        console.print()
        if catcher.listening:
            note(f"Listening on {CALLBACK_URL}: on this machine, approving finishes this step by itself.")
        note(f"Otherwise your browser lands on {CALLBACK_URL}?code=…")
        note("If that page doesn't load, copy the address from the address bar and paste it here.")
        console.print()

    async def read_callback():
        while True:
            source, pasted = await anyio.to_thread.run_sync(
                lambda: read_line_or_browser(Text.assemble(("  › ", "accent"), ("Paste the callback URL: ", "bold")), catcher)
            )
            if source == "browser":
                console.print()
                ok("Received the approval from your browser")
                catcher.reset()
            try:
                result = parse_callback(pasted)
            except PermissionError as exc:
                raise SetupError(f"{SERVICE} sign-in was declined: {exc}") from exc
            except ValueError as exc:
                console.print(Text(f"    {exc}", style="err"))
                continue
            if expected_state.get("state") and result.state != expected_state["state"]:
                console.print(Text("    That URL is from a different sign-in attempt. Use the link above.", style="err"))
                continue
            status.update("Finishing sign-in…")
            status.start()
            return result

    catcher = CallbackCatcher(urlsplit(CALLBACK_URL).port)
    status.start()
    try:
        async with open_client(make_provider(show_link, read_callback)) as client:
            status.update(f"Loading {SERVICE} tools…")
            tools = await list_all_tools(client)
    finally:
        status.stop()
        catcher.close()
    if expected_state:
        ok(f"Signed in to {SERVICE}")
    else:
        ok(f"Already signed in to {SERVICE}", "saved session in .auth/")
    read_only = sum(1 for t in tools if t.annotations and t.annotations.read_only_hint)
    ok(f"{len(tools)} tools available", f"{read_only} read-only")
    return len(tools), read_only


# ---------- step 2: Inkbox agent --------------------------------------------------------


def connect_agent() -> tuple[Inkbox, str, str, str]:
    """Ask for an agent API key and resolve the agent it belongs to.

    Returns:
        (Inkbox client, API key, agent handle, agent identity id).
    """
    env_key = os.environ.get("INKBOX_API_KEY")
    if not env_key:
        grid = Table.grid(padding=(0, 2))
        grid.add_column(style="muted")
        grid.add_column()
        grid.add_row("No agent yet?", link(f"{CONSOLE_URL}/manage-agents?create=true"))
        grid.add_row("", Text("Create one, then copy its API key from the setup screen.", style="muted"))
        grid.add_row("Have an agent?", link(f"{CONSOLE_URL}/api-keys"))
        grid.add_row("", Text("Create a key scoped to it.", style="muted"))
        console.print(
            Padding(Panel(grid, title="[bold]Inkbox console[/]", title_align="left", border_style="grey37", padding=(1, 2)), (0, 2))
        )
        console.print()

    while True:
        api_key = (
            env_key
            or Prompt.ask(
                Text.assemble(("  › ", "accent"), ("Inkbox agent API key", "bold"), (" (hidden)", "muted")), password=True, console=console
            ).strip()
        )
        env_key = None
        if RECORDING:
            console.line()  # the Enter after hidden input reaches the terminal but not the recording
        try:
            with spinner("Checking key…"):
                inkbox = Inkbox(
                    api_key=api_key, **({"base_url": os.environ["INKBOX_BASE_URL"]} if os.environ.get("INKBOX_BASE_URL") else {})
                )
                inkbox.whoami()
                identities = inkbox.identities.list()
            if not identities:
                raise SetupError("This key can't see any agents. Create one in the console first.")
            break
        except SetupError:
            raise
        except Exception as exc:  # noqa: BLE001 - any SDK failure means a bad key or network
            console.print(Text(f"    That key didn't work ({exc}). Try again.", style="err"))

    if len(identities) == 1:
        chosen = identities[0]
    else:
        table = Table(box=None, padding=(0, 2), show_header=False)
        for i, ident in enumerate(identities, 1):
            table.add_row(Text(str(i), style="accent"), f"@{ident.agent_handle}")
        console.print(Padding(table, (0, 4)))
        n = IntPrompt.ask(
            Text.assemble(("  › ", "accent"), ("Which agent?", "bold")),
            choices=[str(i) for i in range(1, len(identities) + 1)],
            console=console,
        )
        chosen = identities[n - 1]
    handle = chosen.agent_handle
    ok("Agent", f"@{handle}")

    with spinner("Checking the agent's tunnel…"):
        if not any(t.tunnel_name == handle for t in inkbox.tunnels.list()):
            inkbox.identities.create_tunnel(handle)
            created = True
        else:
            created = False
    ok("Tunnel" + (" created" if created else ""), f"https://{handle}.{TUNNEL_ZONE}")
    return inkbox, api_key, handle, str(chosen.id)


# ---------- step 3: bridge --------------------------------------------------------------


def start_bridge(api_key: str, handle: str, rotate_key: bool, all_tools: bool) -> tuple[str, str]:
    """Write .env, fetch the service icon, start the bridge and wait for it to come online.

    Returns:
        (bridge key, tool mode).
    """
    previous = read_env()
    bridge_key = previous.get("BRIDGE_API_KEY", "")
    if rotate_key or len(bridge_key) < 32:
        bridge_key = secrets.token_hex(32)
    mode = "all" if all_tools else previous.get("TOOL_MODE", "read-only")
    write_env({**previous, "INKBOX_API_KEY": api_key, "AGENT_HANDLE": handle, "BRIDGE_API_KEY": bridge_key, "TOOL_MODE": mode})
    ok("Settings saved", ".env, owner-only")

    try:
        req = urllib.request.Request(TEMPLATE["faviconUrl"], headers={"User-Agent": "Mozilla/5.0"})
        FAVICON_PATH.write_bytes(urllib.request.urlopen(req, timeout=10).read())
        ok(f"{SERVICE} icon saved", "shown next to the connection in the console")
    except OSError:
        note(f"(couldn't download the {SERVICE} icon; the console will show a generic one)")

    public = f"https://{handle}.{TUNNEL_ZONE}"
    with spinner("Starting the bridge…") as status:
        subprocess.run([str(ROOT / "restart.sh")], check=True, capture_output=True)
        status.update(f"Waiting for {public} to come online…")
        for _ in range(60):
            time.sleep(2)
            try:
                with urllib.request.urlopen(f"{public}/healthz", timeout=10) as resp:
                    if json.load(resp).get("upstream") == "up":
                        break
            except OSError:
                pass
        else:
            raise SetupError(f"The bridge didn't come online. Check {LOG_PATH}")
    ok("Bridge live", f"{public}/mcp")
    return bridge_key, mode


# ---------- step 4: hosted call MCP connection ------------------------------------------


def register_connection(inkbox: Inkbox, agent_id: str, handle: str, bridge_key: str) -> tuple[str, int]:
    """Create or update the agent's hosted call MCP connection and sync its tools.

    Returns:
        (connection id, tools Inkbox loaded).
    """
    url = f"https://{handle}.{TUNNEL_ZONE}/mcp"
    auth = {"type": "bearer", "token": bridge_key}
    with spinner("Saving the connection…") as status:
        existing = next((c for c in inkbox.hosted_agent.list_mcp_servers(agent_identity_id=agent_id) if c.url == url), None)
        if existing:
            conn = inkbox.hosted_agent.update_mcp_server(
                existing.id, {"expected_version": existing.config_version, "auth": auth, "enabled": True}
            )
        else:
            conn = inkbox.hosted_agent.create_mcp_server(
                {
                    "label": TEMPLATE["connectionLabel"],
                    "url": url,
                    "transport": "streamable_http",
                    "auth": auth,
                    "enabled": True,
                    "agent_identity_id": agent_id,
                },
                idempotency_key=str(uuid.uuid4()),
            )
        ok(f'Connection "{conn.label}" {"updated" if existing else "added"}', "to the agent's call tools")

        status.update("Testing the connection from Inkbox…")
        test = inkbox.hosted_agent.test_mcp_server(conn.id)
        if not test["success"]:
            raise SetupError(f"Inkbox couldn't reach the bridge ({test['code']}). Check {LOG_PATH}")
        ok("Inkbox connection test passed")

        status.update("Syncing tools…")
        inkbox.hosted_agent.refresh_mcp_server(conn.id, idempotency_key=str(uuid.uuid4()))
        count = 0
        for _ in range(24):
            time.sleep(5)
            count, cursor = 0, None
            while True:
                page = inkbox.hosted_agent.get_mcp_catalog(conn.id, cursor=cursor)
                count += len(page["tools"])
                cursor = page.get("next_cursor")
                if not cursor:
                    break
            if count:
                break
    ok(f"{count} tools ready for calls" if count else "Tools still syncing; they'll appear in the console shortly")
    return str(conn.id), count


def summary(handle: str, mode: str, tool_count: int) -> None:
    grid = Table.grid(padding=(0, 3))
    grid.add_column(style="key", justify="right")
    grid.add_column()
    grid.add_row("Agent", Text(f"@{handle}", style="bold"))
    grid.add_row("MCP endpoint", f"https://{handle}.{TUNNEL_ZONE}/mcp")
    grid.add_row("Tools", f"{tool_count} for calls · " + ("trading ON" if mode == "all" else "read-only, trading off"))
    grid.add_row("Console", link(f"{CONSOLE_URL}/identities/agent?identity={handle}", "Open the agent in the Inkbox console"))
    grid.add_row("Logs", os.path.relpath(LOG_PATH) if len(os.path.relpath(LOG_PATH)) < len(str(LOG_PATH)) else str(LOG_PATH))
    body = Group(grid, Text(), Text.assemble(("Call your agent and ask: ", "muted"), (f"“What's my {SERVICE} balance?”", "bold")))
    console.print()
    console.print(Padding(Panel(body, title="[ok]✓ Ready[/]", title_align="left", border_style=ACCENT, padding=(1, 3)), (0, 2)))
    if mode == "read-only":
        note("Re-run with --all-tools to let the agent place orders.")
    console.print()


# ---------- entry point -----------------------------------------------------------------


def main() -> None:
    """Entry point for `uv run setup`."""
    parser = argparse.ArgumentParser(prog="uv run setup", description=f"Connect {SERVICE} to an Inkbox call agent.")
    parser.add_argument("--all-tools", action="store_true", help="allow trading tools (default: read-only)")
    parser.add_argument("--rotate-key", action="store_true", help="generate a new bridge key")
    parser.add_argument("--fresh-login", action="store_true", help=f"forget the saved {SERVICE} sign-in")
    parser.add_argument("--screenshot", metavar="SVG", help=argparse.SUPPRESS)
    args = parser.parse_args()
    global RECORDING
    RECORDING = bool(args.screenshot)

    logging.getLogger("mcp").setLevel(logging.CRITICAL)  # failures are reported once, below
    code = 0
    try:
        banner()
        step(1, f"Sign in to {SERVICE}")
        anyio.run(sign_in, args.fresh_login)
        step(2, "Connect your Inkbox agent")
        inkbox, api_key, handle, agent_id = connect_agent()
        step(3, "Start the bridge")
        bridge_key, mode = start_bridge(api_key, handle, args.rotate_key, args.all_tools)
        step(4, "Add it to your agent's calls")
        _, count = register_connection(inkbox, agent_id, handle, bridge_key)
        summary(handle, mode, count)
    except BaseException as exc:  # noqa: BLE001 - every failure gets one readable line
        if isinstance(exc, SystemExit):
            raise
        if _find(exc, (KeyboardInterrupt, EOFError)):
            if not RECORDING:  # a screenshot run ends at a prompt on purpose
                console.print("\n  Cancelled.", style="muted")
            code = 130
        else:
            cause = _find(exc, (SetupError,)) or exc
            console.print(Text(f"\n  ✗ {cause}\n", style="err"))
            code = 1
    finally:
        if args.screenshot:
            console.save_svg(args.screenshot, title="uv run setup")
    sys.exit(code)


if __name__ == "__main__":
    main()
