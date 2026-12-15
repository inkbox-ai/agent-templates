"""Day-to-day commands: reinstall, connection prompt, token, phone logs."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

from . import build
from .config import PROMPT_PATH, public_url, read_env

NEEDED = ("INKBOX_API_KEY", "AGENT_HANDLE", "CONTROL_TOKEN", "VIEW_TOKEN", "IPH_UDID", "IPH_TEAM_ID", "IPH_BUNDLE_ID")


def _env() -> dict[str, str]:
    env = read_env()
    missing = [k for k in NEEDED if not env.get(k)]
    if missing:
        sys.exit("Not set up yet. Run `uv run setup` first.")
    return env


def install() -> None:
    """Rebuild and reinstall both apps with the saved settings.

    Use it every 7 days on a free Apple account (the signature expires), after
    changing code, playbooks or the skill, and after installing new apps on the
    phone (refreshes the app list).
    """
    env = _env()
    try:
        opened = build.build_and_install(env, on_line=lambda s: print(f"== {s}", flush=True))
    except build.BuildError as exc:
        sys.exit(str(exc))
    if os.environ.get("IPH_SKIP_INSTALL") == "1":
        print("Built and signed, not installed (IPH_SKIP_INSTALL=1).")
        return
    if not opened:
        print("Installed. Trust the developer so the apps can open (once per Apple account):")
        for i, line in enumerate(build.TRUST_STEPS, 1):
            print(f"  {i}. {line}")
        print("Then open Inkbox Remote on the phone; AI control starts OFF.")
        return
    print("Installed. Inkbox Remote is open on the phone; AI control starts OFF.")


def prompt() -> None:
    """Print the prompt to paste into Grok Bot, with your tunnel address filled in (no secrets in it)."""
    env = _env()
    print(PROMPT_PATH.read_text().replace("{{MCP_URL}}", f"{public_url(env['AGENT_HANDLE'])}/mcp"))
    print("\n---\nCopy the control token to your clipboard with:  uv run token", file=sys.stderr)


def token() -> None:
    """Copy the control token to the clipboard without printing it."""
    env = _env()
    subprocess.run(["pbcopy"], input=env["CONTROL_TOKEN"], text=True, check=True)
    print("Control token copied to the clipboard. Paste it into your agent's secret prompt, then copy something else.")


def logs() -> None:
    """Show what the phone app has been doing: each tool call, how long it took, approvals."""
    env = _env()
    url = f"{public_url(env['AGENT_HANDLE'])}/debug/log?k={env['CONTROL_TOKEN']}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url), timeout=20) as r:
            text = r.read().decode(errors="replace")
    except (urllib.error.URLError, TimeoutError) as exc:
        sys.exit(f"Couldn't reach the phone ({exc}). Is Inkbox Remote running on it?")
    for line in text.splitlines():
        m = re.match(r"\[(\d+)\] (.*)", line)
        print(f"{time.strftime('%H:%M:%S', time.localtime(int(m.group(1))))}  {m.group(2)}" if m else line)
