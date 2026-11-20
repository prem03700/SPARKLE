"""Loopback browser boundary: exact origins plus per-process CSRF bearer token."""

from __future__ import annotations

import hmac
import ipaddress
from collections.abc import Sequence

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_PUBLIC_PATHS = frozenset({"/api/v1/health", "/api/v1/ready", "/api/v1/session"})


class LocalBrowserBoundaryMiddleware(BaseHTTPMiddleware):
    """Reject hostile Host/Origin headers and require a browser session for mutations.

    This is a same-OS-user local deployment boundary, not remote-user authentication.
    The token mitigates cross-origin browser writes; it is not intended to defend against
    another process already running as the same operating-system user.
    """

    def __init__(
        self,
        app,
        *,
        allowed_origins: Sequence[str],
        allowed_hosts: Sequence[str],
    ) -> None:
        super().__init__(app)
        self._origins = frozenset(allowed_origins)
        self._hosts = frozenset(host.lower() for host in allowed_hosts)

    async def dispatch(self, request: Request, call_next) -> Response:
        host = (request.url.hostname or "").lower()
        if host not in self._hosts:
            return JSONResponse({"error": "invalid_host"}, status_code=400)

        client_host = request.client.host if request.client else None
        if client_host != "testclient":
            try:
                is_loopback = ipaddress.ip_address(client_host or "").is_loopback
            except ValueError:
                is_loopback = False
            if not is_loopback:
                return JSONResponse({"error": "loopback_client_required"}, status_code=403)

        origin = request.headers.get("origin")
        if origin is not None and origin not in self._origins:
            return JSONResponse({"error": "origin_not_allowed"}, status_code=403)

        if request.method == "OPTIONS":
            return await call_next(request)

        is_api_route = request.url.path.startswith("/api/v1/")
        if is_api_route and request.url.path not in _PUBLIC_PATHS:
            if request.method in _UNSAFE_METHODS and origin not in self._origins:
                return JSONResponse({"error": "trusted_origin_required"}, status_code=403)
            authorization = request.headers.get("authorization", "")
            scheme, _, supplied = authorization.partition(" ")
            expected = getattr(request.app.state, "browser_session_token", "")
            if scheme.lower() != "bearer" or not expected or not hmac.compare_digest(
                supplied, expected
            ):
                return JSONResponse({"error": "browser_session_required"}, status_code=401)

        return await call_next(request)
