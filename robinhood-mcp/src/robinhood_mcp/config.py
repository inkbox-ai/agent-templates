"""Template settings and the local .env file."""

from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE: dict = json.loads((ROOT / "template.json").read_text())
ENV_PATH = ROOT / ".env"
AUTH_DIR = Path(os.environ.get("MCP_AUTH_DIR", ROOT / ".auth"))
FAVICON_PATH = ROOT / "favicon.ico"
LOG_PATH = ROOT / "bridge.log"

SERVICE: str = TEMPLATE["service"]
UPSTREAM_URL: str = os.environ.get("UPSTREAM_URL", TEMPLATE["upstreamUrl"])
CALLBACK_URL = f"http://localhost:{TEMPLATE['callbackPort']}/oauth/callback"
CONSOLE_URL = os.environ.get("INKBOX_CONSOLE_URL", "https://console.inkbox.ai").rstrip("/")
TUNNEL_ZONE = "inkboxwire.com"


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


def load_env_into_process() -> None:
    """Apply .env to os.environ without overriding variables already set."""
    for key, value in read_env().items():
        os.environ.setdefault(key, value)
