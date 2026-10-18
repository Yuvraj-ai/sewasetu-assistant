# -*- coding: utf-8 -*-
"""
Block Officer MCP Server on Port 8002.
Exposes FastMCP Server-Sent Events (/sse) and JSON-RPC message endpoints (/messages)
for block development officers, secured via OAuth 2.1 RS256 Bearer JWT authentication (scope: officer).
"""

import time
import logging
from typing import Optional, Dict, Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

try:
    from mcp.server.fastmcp import FastMCP
except (ImportError, ModuleNotFoundError):
    from mcp.server.mcpserver import MCPServer as FastMCP

try:
    from mcp.server.sse import TransportSecuritySettings
except (ImportError, ModuleNotFoundError):
    TransportSecuritySettings = None

try:
    from common.auth import (
        verify_jwt_token,
        AuthError,
        TokenExpiredError,
        InsufficientScopeError,
    )
    from officer.tools import (
        get_dashboard_summary,
        list_pending_applications,
        get_application_dossier,
        decide_application,
        search_applications,
        set_officer_context,
    )
except (ImportError, ModuleNotFoundError):
    from mcp.common.auth import (
        verify_jwt_token,
        AuthError,
        TokenExpiredError,
        InsufficientScopeError,
    )
    from mcp.officer.tools import (
        get_dashboard_summary,
        list_pending_applications,
        get_application_dossier,
        decide_application,
        search_applications,
        set_officer_context,
    )

logger = logging.getLogger("mcp.officer.server")

# In-memory mapping of active SSE session_id -> verified JWT claims
_SSE_SESSIONS: Dict[str, Dict[str, Any]] = {}


def _get_sse_transport(app: Any) -> Optional[Any]:
    """Retrieve FastMCP SseServerTransport instance from Starlette routes."""
    for route in getattr(app, "routes", []):
        if getattr(route, "path", None) == "/messages":
            endpoint = getattr(route, "app", None)
            return getattr(endpoint, "__self__", None)
    return None


class OfficerAuthMiddleware(BaseHTTPMiddleware):
    """Starlette middleware to enforce RS256 JWT validation requiring `scope: officer`
    and bind the authenticated officer identity (`sub: officer:<username>`) to the execution context.
    """

    PUBLIC_PATHS = {"/health", "/docs", "/openapi.json"}

    async def dispatch(self, request: Request, call_next):
        # Allow unrestricted access to health and documentation endpoints
        if request.url.path in self.PUBLIC_PATHS or request.url.path.endswith("/health"):
            return await call_next(request)

        # Extract token from Authorization header or URL query parameter
        auth_header = request.headers.get("Authorization", "")
        token: Optional[str] = None
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
        elif "token" in request.query_params:
            token = request.query_params["token"]
        elif "access_token" in request.query_params:
            token = request.query_params["access_token"]

        claims: Optional[Dict[str, Any]] = None
        if not token:
            # Fallback for headerless MCP SSE clients on /messages or /sse with existing session_id
            session_id = request.query_params.get("session_id")
            if session_id and session_id in _SSE_SESSIONS:
                cached_claims = _SSE_SESSIONS[session_id]
                exp = cached_claims.get("exp")
                if exp and time.time() > exp:
                    _SSE_SESSIONS.pop(session_id, None)
                    return JSONResponse(
                        {"error": "Unauthorized: Session token expired"},
                        status_code=401,
                    )
                claims = cached_claims
            else:
                return JSONResponse(
                    {"error": "Unauthorized: Missing Bearer token in Authorization header or query parameter"},
                    status_code=401,
                )

        if claims is None and token:
            try:
                claims = verify_jwt_token(token, required_scope="officer")
            except InsufficientScopeError as exc:
                return JSONResponse(
                    {"error": f"Forbidden: {exc}"},
                    status_code=403,
                )
            except TokenExpiredError as exc:
                return JSONResponse(
                    {"error": f"Unauthorized: Token expired - {exc}"},
                    status_code=401,
                )
            except AuthError as exc:
                return JSONResponse(
                    {"error": f"Unauthorized: {exc}"},
                    status_code=401,
                )
            except Exception as exc:
                logger.exception("Unexpected error verifying token: %s", exc)
                return JSONResponse(
                    {"error": f"Unauthorized: Invalid authentication credentials ({exc})"},
                    status_code=401,
                )

        # If query parameter has session_id, associate claims immediately
        if "session_id" in request.query_params and claims:
            _SSE_SESSIONS[request.query_params["session_id"]] = claims

        # Bind authenticated context for downstream tool execution
        username = claims.get("username") if claims else None
        set_officer_context(username, claims)
        request.state.claims = claims
        request.state.username = username

        # Track sessions before dispatch if connecting to /sse
        transport = _get_sse_transport(request.app)
        before_sessions = (
            set(k.hex if hasattr(k, "hex") else str(k) for k in transport._read_stream_writers.keys())
            if transport and hasattr(transport, "_read_stream_writers")
            else set()
        )

        response = await call_next(request)

        # When FastMCP assigns a session ID during /sse connection, register it
        if transport and hasattr(transport, "_read_stream_writers") and claims:
            for sid_obj in transport._read_stream_writers.keys():
                sid_hex = sid_obj.hex if hasattr(sid_obj, "hex") else str(sid_obj)
                if sid_hex not in before_sessions:
                    _SSE_SESSIONS[sid_hex] = claims
                    _SSE_SESSIONS[str(sid_obj)] = claims

        return response


async def health_check(request: Request) -> JSONResponse:
    """Public health check endpoint for port 8002."""
    return JSONResponse({
        "status": "ok",
        "service": "officer-mcp",
        "port": 8002,
        "scope": "officer",
    })


def create_officer_app() -> Starlette:
    """Build and configure the Block Officer MCP Starlette application with tools and security."""
    mcp_server = FastMCP(
        name="officer-mcp",
        title="Sewa Setu Block Officer MCP Server",
        description="Block Officer tools for dashboard summaries, pending queues, applicant dossiers, judicial decisions, and application search.",
    )

    # Register Officer Tools (Strictly zero citizen application submission tools loaded!)
    mcp_server.add_tool(get_dashboard_summary)
    mcp_server.add_tool(list_pending_applications)
    mcp_server.add_tool(get_application_dossier)
    mcp_server.add_tool(decide_application)
    mcp_server.add_tool(search_applications)

    # Transport security: allow localhost and test origins while disabling DNS rebinding errors in dev/container
    sse_kwargs: Dict[str, Any] = {}
    if TransportSecuritySettings is not None:
        sse_kwargs["transport_security"] = TransportSecuritySettings(
            enable_dns_rebinding_protection=False
        )

    sse_app = mcp_server.sse_app(**sse_kwargs)

    # Add health route
    sse_app.add_route("/health", health_check, methods=["GET"])

    # Attach JWT authentication middleware
    sse_app.add_middleware(OfficerAuthMiddleware)

    return sse_app


# Default ASGI application instance
app = create_officer_app()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8002)
