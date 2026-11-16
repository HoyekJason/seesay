"""Shared-token access control.

When `API_TOKEN` is set (always set it before exposing the backend through a tunnel), every
HTTP request and every WebSocket handshake must carry the token, either as
`Authorization: Bearer <token>` (the phone app) or as the HttpOnly cookie set by
`POST /api/auth/login` (the dashboard — browsers cannot add headers to `<img>` or WebSocket
requests). The token never travels in a URL. When `API_TOKEN` is empty, nothing is checked.

Implemented as plain ASGI middleware so it covers WebSockets too.
"""

import hmac
from http.cookies import SimpleCookie

from starlette.types import ASGIApp, Receive, Scope, Send

COOKIE_NAME = "mmai_token"
# Reachable without a token: how a client finds out it needs one, and how it presents it.
OPEN_PATHS = frozenset({"/api/auth/check", "/api/auth/login"})


def token_matches(candidate: str | None, token: str) -> bool:
    return bool(candidate) and hmac.compare_digest(candidate.encode(), token.encode())


def presented_token(scope: Scope) -> str | None:
    """The token a request carries (Authorization header first, then the cookie)."""
    headers = {k.lower(): v for k, v in scope.get("headers", [])}
    authorization = headers.get(b"authorization", b"").decode("latin-1")
    if authorization[:7].lower() == "bearer ":
        return authorization[7:].strip()
    cookie = SimpleCookie()
    try:
        cookie.load(headers.get(b"cookie", b"").decode("latin-1"))
    except Exception:  # malformed cookie header = no cookie
        return None
    return cookie[COOKIE_NAME].value if COOKIE_NAME in cookie else None


class TokenAuthMiddleware:
    def __init__(self, app: ASGIApp, token: str) -> None:
        self._app = app
        self._token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            not self._token
            or scope["type"] not in ("http", "websocket")
            or scope["path"] in OPEN_PATHS
            or token_matches(presented_token(scope), self._token)
        ):
            await self._app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            # Refused before the handshake completes (the client sees HTTP 403).
            await send({"type": "websocket.close", "code": 4401, "reason": "token required"})
            return
        body = b'{"detail":"Access token required"}'
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"www-authenticate", b"Bearer"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
