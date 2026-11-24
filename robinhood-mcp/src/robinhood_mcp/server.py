"""MCP bridge: the upstream session -> streamable-HTTP MCP behind a bearer key,
served in-process on https://<AGENT_HANDLE>.inkboxwire.com/mcp through the agent's Inkbox tunnel."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import sys

import anyio
from inkbox import Inkbox
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings

from .config import FAVICON_PATH, SERVICE, TUNNEL_ZONE, UPSTREAM_URL, load_env_into_process
from .upstream import Upstream, list_all_tools

log = logging.getLogger("bridge")


def tool_filter(mode: str, allow: set[str] | None, deny: set[str] | None):
    """Build the predicate deciding which tools the bridge exposes.

    Args:
        mode: "read-only" exposes only tools the upstream marks readOnlyHint; "all" exposes every tool.
        allow: If set, only these tool names.
        deny: Tool names to hide regardless.

    Returns:
        A function (Tool) -> bool.
    """

    def allowed(tool: types.Tool) -> bool:
        if mode == "read-only" and not (tool.annotations and tool.annotations.read_only_hint):
            return False
        return (allow is None or tool.name in allow) and not (deny and tool.name in deny)

    return allowed


def build_server(upstream: Upstream, allowed, public_url: str | None) -> Server:
    """Create the MCP server that forwards every request to the upstream session."""
    known: dict[str, types.Tool] = {}

    async def refresh_known() -> None:
        known.update({t.name: t for t in await upstream.call(list_all_tools)})

    async def on_list_tools(ctx, params: types.PaginatedRequestParams | None) -> types.ListToolsResult:
        cursor = params.cursor if params else None
        page = await upstream.call(lambda c: c.list_tools(cursor=cursor))
        known.update({t.name: t for t in page.tools})
        return types.ListToolsResult(tools=[t for t in page.tools if allowed(t)], next_cursor=page.next_cursor)

    async def on_call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        if params.name not in known:
            await refresh_known()  # a call can arrive before any listing in this process
        tool = known.get(params.name)
        if tool is None or not allowed(tool):
            log.warning("blocked tool call: %s", params.name)
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=f'Tool "{params.name}" is not enabled on this bridge.')], is_error=True
            )
        log.info("tool call: %s", params.name)  # never log arguments; they can hold account or order details
        return await upstream.call(lambda c: c.call_tool(params.name, params.arguments or {}, read_timeout_seconds=60))

    async def on_list_resources(ctx, params: types.PaginatedRequestParams | None) -> types.ListResourcesResult:
        return await upstream.call(lambda c: c.list_resources(cursor=params.cursor if params else None))

    async def on_list_resource_templates(ctx, params: types.PaginatedRequestParams | None) -> types.ListResourceTemplatesResult:
        return await upstream.call(lambda c: c.list_resource_templates(cursor=params.cursor if params else None))

    async def on_read_resource(ctx, params: types.ReadResourceRequestParams) -> types.ReadResourceResult:
        return await upstream.call(lambda c: c.read_resource(str(params.uri)))

    icons = [types.Icon(src=f"{public_url}/favicon.ico", mime_type="image/x-icon")] if public_url and FAVICON_PATH.exists() else None
    return Server(
        f"{SERVICE.lower()}-mcp-bridge",
        version="0.2.0",
        title=SERVICE,
        icons=icons,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
        on_list_resources=on_list_resources,
        on_list_resource_templates=on_list_resource_templates,
        on_read_resource=on_read_resource,
    )


class Gateway:
    """ASGI front door: public /healthz and /favicon.ico, bearer-protected everything else."""

    def __init__(self, app, api_key: str, upstream: Upstream) -> None:
        self.app = app
        self.expected = hashlib.sha256(api_key.encode()).digest()
        self.upstream = upstream
        self.favicon = FAVICON_PATH.read_bytes() if FAVICON_PATH.exists() else None

    async def _send(self, send, status: int, body: bytes, content_type: str, extra: list | None = None) -> None:
        headers = [(b"content-type", content_type.encode()), (b"content-length", str(len(body)).encode()), *(extra or [])]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    def _authorized(self, scope) -> bool:
        header = dict(scope.get("headers") or []).get(b"authorization", b"").decode()
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return False
        return hmac.compare_digest(hashlib.sha256(token.strip().encode()).digest(), self.expected)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        if path == "/healthz":
            body = json.dumps({"ok": True, "upstream": self.upstream.state}).encode()
            return await self._send(send, 200, body, "application/json")
        if path == "/favicon.ico" and self.favicon:
            return await self._send(send, 200, self.favicon, "image/x-icon", [(b"cache-control", b"public, max-age=86400")])
        if path != "/mcp":
            return await self._send(send, 404, b'{"error":"not found"}', "application/json")
        if not self._authorized(scope):
            return await self._send(send, 401, b'{"error":"unauthorized"}', "application/json", [(b"www-authenticate", b"Bearer")])
        await self.app(scope, receive, send)


def _names(value: str | None) -> set[str] | None:
    return {n.strip() for n in value.split(",") if n.strip()} if value else None


def build_app(upstream: Upstream) -> tuple[Server, Gateway]:
    """Build the MCP server and its gated ASGI app from environment settings.

    Args:
        upstream: The shared upstream session.

    Returns:
        The MCP server (run its session_manager) and the ASGI app to serve.
    """
    api_key = os.environ.get("BRIDGE_API_KEY", "")
    if len(api_key) < 32:
        sys.exit("BRIDGE_API_KEY must be set (>= 32 chars). Run `uv run setup`.")
    mode = os.environ.get("TOOL_MODE", "read-only")
    if mode not in ("read-only", "all"):
        sys.exit(f'TOOL_MODE must be "read-only" or "all", got "{mode}"')
    handle = os.environ.get("AGENT_HANDLE")
    public_url = f"https://{handle}.{TUNNEL_ZONE}" if handle else None
    allowed = tool_filter(mode, _names(os.environ.get("ALLOW_TOOLS")), _names(os.environ.get("DENY_TOOLS")))
    server = build_server(upstream, allowed, public_url)
    mcp_app = server.streamable_http_app(
        json_response=True,
        stateless_http=True,
        # The bearer gateway is the access control; requests arrive with the public tunnel host.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    log.info("bridge for %s (tools: %s)", UPSTREAM_URL, mode)
    return server, Gateway(mcp_app, api_key, upstream)


async def serve() -> None:
    """Run the bridge until the tunnel stops."""
    handle = os.environ.get("AGENT_HANDLE")
    if not handle:
        sys.exit("AGENT_HANDLE is not set. Run `uv run setup`.")
    upstream = Upstream()
    server, app = build_app(upstream)
    public_url = f"https://{handle}.{TUNNEL_ZONE}"

    async with anyio.create_task_group() as tg, server.session_manager.run():
        tg.start_soon(upstream.run)
        inkbox = Inkbox(
            api_key=os.environ["INKBOX_API_KEY"],
            **({"base_url": os.environ["INKBOX_BASE_URL"]} if os.environ.get("INKBOX_BASE_URL") else {}),
        )
        listener = inkbox.tunnels.connect(name=handle, forward_to=app, on_status=lambda s: log.info("tunnel: %s", s))
        log.info("public MCP URL: %s/mcp", public_url)
        try:
            await listener.serve_forever()
        finally:
            log.info("tunnel stopped")
            tg.cancel_scope.cancel()


def main() -> None:
    """Entry point for `uv run serve`."""
    load_env_into_process()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        anyio.run(serve)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
