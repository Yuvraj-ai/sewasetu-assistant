# -*- coding: utf-8 -*-
"""
Citizen MCP Server on Port 8001.
Exposes FastMCP Server-Sent Events (/sse) and JSON-RPC message endpoints (/messages)
for citizen applicants, secured via OAuth 2.1 RS256 Bearer JWT authentication (scope: citizen).
"""

import time
import logging
from typing import Optional, Dict, Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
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
    from common.auth import verify_jwt_token, AuthError, TokenExpiredError, InsufficientScopeError
    from citizen.tools import (
        check_eligibility,
        validate_draft_application,
        upload_age_proof,
        submit_application,
        get_application_status,
        withdraw_application,
        set_citizen_context,
    )
except (ImportError, ModuleNotFoundError):
    from mcp.common.auth import verify_jwt_token, AuthError, TokenExpiredError, InsufficientScopeError
    from mcp.citizen.tools import (
        check_eligibility,
        validate_draft_application,
        upload_age_proof,
        submit_application,
        get_application_status,
        withdraw_application,
        set_citizen_context,
    )

logger = logging.getLogger("mcp.citizen.server")

# In-memory mapping of active SSE session_id -> verified JWT claims
_SSE_SESSIONS: Dict[str, Dict[str, Any]] = {}


def _get_sse_transport(app: Any) -> Optional[Any]:
    """Retrieve FastMCP SseServerTransport instance from Starlette routes."""
    for route in getattr(app, "routes", []):
        if getattr(route, "path", None) == "/messages":
            endpoint = getattr(route, "app", None)
            return getattr(endpoint, "__self__", None)
    return None


class CitizenAuthMiddleware(BaseHTTPMiddleware):
    """Starlette middleware to enforce RS256 JWT validation requiring `scope: citizen`

    and bind the authenticated citizen identity (`sub: citizen:<mobile>`) to the execution context.
    """

    PUBLIC_PATHS = {"/health", "/docs", "/openapi.json", "/eval-dashboard", "/mcp-guide", "/guide"}

    async def dispatch(self, request: Request, call_next):
        # Allow unrestricted access to health, schema, eval-dashboard, and mcp-guide routes
        if (
            request.url.path in self.PUBLIC_PATHS
            or request.url.path.startswith("/eval-dashboard")
            or request.url.path.startswith("/api/evals")
            or request.url.path.startswith("/mcp-guide")
            or request.url.path.startswith("/guide")
            or request.url.path.startswith("/officer")
        ):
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
                claims = verify_jwt_token(token, required_scope="citizen")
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
        mobile = claims.get("mobile") if claims else None
        set_citizen_context(mobile, claims)
        request.state.claims = claims
        request.state.mobile = mobile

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
    """Public health check endpoint."""
    return JSONResponse({
        "status": "ok",
        "service": "citizen-mcp",
        "port": 8001,
        "scope": "citizen",
    })


def create_citizen_app(include_dashboard: bool = True) -> Starlette:
    """Build and configure the Citizen MCP Starlette application with tools, security, and evaluation dashboard."""
    mcp_server = FastMCP(
        name="citizen-mcp",
        title="Sewa Setu Citizen MCP Server",
        description="Citizen-facing tools for eligibility checks, drafting, document uploads, and application submissions.",
    )

    # Register Citizen Tools
    mcp_server.add_tool(check_eligibility)
    mcp_server.add_tool(validate_draft_application)
    mcp_server.add_tool(upload_age_proof)
    mcp_server.add_tool(submit_application)
    mcp_server.add_tool(get_application_status)
    mcp_server.add_tool(withdraw_application)

    # Transport security: allow localhost and test origins while disabling DNS rebinding errors in dev/container
    sse_kwargs: Dict[str, Any] = {}
    if TransportSecuritySettings is not None:
        sse_kwargs["transport_security"] = TransportSecuritySettings(
            enable_dns_rebinding_protection=False
        )

    sse_app = mcp_server.sse_app(**sse_kwargs)

    # Add health route
    sse_app.add_route("/health", health_check, methods=["GET"])

    # Mount Block Officer MCP sub-application for single-domain cloud deployments (e.g. Render)
    try:
        from officer.server import app as officer_app
    except (ImportError, ModuleNotFoundError):
        from mcp.officer.server import app as officer_app
    sse_app.mount("/officer", officer_app)

    # Mount evaluation dashboard web interface and API
    if include_dashboard:
        try:
            from evals.dashboard_api import dashboard_app
        except (ImportError, ModuleNotFoundError):
            from mcp.evals.dashboard_api import dashboard_app
        sse_app.mount("/", dashboard_app)

    # Attach JWT authentication middleware
    sse_app.add_middleware(CitizenAuthMiddleware)

    return sse_app


# Default ASGI application instance
app = create_citizen_app()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)
