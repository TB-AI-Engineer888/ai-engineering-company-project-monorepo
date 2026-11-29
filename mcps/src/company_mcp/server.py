"""Streamable HTTP MCP server guarded by MCP Auth.

FastMCP's built-in OAuth is not used. MCP Auth validates the issuer metadata
and verifies the bearer JWT. Protected-resource metadata stays outside the
bearer check so a client can discover the issuer.
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastmcp import FastMCP
from mcpauth import MCPAuth
from mcpauth.config import AuthServerConfig, AuthServerType, AuthorizationServerMetadata
from mcpauth.exceptions import (
    BearerAuthExceptionCode,
    MCPAuthBearerAuthException,
    MCPAuthTokenVerificationException,
)
from mcpauth.middleware.create_bearer_auth import get_bearer_token_from_headers
from mcpauth.utils import create_verify_jwt
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from company_mcp.issuer import Issuer
from company_mcp.tools import configure, register

METADATA_URL_PATH = "/.well-known/oauth-protected-resource/mcp"


def create_app(base_url: str) -> Starlette:
    _configure_logging()
    issuer = Issuer(base_url)
    metadata = AuthorizationServerMetadata(**_auth_metadata(issuer))
    mcp_auth = MCPAuth(server=AuthServerConfig(metadata=metadata, type=AuthServerType.OIDC))
    configure(mcp_auth)

    mcp = FastMCP("HealthCore company tools")
    register(mcp)
    mcp_app = mcp.http_app(
        path="/mcp",
        transport="streamable-http",
        stateless_http=True,
        json_response=True,
        host_origin_protection=False,
    )

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        async with mcp_app.router.lifespan_context(mcp_app):
            yield

    resource_metadata = f"{issuer.base_url}{METADATA_URL_PATH}"
    return Starlette(
        routes=[
            Route("/.well-known/openid-configuration", issuer.openid_configuration, methods=["GET"]),
            Route("/.well-known/oauth-authorization-server", issuer.openid_configuration, methods=["GET"]),
            Route("/.well-known/oauth-protected-resource", issuer.protected_resource_metadata, methods=["GET"]),
            Route(METADATA_URL_PATH, issuer.protected_resource_metadata, methods=["GET"]),
            Route("/jwks", issuer.jwks, methods=["GET"]),
            Route("/register", issuer.register, methods=["POST"]),
            Route("/authorize", issuer.authorize, methods=["GET", "POST"]),
            Route("/token", issuer.token, methods=["POST"]),
            Mount(
                "/",
                app=BearerGuard(mcp_app, mcp_auth, resource_metadata),
            ),
        ],
        lifespan=lifespan,
        middleware=[
            Middleware(
                CORSMiddleware,
                allow_origins=["*"],
                allow_methods=["*"],
                allow_headers=["*"],
                expose_headers=["*"],
            )
        ],
    )


class BearerGuard:
    """ASGI bearer check. MCP Auth's stock middleware buffers streaming bodies."""

    def __init__(self, app, mcp_auth: MCPAuth, resource_metadata: str) -> None:
        self.app = app
        self.mcp_auth = mcp_auth
        self.resource_metadata = resource_metadata
        self.verify = create_verify_jwt(mcp_auth.server.metadata.jwks_uri)
        self.issuer = mcp_auth.server.metadata.issuer
        self.audience = _resource_from_metadata(mcp_auth)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)
        try:
            token = get_bearer_token_from_headers(request.headers)
            auth_info = await asyncio.to_thread(self.verify, token)
            if auth_info.issuer != self.issuer:
                raise MCPAuthBearerAuthException(BearerAuthExceptionCode.INVALID_ISSUER)
            if not _audience_matches(auth_info.audience, self.audience):
                raise MCPAuthBearerAuthException(BearerAuthExceptionCode.INVALID_AUDIENCE)
        except Exception as error:
            status, body = _auth_error(error)
            response = JSONResponse(status_code=status, content=body)
            if status == 401:
                response.headers["WWW-Authenticate"] = f'Bearer resource_metadata="{self.resource_metadata}"'
            await response(scope, receive, send)
            return
        context = self.mcp_auth._context_var.set(auth_info)
        try:
            await self.app(scope, receive, send)
        finally:
            self.mcp_auth._context_var.reset(context)


def _resource_from_metadata(mcp_auth: MCPAuth) -> str:
    issuer = mcp_auth.server.metadata.issuer.rstrip("/")
    return f"{issuer}/mcp"


def _audience_matches(actual, expected: str) -> bool:
    if isinstance(actual, str):
        return actual == expected
    if isinstance(actual, list):
        return expected in actual
    return False


def _auth_error(error: Exception) -> tuple[int, dict]:
    if isinstance(error, MCPAuthTokenVerificationException):
        return 401, error.to_json()
    if isinstance(error, MCPAuthBearerAuthException):
        status = 403 if error.code == BearerAuthExceptionCode.MISSING_REQUIRED_SCOPES else 401
        return status, error.to_json()
    return 401, {"error": "invalid_token", "error_description": "The access token is invalid."}


def _auth_metadata(issuer: Issuer) -> dict:
    document = issuer.metadata()
    document.pop("subject_types_supported", None)
    document.pop("id_token_signing_alg_values_supported", None)
    document.pop("scopes_supported", None)
    return document


def _configure_logging() -> None:
    logger = logging.getLogger("mcps.company_tools")
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return
    logger.addHandler(logging.StreamHandler())
    path = os.environ.get("MCP_LOG_FILE", "").strip()
    if path:
        logger.addHandler(logging.FileHandler(path))
