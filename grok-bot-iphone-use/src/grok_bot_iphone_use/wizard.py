"""Setup wizard: connect an Inkbox agent, pick the iPhone, then build and install the two apps.

Usage: uv run setup [--rotate-tokens]
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys

from inkbox import Inkbox
from rich.console import Console
from rich.padding import Padding
from rich.panel import Panel
from rich.prompt import IntPrompt, Prompt
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

from . import build
from .config import BUILD_DIR, CONSOLE_URL, public_url, read_env, write_env

ACCENT = "#74629D"
STEPS = 4
console = Console(highlight=False, theme=Theme({"accent": f"bold {ACCENT}", "ok": "bold green", "muted": "grey58", "err": "bold red"}))


class SetupError(Exception):
    """A failure the user can act on; shown without a traceback."""


def step(n: int, title: str) -> None:
    console.print()
    console.rule(Text.assemble((f" {n}/{STEPS} ", f"bold white on {ACCENT}"), "  ", (title, "bold")), align="left", style="grey30")
    console.print()


def ok(message: str, detail: str | None = None) -> None:
    line = Text.assemble(("  ✓ ", "ok"), message)
    if detail:
        line.append(f"  {detail}", style="muted")
    console.print(line)


def ask(label: str, default: str | None = None, password: bool = False) -> str:
    return Prompt.ask(Text.assemble(("  › ", "accent"), (label, "bold")), default=default, password=password, console=console).strip()


def choose(label: str, rows: list[str]) -> int:
    """Show numbered rows and return the chosen index (auto-picks a single row)."""
    if len(rows) == 1:
        return 0
    table = Table(box=None, padding=(0, 2), show_header=False)
    for i, row in enumerate(rows, 1):
        table.add_row(Text(str(i), style="accent"), row)
    console.print(Padding(table, (0, 4)))
    n = IntPrompt.ask(Text.assemble(("  › ", "accent"), (label, "bold")), choices=[str(i) for i in range(1, len(rows) + 1)], console=console)
    return n - 1


# ---------- step 1: this Mac ------------------------------------------------------------


def check_mac() -> None:
    problems = build.check_tools()
    if problems:
        raise SetupError("\n".join(f"- {p}" for p in problems))
    ok("Xcode, Rust and git are installed")


# ---------- step 2: Inkbox agent --------------------------------------------------------


def connect_agent(env: dict[str, str]) -> tuple[str, str]:
    """Ask for an agent API key and make sure the agent has a tunnel.

    Returns:
        (API key, agent handle).
    """
    saved = os.environ.get("INKBOX_API_KEY") or env.get("INKBOX_API_KEY")
    if not saved:
        grid = Table.grid(padding=(0, 2))
        grid.add_column(style="muted")
        grid.add_column()
        grid.add_row("No agent yet?", f"{CONSOLE_URL}/manage-agents?create=true")
        grid.add_row("Have an agent?", f"{CONSOLE_URL}/api-keys  (create a key scoped to it)")
        console.print(Padding(Panel(grid, title="[bold]Inkbox console[/]", title_align="left", border_style="grey37", padding=(1, 2)), (0, 2)))
        console.print()
    while True:
        api_key = saved or ask("Inkbox agent API key (hidden)", password=True)
        saved = None
        try:
            with console.status("Checking key…", spinner="dots"):
                kw = {"base_url": os.environ["INKBOX_BASE_URL"]} if os.environ.get("INKBOX_BASE_URL") else {}
                inkbox = Inkbox(api_key=api_key, **kw)
                inkbox.whoami()
                identities = inkbox.identities.list()
            if not identities:
                raise SetupError("This key can't see any agents. Create one in the console first.")
            break
        except SetupError:
            raise
        except Exception as exc:  # noqa: BLE001 - any SDK failure means a bad key or network
            console.print(Text(f"    That key didn't work ({exc}). Try again.", style="err"))

    handles = [i.agent_handle for i in identities]
    if env.get("AGENT_HANDLE") in handles:
        handle = env["AGENT_HANDLE"]
    else:
        handle = handles[choose("Which agent?", [f"@{h}" for h in handles])]
    ok("Agent", f"@{handle}")
    with console.status("Checking the agent's tunnel…", spinner="dots"):
        created = not any(t.tunnel_name == handle for t in inkbox.tunnels.list())
        if created:
            inkbox.identities.create_tunnel(handle)
    ok("Tunnel" + (" created" if created else ""), public_url(handle))
    return api_key, handle


# ---------- step 3: iPhone + signing ----------------------------------------------------


def pick_phone(env: dict[str, str]) -> str:
    phones = build.list_iphones()
    if not phones:
        raise SetupError(
            "No iPhone found. Plug it in with a cable, unlock it, tap Trust, and turn on\n"
            "Settings > Privacy & Security > Developer Mode. Then run setup again."
        )
    saved = next((p for p in phones if p["udid"] == env.get("IPH_UDID")), None)
    phone = saved or phones[choose("Which iPhone?", [f"{p['name']}  ({p['model']})" for p in phones])]
    if not phone["paired"]:
        raise SetupError(f"{phone['name']} isn't paired with this Mac. Unlock it, tap Trust, then run setup again.")
    if not phone["developer_mode"]:
        raise SetupError(
            f"Developer Mode is off on {phone['name']}. Turn it on in Settings > Privacy & Security > Developer Mode\n"
            "(the phone restarts), then run setup again."
        )
    ok("iPhone", f"{phone['name']}  ({phone['model']})")
    return phone["udid"]


def pick_team(env: dict[str, str]) -> str:
    teams = build.signing_teams()
    if env.get("IPH_TEAM_ID") and (not teams or env["IPH_TEAM_ID"] in dict(teams)):
        team = env["IPH_TEAM_ID"]
    elif teams:
        team = teams[choose("Which signing team?", [f"{tid}  {name}" for tid, name in teams])][0]
    else:
        console.print(
            Padding(
                Text(
                    "No Apple Development certificate found. In Xcode: Settings > Accounts, add your Apple ID\n"
                    "(a free account works), select the team and click Manage Certificates > + > Apple Development.\n"
                    "The team id is the 10-character code shown at developer.apple.com/account (Membership details),\n"
                    "or in Keychain Access under the certificate's Organizational Unit.",
                    style="muted",
                ),
                (0, 4),
            )
        )
        team = ask("Apple team id (10 characters)")
    ok("Signing team", team)
    return team


# ---------- step 4: build ---------------------------------------------------------------


def build_apps(env: dict[str, str]) -> bool:
    """Build and install both apps.

    Returns:
        True once Inkbox Remote is open on the phone; False if the user still has to trust the developer.
    """
    with console.status("Starting…", spinner="dots") as status:
        status.update("Downloading WebDriverAgent and compiling (the first build takes several minutes)…")
        opened = build.build_and_install(env, on_line=lambda s: status.update(f"{s}…"))
    if opened:
        ok("Inkbox Remote and Inkbox Engine are installed", "Inkbox Remote is open on the phone")
        return True
    ok("Inkbox Remote and Inkbox Engine are installed")
    console.print()
    console.print(Padding(Text("Trust the developer so the apps can open (once per Apple account):", style="bold"), (0, 4)))
    for i, line in enumerate(build.TRUST_STEPS, 1):
        console.print(Padding(Text(f"{i}. {line}"), (0, 6)))
    console.print()
    # Each launch attempt makes iOS show its "Untrusted Developer" alert, which covers the
    # Settings screen the user needs, so try once per Enter instead of polling.
    try:
        while True:
            console.input(Text.assemble(("  › ", "accent"), ("Press Enter after you tap Trust", "bold"), ("  (Ctrl-C to skip)", "muted")))
            try:
                if build.launch_remote(env):
                    ok("Developer trusted", "Inkbox Remote is open on the phone")
                    return True
                problem = "iOS still doesn't trust the developer. Dismiss the alert on the phone, then try the steps again."
            except build.BuildError as exc:  # e.g. the phone is locked: the apps are installed, so let the user retry
                problem = str(exc)
            console.print(Padding(Text(problem, style="err"), (0, 4)))
    except (KeyboardInterrupt, EOFError):
        console.print()
    console.print(Padding(Text("Skipped. After you tap Trust, open Inkbox Remote on the phone.", style="muted"), (0, 4)))
    return False


def finish(handle: str, trusted: bool) -> None:
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="muted")
    grid.add_column()
    todo = [] if trusted else ["Trust the developer: Settings > General > VPN & Device Management, tap your Apple ID, then Trust."]
    todo += [
        "In Inkbox Remote, allow Notifications and Location (While Using). Location keeps it awake during calls.",
        "Settings > Developer > Enable UI Automation (needed by the engine).",
    ]
    for i, line in enumerate(todo, 1):
        grid.add_row("On the iPhone" if i == 1 else "", f"{i}. {line}")
    grid.add_row("MCP endpoint", f"{public_url(handle)}/mcp")
    grid.add_row("Connect Grok Bot", "uv run prompt   (prints what to paste)   ·   uv run token   (copies the token)")
    grid.add_row("Skill for the agent", "skill/inkbox-iphone/SKILL.md")
    console.print()
    console.print(Padding(Panel(grid, title="[bold]Next[/]", title_align="left", border_style=ACCENT, padding=(1, 2)), (0, 2)))
    console.print()


def main() -> None:
    ap = argparse.ArgumentParser(prog="setup", description=__doc__)
    ap.add_argument("--rotate-tokens", action="store_true", help="generate new control/view tokens (reconnect your agent afterwards)")
    args = ap.parse_args()
    env = read_env()
    console.print()
    console.print(Panel(Text.assemble(("Grok Bot", "accent"), ("  ×  ", "muted"), ("your iPhone", "bold"), ("  via Inkbox", "muted")), border_style=ACCENT, padding=(1, 3), expand=False))
    try:
        step(1, "This Mac")
        check_mac()
        step(2, "Inkbox agent")
        env["INKBOX_API_KEY"], env["AGENT_HANDLE"] = connect_agent(env)
        if args.rotate_tokens or not env.get("CONTROL_TOKEN"):
            env["CONTROL_TOKEN"] = "pbc_" + secrets.token_urlsafe(32)
            env["VIEW_TOKEN"] = "pbv_" + secrets.token_urlsafe(24)
        ok("Access tokens", "saved in .env (mode 600)")
        write_env(env)
        step(3, "iPhone")
        env["IPH_UDID"] = pick_phone(env)
        env["IPH_TEAM_ID"] = pick_team(env)
        env.setdefault("IPH_BUNDLE_ID", f"com.inkboxremote.x{secrets.token_hex(4)}")
        ok("Bundle id prefix", env["IPH_BUNDLE_ID"])
        write_env(env)
        step(4, "Build and install")
        trusted = build_apps(env)
        finish(env["AGENT_HANDLE"], trusted)
    except (SetupError, build.BuildError) as exc:
        console.print()
        console.print(Text(str(exc), style="err"))
        console.print(Text(f"\nSettings so far are saved; run `uv run setup` again after fixing this. Build logs: {BUILD_DIR}", style="muted"))
        sys.exit(1)
    except KeyboardInterrupt:
        console.print("\n  Stopped.", style="muted")
        sys.exit(130)
