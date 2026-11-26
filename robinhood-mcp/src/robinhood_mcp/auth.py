"""OAuth sign-in to the upstream MCP server, with tokens saved under .auth/."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

from .config import AUTH_DIR, CALLBACK_URL, SERVICE, TEMPLATE, UPSTREAM_URL


class FileTokenStorage:
    """Keeps OAuth tokens and the registered client in owner-only JSON files."""

    def __init__(self, directory: Path = AUTH_DIR) -> None:
        self.directory = directory

    def _read(self, name: str) -> dict | None:
        path = self.directory / name
        return json.loads(path.read_text()) if path.exists() else None

    def _write(self, name: str, data: dict) -> None:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.directory / name
        path.touch(mode=0o600, exist_ok=True)
        path.write_text(json.dumps(data, indent=2))

    async def get_tokens(self) -> OAuthToken | None:
        data = self._read("tokens.json")
        return OAuthToken.model_validate(data) if data else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self._write("tokens.json", tokens.model_dump(mode="json", exclude_none=True))

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        data = self._read("client.json")
        return OAuthClientInformationFull.model_validate(data) if data else None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self._write("client.json", client_info.model_dump(mode="json", exclude_none=True))

    def signed_in(self) -> bool:
        """Whether a refreshable session is saved."""
        return bool((self._read("tokens.json") or {}).get("refresh_token"))

    def clear(self) -> None:
        """Forget the saved session and client registration."""
        for name in ("tokens.json", "client.json"):
            (self.directory / name).unlink(missing_ok=True)


async def _not_signed_in(*_: object) -> AuthorizationCodeResult:
    raise RuntimeError(f"Not signed in to {SERVICE}. Run `uv run setup` to sign in.")


def make_provider(
    redirect_handler: Callable[[str], Awaitable[None]] | None = None,
    callback_handler: Callable[[], Awaitable[AuthorizationCodeResult]] | None = None,
) -> OAuthClientProvider:
    """Build the OAuth provider for the upstream server.

    Args:
        redirect_handler: Shows the sign-in link. Omit for non-interactive use.
        callback_handler: Returns the code from the pasted callback URL. Omit for non-interactive use.

    Returns:
        An httpx2 auth provider that signs in, refreshes and saves tokens.
    """
    metadata = OAuthClientMetadata(
        client_name=TEMPLATE.get("clientName", f"Inkbox agent ({SERVICE})"),
        redirect_uris=[CALLBACK_URL],
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method="none",
        scope=TEMPLATE.get("scope"),
    )
    return OAuthClientProvider(
        server_url=UPSTREAM_URL,
        client_metadata=metadata,
        storage=FileTokenStorage(),
        redirect_handler=redirect_handler or _not_signed_in,
        callback_handler=callback_handler or _not_signed_in,
    )


def parse_callback(url: str) -> AuthorizationCodeResult:
    """Turn a pasted callback URL into an authorization result.

    Args:
        url: The full address the browser landed on after approving access.

    Returns:
        The code, state and issuer from the URL.

    Raises:
        ValueError: The URL is not a callback, or the sign-in was declined.
    """
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("That isn't a URL. Copy the whole address bar.")
    query = {k: v[0] for k, v in parse_qs(parts.query).items()}
    if "error" in query:
        raise PermissionError(query.get("error_description") or query["error"])
    if "code" not in query:
        raise ValueError("No ?code= in that URL. Approve access first, then copy the localhost URL.")
    expected = urlsplit(CALLBACK_URL)
    if "state" not in query or (parts.netloc, parts.path) != (expected.netloc, expected.path):
        # Robinhood redirects to whatever redirect_uri reached it; a link broken at a line wrap loses the port,
        # path, state and PKCE challenge, so this code can never be exchanged.
        raise ValueError(
            f"The sign-in link got cut off when it was copied (this should start with {CALLBACK_URL}). "
            "Open the full link again (it's on your clipboard, or below the box) and paste the new URL."
        )
    return AuthorizationCodeResult(code=query["code"], state=query.get("state"), iss=query.get("iss"))
