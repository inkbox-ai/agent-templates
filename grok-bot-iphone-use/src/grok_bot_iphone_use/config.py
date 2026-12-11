"""Paths and the local .env file (secrets and device settings, git-ignored, mode 600)."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT / ".env"
BUILD_DIR = ROOT / ".build"  # phonebridge.json, WebDriverAgent checkout, Xcode output
IOS_DIR = ROOT / "ios"
PLAYBOOKS_DIR = ROOT / "playbooks"
SKILL_PATH = ROOT / "skill" / "inkbox-iphone" / "SKILL.md"
PROMPT_PATH = ROOT / "prompt" / "grok-prompt.md"

WDA_REPO = "https://github.com/appium/WebDriverAgent"
WDA_TAG = "v11.4.1"
WDA_DIR = BUILD_DIR / "WebDriverAgent"

CONSOLE_URL = os.environ.get("INKBOX_CONSOLE_URL", "https://console.inkbox.ai").rstrip("/")
TUNNEL_ZONE = "inkboxwire.com"
PHONE_PORT = 8788  # the MCP server's port on the phone (localhost only)


def read_env() -> dict[str, str]:
    """Read KEY=VALUE lines from .env.

    Returns:
        The parsed settings, or an empty dict when there is no .env yet.
    """
    if not ENV_PATH.exists():
        return {}
    pairs = (line.split("=", 1) for line in ENV_PATH.read_text().splitlines() if "=" in line and not line.startswith("#"))
    return {k.strip(): v.strip() for k, v in pairs}


def write_env(values: dict[str, str]) -> None:
    """Write .env with owner-only permissions.

    Args:
        values: Settings to write, replacing the whole file.
    """
    ENV_PATH.touch(mode=0o600, exist_ok=True)
    ENV_PATH.chmod(0o600)
    ENV_PATH.write_text("".join(f"{k}={v}\n" for k, v in values.items()))


def write_private(path: Path, text: str) -> None:
    """Write a file only the owner can read.

    Args:
        path: Destination; parent folders are created.
        text: File contents.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    path.chmod(0o600)


def public_url(handle: str) -> str:
    """The agent tunnel's public base URL."""
    return f"https://{handle}.{TUNNEL_ZONE}"
