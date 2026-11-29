"""MCP server checks: OAuth, scopes, the real incident API, and the inventory write rejection."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "pipelines"))
sys.path.insert(0, str(ROOT / "services" / "api"))

from langchain_mcp_adapters.client import MultiServerMCPClient
from mcp_harness import CompanyMcp

_NEW = {
    "title": "Check-in delay",
    "description": "The front desk could not confirm the appointment.",
    "category": "patient_experience",
    "status": "open",
    "origin": "customer",
    "branch": "miami_brickell",
}


def _exception_text(exc: BaseException) -> str:
    parts = [str(exc), repr(exc)]
    nested = getattr(exc, "exceptions", ())
    for item in nested:
        parts.append(_exception_text(item))
    return " ".join(parts)


def _payload(raw: object) -> dict:
    if isinstance(raw, dict):
        if "error" in raw or "tickets" in raw or "products" in raw or "incident" in raw:
            return raw
        text = raw.get("text")
        if isinstance(text, str):
            return _payload(text)
    if isinstance(raw, str):
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    if isinstance(raw, list):
        texts: list[str] = []
        for item in raw:
            if isinstance(item, str):
                texts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                texts.append(str(item["text"]))
        if texts:
            return _payload("".join(texts))
    raise AssertionError(f"unexpected tool result: {raw!r}")


def _call(base: str, token: str | None, name: str, arguments: dict) -> dict:
    headers = {"Authorization": f"Bearer {token}"} if token else None

    async def run() -> object:
        client = MultiServerMCPClient(
            {
                "company": {
                    "transport": "streamable_http",
                    "url": f"{base}/mcp",
                    "headers": headers,
                    "timeout": 10,
                }
            }
        )
        tools = await client.get_tools(server_name="company")
        match = next(tool for tool in tools if tool.name == name)
        return await match.ainvoke(arguments)

    return _payload(asyncio.run(run()))


def test_missing_token_cannot_list_or_call_tools(tmp_path) -> None:
    with CompanyMcp(tmp_path / "incidents.sqlite") as server:
        response = httpx.post(
            f"{server.base}/mcp",
            headers={"accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            timeout=10,
        )
        assert response.status_code == 401
        assert response.json()["error"] == "missing_auth_header"
        assert "resource_metadata" in response.headers["www-authenticate"]
        try:
            asyncio.run(
                MultiServerMCPClient(
                    {
                        "company": {
                            "transport": "streamable_http",
                            "url": f"{server.base}/mcp",
                            "timeout": 10,
                        }
                    }
                ).get_tools(server_name="company")
            )
        except BaseException as exc:
            assert "401" in _exception_text(exc) or "missing_auth_header" in _exception_text(exc)
        else:
            raise AssertionError("tools/list succeeded without a token")


def test_read_scope_loads_a_real_ticket_and_write_scope_patches_status(tmp_path) -> None:
    with CompanyMcp(tmp_path / "incidents.sqlite") as server:
        writer = server.token("incidents:write", sub="writer")
        created = _call(server.base, writer, "create_incident", _NEW)
        incident = created["incident"]
        assert incident["status"] == "open"
        assert incident["origin"] == "customer"
        reader = server.token("incidents:read", sub="reader")
        fetched = _call(server.base, reader, "get_incident", {"incident_id": incident["id"]})
        assert fetched["tickets"][0]["status"] == "open"
        updated = _call(
            server.base,
            writer,
            "update_incident_status",
            {"incident_id": incident["id"], "status": "in_progress"},
        )
        assert updated["incident"]["status"] == "in_progress"
        listed = _call(server.base, reader, "list_incidents", {"status": "in_progress"})
        assert any(row["id"] == incident["id"] for row in listed["tickets"])
        denied = _call(server.base, reader, "create_incident", _NEW)
        assert denied["error"] == "missing_required_scopes"
        log = server.log_text()
        assert "tool=create_incident client=writer result=created" in log
        assert "tool=get_incident client=reader result=ok" in log
        assert "tool=update_incident_status client=writer result=updated" in log
        assert "tool=create_incident client=reader result=missing_required_scopes" in log


def test_invalid_category_is_validation_error(tmp_path) -> None:
    with CompanyMcp(tmp_path / "incidents.sqlite") as server:
        token = server.token("incidents:write")
        payload = _call(server.base, token, "create_incident", {**_NEW, "category": "not-a-category"})
        assert payload["error"] == "validation_error"
        assert payload["error"] != "server_error"
        assert "tool=create_incident client=eval-user result=validation_error" in server.log_text()


def test_inventory_read_is_authorized_and_write_is_forbidden(tmp_path) -> None:
    with CompanyMcp(tmp_path / "incidents.sqlite") as server:
        reader = server.token("inventory:read", sub="stock")
        queried = _call(server.base, reader, "query_inventory", {"product": "nitrile gloves"})
        assert queried.get("error") in {None, "inventory_unavailable"}
        assert queried.get("error") != "missing_required_scopes"
        if queried.get("error") is None:
            assert "products" in queried
        denied = _call(server.base, reader, "modify_inventory", {"product": "nitrile gloves", "quantity": 5})
        assert denied["error"] == "inventory_write_forbidden"
        writer = server.token("incidents:write", sub="stock-writer")
        still_denied = _call(
            server.base,
            writer,
            "modify_inventory",
            {"product": "nitrile gloves", "quantity": 5},
        )
        assert still_denied["error"] == "inventory_write_forbidden"
        log = server.log_text()
        assert "tool=query_inventory client=stock result=" in log
        assert "tool=modify_inventory client=stock result=inventory_write_forbidden" in log


def test_tools_call_the_real_incident_routes_and_reject_inventory_writes() -> None:
    source = (ROOT / "mcps" / "src" / "company_mcp" / "tools.py").read_text(encoding="utf-8")
    assert "post_incident" in source
    assert "patch_status" in source
    assert "get_one" in source
    assert "get_incidents" in source
    assert "load_product_rows" in source
    assert "inventory_write_forbidden" in source
    assert "update_incident_status(" not in source.split("async def update_incident_status", 1)[1].split("async def get_incident", 1)[0]
