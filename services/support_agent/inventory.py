"""Read-only stock lookup against the inventory manager already in this repo.

GET /inventory/products requires a bearer token. The token is read from
INVENTORY_ACCESS_TOKEN. This module never creates or changes stock.
"""

from __future__ import annotations

import importlib.util
import os
import re
import sys
from pathlib import Path

from pydantic import BaseModel, ConfigDict

_SERVICES = Path(__file__).resolve().parents[1]
_API_DIR = _SERVICES / "api"
for _path in (str(_SERVICES), str(_API_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

INVENTORY_TIMEOUT_SECONDS = 5
INVENTORY_UNAVAILABLE = "I couldn't confirm that stock right now"

_INVENTORY_WORD = re.compile(r"\b(?:stock|inventory)\b", re.IGNORECASE)
_PRODUCT = re.compile(
    r"\b(?:stock|inventory)\s+of\s+(.+?)(?:\s+and\b|[?.!]|$)",
    re.IGNORECASE,
)


class InventoryQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product: str


class StockRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    name: str
    sku: str
    category: str
    unit: str
    country: str
    current_stock: int


def needs_inventory(question: str) -> bool:
    return _INVENTORY_WORD.search(question) is not None


def inventory_query_from_question(question: str) -> InventoryQuery:
    found = _PRODUCT.search(question)
    product = found.group(1).strip(" ?.!") if found else ""
    return InventoryQuery(product=product)


def inventory_sentence(rows: list[dict]) -> str:
    lines: list[str] = []
    for row in rows:
        lines.append(f"{row['name']} ({row['sku']}) has {row['current_stock']} in stock.")
    return " ".join(lines)


def _load_inventory():
    path = _SERVICES / "routers" / "inventory.py"
    spec = importlib.util.spec_from_file_location("healthcore_inventory_lookup", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Unable to load services/routers/inventory.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _require_inventory_auth() -> None:
    token = os.environ.get("INVENTORY_ACCESS_TOKEN", "").strip()
    if not token:
        raise PermissionError("INVENTORY_ACCESS_TOKEN is not set")
    from security import decode_access_token
    from users import get_user_by_id

    user_id = decode_access_token(token)
    user = get_user_by_id(user_id)
    if user is None or not user.get("is_active", False):
        raise PermissionError("inventory token was rejected")


def _read_inventory(query: InventoryQuery) -> list[dict]:
    product = query.product.strip()
    if not product:
        return []
    _require_inventory_auth()
    from sqlmodel import Session

    from database import get_engine

    module = _load_inventory()
    with Session(get_engine()) as session:
        rows = module.load_product_rows(session)
    needle = product.casefold()
    matched: list[dict] = []
    for row in rows:
        data = row.model_dump(mode="json")
        if needle in str(data.get("name", "")).casefold() or needle in str(data.get("sku", "")).casefold():
            matched.append(StockRecord.model_validate(data).model_dump())
    return matched


def read_inventory(query: InventoryQuery) -> list[dict]:
    from support_agent.tickets import run_with_timeout

    return run_with_timeout(lambda: _read_inventory(query), INVENTORY_TIMEOUT_SECONDS)
