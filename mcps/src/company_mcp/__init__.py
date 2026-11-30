"""HealthCore company-tools MCP server."""

from __future__ import annotations

import os

import uvicorn

from company_mcp.server import create_app


def main() -> None:
    port = int(os.environ.get("MCP_PORT", "8741"))
    base_url = os.environ.get("MCP_BASE_URL", f"http://127.0.0.1:{port}").rstrip("/")
    uvicorn.run(create_app(base_url), host="0.0.0.0", port=port)
