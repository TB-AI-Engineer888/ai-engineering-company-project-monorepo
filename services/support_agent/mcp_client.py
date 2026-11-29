"""Ticket and stock reads through the company-tools MCP server.

The graph calls this module instead of the incident routes or the inventory
service. Question parsing and the RAG routing stay in the graph.
"""

from __future__ import annotations

import asyncio
import json
import os

from langchain_mcp_adapters.client import MultiServerMCPClient

from support_agent.inventory import InventoryQuery, StockRecord
from support_agent.tickets import TicketQuery, _contract


def read_tickets_via_mcp(query: TicketQuery) -> list[dict]:
    from support_agent import tickets

    return tickets.run_with_timeout(
        lambda: _read_tickets_via_mcp(query),
        tickets.TICKET_TIMEOUT_SECONDS,
    )


def read_inventory_via_mcp(query: InventoryQuery) -> list[dict]:
    from support_agent import inventory
    from support_agent.tickets import run_with_timeout

    return run_with_timeout(
        lambda: _read_inventory_via_mcp(query),
        inventory.INVENTORY_TIMEOUT_SECONDS,
    )


def _read_tickets_via_mcp(query: TicketQuery) -> list[dict]:
    if query.ticket_id:
        payload = _call_tool("get_incident", {"incident_id": query.ticket_id})
    else:
        arguments = {
            "status": query.status,
            "origin": query.origin,
            "branch": query.branch,
            "category": query.category,
        }
        if not any(arguments.values()):
            return []
        payload = _call_tool("list_incidents", arguments)
    if not isinstance(payload, dict) or payload.get("error"):
        raise RuntimeError("ticket tool did not return a ticket")
    rows = payload.get("tickets") or []
    return [_contract(row) for row in rows if isinstance(row, dict)]


def _read_inventory_via_mcp(query: InventoryQuery) -> list[dict]:
    payload = _call_tool("query_inventory", {"product": query.product})
    if not isinstance(payload, dict) or payload.get("error"):
        raise RuntimeError("inventory tool did not return stock")
    rows = payload.get("products") or []
    return [StockRecord.model_validate(row).model_dump() for row in rows if isinstance(row, dict)]


def _call_tool(name: str, arguments: dict) -> dict:
    url = os.environ.get("MCP_SERVER_URL", "").strip()
    token = os.environ.get("MCP_ACCESS_TOKEN", "").strip()
    if not url or not token:
        raise RuntimeError("MCP_SERVER_URL and MCP_ACCESS_TOKEN are required")

    async def run() -> object:
        client = MultiServerMCPClient(
            {
                "company": {
                    "transport": "streamable_http",
                    "url": url,
                    "headers": {"Authorization": f"Bearer {token}"},
                    "timeout": 4,
                }
            }
        )
        tools = await client.get_tools(server_name="company")
        match = next(tool for tool in tools if tool.name == name)
        return await match.ainvoke(arguments)

    return _as_dict(asyncio.run(run()))


def _as_dict(raw: object) -> dict:
    if isinstance(raw, dict):
        if any(key in raw for key in ("error", "tickets", "products", "incident")):
            return raw
        text = raw.get("text")
        if isinstance(text, str):
            return _as_dict(text)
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
                texts.append(item["text"])
        if texts:
            return _as_dict("".join(texts))
    raise RuntimeError("unexpected MCP tool result")
