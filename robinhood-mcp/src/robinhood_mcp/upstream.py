"""One long-lived MCP client session to the upstream server, reconnected when it drops."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

import anyio
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.shared.exceptions import MCPError
from mcp.types import Tool

from .auth import make_provider
from .config import UPSTREAM_URL

log = logging.getLogger("bridge.upstream")


@asynccontextmanager
async def open_client(provider=None) -> AsyncIterator[Client]:
    """Open an authenticated MCP client to the upstream server.

    Args:
        provider: OAuth provider to use; defaults to the saved, non-interactive session.

    Yields:
        A connected client.
    """
    http_client = create_mcp_http_client(auth=provider or make_provider())
    async with http_client, Client(streamable_http_client(UPSTREAM_URL, http_client=http_client)) as client:
        yield client


async def list_all_tools(client: Client) -> list[Tool]:
    """List every upstream tool across pages."""
    tools: list[Tool] = []
    cursor = None
    while True:
        page = await client.list_tools(cursor=cursor)
        tools.extend(page.tools)
        cursor = page.next_cursor
        if not cursor:
            return tools


class Upstream:
    """Owns the upstream client in its own task so request handlers can share it."""

    def __init__(self) -> None:
        self.state = "idle"  # idle | connecting | up
        self._client: Client | None = None
        self._ready = anyio.Event()
        self._broken = anyio.Event()

    async def run(self) -> None:
        """Keep a session open forever, reconnecting with backoff."""
        delay = 1.0
        while True:
            self.state = "connecting"
            try:
                async with open_client() as client:
                    self._client, self.state, delay = client, "up", 1.0
                    log.info("upstream connected: %s", UPSTREAM_URL)
                    self._ready.set()
                    await self._broken.wait()
                    log.warning("upstream session marked broken; reconnecting")
            except Exception as exc:  # noqa: BLE001 - any failure means reconnect
                log.error("upstream connection failed: %s", exc)
            self._client, self.state = None, "idle"
            self._ready, self._broken = anyio.Event(), anyio.Event()
            await anyio.sleep(delay)
            delay = min(delay * 2, 30.0)

    async def call(self, fn):
        """Run fn(client) on the live session, reconnecting once on transport failure.

        Args:
            fn: Async callable taking the connected client.

        Returns:
            Whatever fn returns.
        """
        for attempt in (1, 2):
            with anyio.fail_after(60):
                await self._ready.wait()
            try:
                return await fn(self._client)
            except MCPError:
                raise  # a protocol-level answer from the server, not a dead connection
            except Exception:
                self._broken.set()
                if attempt == 2:
                    raise
