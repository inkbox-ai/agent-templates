"""Call one upstream tool directly with the saved sign-in, bypassing the bridge's tool filter.

For operator use only, such as placing a one-off order yourself.
Usage: uv run call <tool> '<json args>'
"""

from __future__ import annotations

import argparse
import json

import anyio
from rich.console import Console
from rich.json import JSON

from .upstream import open_client


async def _call(tool: str, args: dict) -> None:
    async with open_client() as client:
        result = await client.call_tool(tool, args, read_timeout_seconds=60)
    payload = result.structured_content or [c.model_dump(mode="json", exclude_none=True) for c in result.content]
    Console().print(JSON.from_data(payload))
    if result.is_error:
        raise SystemExit(1)


def main() -> None:
    """Entry point for `uv run call`."""
    parser = argparse.ArgumentParser(prog="uv run call", description="Call one upstream tool directly.")
    parser.add_argument("tool")
    parser.add_argument("arguments", nargs="?", default="{}", help="JSON object of tool arguments")
    args = parser.parse_args()
    anyio.run(_call, args.tool, json.loads(args.arguments))


if __name__ == "__main__":
    main()
