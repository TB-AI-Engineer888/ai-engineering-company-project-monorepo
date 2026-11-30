"""Company tools. Tickets go through the incident HTTP handlers. Stock goes through load_product_rows."""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
from pathlib import Path

from fastmcp import FastMCP
from mcpauth import MCPAuth
from mcpauth.exceptions import BearerAuthExceptionCode, MCPAuthBearerAuthException
from starlette.requests import Request
from starlette.responses import JSONResponse

_REPO = Path(__file__).resolve().parents[3]
for _path in (str(_REPO / "services"), str(_REPO / "services" / "api")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

log = logging.getLogger("mcps.company_tools")
_auth: MCPAuth | None = None


def configure(auth: MCPAuth) -> None:
    global _auth
    _auth = auth


def register(mcp: FastMCP) -> None:
    @mcp.tool(name="create_incident", run_in_thread=False)
    async def create_incident(
        title: str,
        description: str,
        category: str,
        status: str,
        origin: str,
        branch: str,
    ) -> dict:
        """Create a ticket through POST /api/incidents.

        Fields match the incident API: title, description, category, status, origin, branch.
        Requires the incidents:write scope.
        """

        denied = _require("incidents:write")
        if denied:
            return _finish("create_incident", denied)
        from incident_routes import post_incident

        response = await post_incident(
            _request(
                "POST",
                "/api/incidents",
                {
                    "title": title,
                    "description": description,
                    "category": category,
                    "status": status,
                    "origin": origin,
                    "branch": branch,
                },
            )
        )
        return _finish("create_incident", _from_response(response), ok="created")

    @mcp.tool(name="update_incident_status", run_in_thread=False)
    async def update_incident_status(incident_id: str, status: str) -> dict:
        """Change a ticket's status through PATCH /api/incidents/{id}/status.

        This is the status route only. Requires the incidents:write scope.
        """

        denied = _require("incidents:write")
        if denied:
            return _finish("update_incident_status", denied)
        from incident_routes import patch_status

        response = await patch_status(
            incident_id,
            _request("PATCH", f"/api/incidents/{incident_id}/status", {"status": status}),
        )
        return _finish("update_incident_status", _from_response(response), ok="updated")

    @mcp.tool(name="get_incident", run_in_thread=False)
    async def get_incident(incident_id: str) -> dict:
        """Read one ticket through GET /api/incidents/{id}. Requires the incidents:read scope."""

        denied = _require("incidents:read")
        if denied:
            return _finish("get_incident", denied)
        from incident_routes import get_one

        return _finish("get_incident", _from_response(get_one(incident_id)))

    @mcp.tool(name="list_incidents", run_in_thread=False)
    async def list_incidents(
        status: str = "",
        origin: str = "",
        branch: str = "",
        category: str = "",
    ) -> dict:
        """List tickets through GET /api/incidents.

        Filters use the API names status, origin, branch, and category.
        Requires the incidents:read scope.
        """

        denied = _require("incidents:read")
        if denied:
            return _finish("list_incidents", denied)
        from incident_routes import get_incidents
        from urllib.parse import urlencode

        filters = {
            key: value
            for key, value in {
                "status": status,
                "origin": origin,
                "branch": branch,
                "category": category,
            }.items()
            if value
        }
        response = get_incidents(_request("GET", "/api/incidents", query=urlencode(filters)))
        return _finish("list_incidents", _from_response(response, many=True))

    @mcp.tool(name="query_inventory", run_in_thread=False)
    async def query_inventory(product: str) -> dict:
        """Read stock through the inventory service's load_product_rows.

        Requires the inventory:read scope. This tool does not change stock.
        """

        denied = _require("inventory:read")
        if denied:
            return _finish("query_inventory", denied)
        try:
            products = _load_products(product)
        except Exception:
            log.exception("inventory query failed")
            return _finish(
                "query_inventory",
                {
                    "error": "inventory_unavailable",
                    "error_description": "I couldn't confirm that stock right now",
                    "products": [],
                },
            )
        return _finish("query_inventory", {"products": products})

    @mcp.tool(name="modify_inventory", run_in_thread=False)
    async def modify_inventory(product: str, quantity: int) -> dict:
        """Reject an inventory write. No scope can create or change stock through this server."""

        del product, quantity
        return _finish(
            "modify_inventory",
            {
                "error": "inventory_write_forbidden",
                "error_description": "Inventory is read-only. This server rejected the write.",
            },
        )


def _subject() -> str:
    if _auth is None or _auth.auth_info is None or not _auth.auth_info.subject:
        return "unknown"
    return _auth.auth_info.subject


def _require(scope: str) -> dict | None:
    info = None if _auth is None else _auth.auth_info
    if info is None:
        return {
            "error": "invalid_token",
            "error_description": "Authentication required.",
        }
    if scope not in info.scopes:
        denied = MCPAuthBearerAuthException(BearerAuthExceptionCode.MISSING_REQUIRED_SCOPES)
        return denied.to_json()
    return None


def _finish(tool: str, payload: dict, ok: str = "ok") -> dict:
    code = str(payload.get("error") or ok)
    log.info("tool=%s client=%s result=%s", tool, _subject(), code)
    return payload


def _from_response(response: JSONResponse, many: bool = False) -> dict:
    try:
        body = json.loads(response.body)
    except Exception:
        body = None
    if response.status_code == 400:
        message = "The request is invalid."
        field = None
        if isinstance(body, dict):
            message = str(body.get("message") or message)
            field = body.get("field")
        payload = {"error": "validation_error", "error_description": message}
        if field:
            payload["field"] = field
        return payload
    if response.status_code == 404:
        return {
            "error": "not_found",
            "error_description": "No incident exists with that id.",
            "tickets": [],
        }
    if response.status_code >= 400:
        return {
            "error": "service_error",
            "error_description": "The incident service could not complete the request.",
        }
    if many:
        rows = body if isinstance(body, list) else []
        return {"tickets": rows}
    if isinstance(body, dict):
        return {"tickets": [body], "incident": body}
    return {"tickets": []}


def _request(method: str, path: str, body: dict | None = None, query: str = "") -> Request:
    raw = b"" if body is None else json.dumps(body).encode()

    async def receive():
        return {"type": "http.request", "body": raw, "more_body": False}

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "headers": [(b"content-type", b"application/json")],
        "client": ("127.0.0.1", 0),
        "server": ("127.0.0.1", 80),
    }
    return Request(scope, receive)


def _load_products(product: str) -> list[dict]:
    from sqlmodel import Session

    from database import get_engine

    module = _inventory_module()
    with Session(get_engine()) as session:
        rows = module.load_product_rows(session)
    needle = product.strip().casefold()
    matched: list[dict] = []
    for row in rows:
        data = row.model_dump(mode="json")
        name = str(data.get("name", "")).casefold()
        sku = str(data.get("sku", "")).casefold()
        if needle and needle not in name and needle not in sku:
            continue
        matched.append(
            {
                "id": data.get("id"),
                "name": data.get("name"),
                "sku": data.get("sku"),
                "category": data.get("category"),
                "unit": data.get("unit"),
                "country": data.get("country"),
                "current_stock": data.get("current_stock"),
            }
        )
    return matched


def _inventory_module():
    import types

    # The router imports the login dependency at import time. Stock reads still call load_product_rows.
    if "deps" not in sys.modules:
        deps = types.ModuleType("deps")
        deps.get_current_user = lambda: None
        sys.modules["deps"] = deps
    path = _REPO / "services" / "routers" / "inventory.py"
    spec = importlib.util.spec_from_file_location("healthcore_inventory_mcp", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Unable to load services/routers/inventory.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
