"""Read-only ticket lookup against the incident manager already in this repo.

The incident GET routes do not require authentication. This module only calls
those GET handlers. It never creates, updates, or deletes a ticket.
"""

from __future__ import annotations

import json
import re
import sys
import threading
from pathlib import Path
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict

_API_DIR = Path(__file__).resolve().parents[1] / "api"
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

TICKET_TIMEOUT_SECONDS = 5
TICKET_UNAVAILABLE = "I couldn't confirm that ticket's status right now"

_TICKET_WORD = re.compile(r"\b(?:tickets?|incidents?)\b", re.IGNORECASE)
_TICKET_ID = re.compile(
    r"\b(?:tickets?|incidents?)(?:\s+(?:id|number|#))?\s*#?\s*"
    r"([0-9a-fA-F]{8}-[0-9a-fA-F-]{27,}|HC-\d+|\d+)\b",
    re.IGNORECASE,
)
_STATUS = re.compile(r"\b(in progress|in_progress|open|resolved|discarded)\b", re.IGNORECASE)
_ORIGIN = re.compile(r"\b(customer|branch|internal)\b", re.IGNORECASE)
_CATEGORY = re.compile(
    r"\b(clinical_equipment|it_system|billing_error|compliance_breach|patient_experience|"
    r"staff_issue|facility_issue|referral_issue|other)\b",
    re.IGNORECASE,
)
_BRANCH = re.compile(
    r"\b(austin_north|dallas_uptown|houston_med_center|san_antonio_west|miami_brickell|"
    r"miami_doral|orlando_east|tampa_bay|atlanta_midtown|london_city|london_west|"
    r"manchester_central|central|savannah)\b",
    re.IGNORECASE,
)


class TicketQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket_id: str = ""
    status: str = ""
    origin: str = ""
    branch: str = ""
    category: str = ""


class TicketRecord(BaseModel):
    """Fields the incident GET handlers return. `source` is the API's `origin`."""

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    description: str
    category: str
    status: str
    source: str
    origin: str
    branch: str
    created_at: str
    updated_at: str


def needs_ticket(question: str) -> bool:
    if not _TICKET_WORD.search(question):
        return False
    if _TICKET_ID.search(question):
        return True
    if re.search(r"\bstatus\b", question, re.IGNORECASE):
        return True
    return _STATUS.search(question) is not None


def ticket_query_from_question(question: str) -> TicketQuery:
    found_id = _TICKET_ID.search(question)
    if found_id:
        return TicketQuery(ticket_id=found_id.group(1))
    status = ""
    found_status = _STATUS.search(question)
    if found_status:
        status = found_status.group(1).lower().replace(" ", "_")
    origin = ""
    found_origin = _ORIGIN.search(question)
    if found_origin:
        origin = found_origin.group(1).lower()
    category = ""
    found_category = _CATEGORY.search(question)
    if found_category:
        category = found_category.group(1).lower()
    branch = ""
    found_branch = _BRANCH.search(question)
    if found_branch:
        branch = found_branch.group(1).lower()
    return TicketQuery(status=status, origin=origin, branch=branch, category=category)


def tickets_sentence(records: list[dict]) -> str:
    lines: list[str] = []
    for record in records:
        lines.append(
            f"Ticket {record['id']} is {record['status']}. "
            f"Category: {record['category']}. "
            f"Source: {record['source']}. "
            f"Opened: {record['created_at']}. Updated: {record['updated_at']}."
        )
    return " ".join(lines)


def _contract(payload: dict) -> dict:
    origin = str(payload.get("origin") or "")
    record = TicketRecord(
        id=str(payload.get("id") or ""),
        title=str(payload.get("title") or ""),
        description=str(payload.get("description") or ""),
        category=str(payload.get("category") or ""),
        status=str(payload.get("status") or ""),
        source=origin,
        origin=origin,
        branch=str(payload.get("branch") or ""),
        created_at=str(payload.get("created_at") or ""),
        updated_at=str(payload.get("updated_at") or ""),
    )
    return record.model_dump()


def _payload(response) -> dict | list:
    return json.loads(response.body)


def _read_tickets(query: TicketQuery) -> list[dict]:
    from incident_routes import get_incidents, get_one
    from starlette.requests import Request

    if query.ticket_id:
        response = get_one(query.ticket_id)
        if response.status_code != 200:
            return []
        body = _payload(response)
        if not isinstance(body, dict):
            return []
        return [_contract(body)]

    filters = {
        key: value
        for key, value in {
            "status": query.status,
            "origin": query.origin,
            "branch": query.branch,
            "category": query.category,
        }.items()
        if value
    }
    if not filters:
        return []
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/incidents",
        "raw_path": b"/api/incidents",
        "query_string": urlencode(filters).encode(),
        "headers": [],
        "client": ("127.0.0.1", 0),
        "server": ("127.0.0.1", 80),
    }
    response = get_incidents(Request(scope))
    if response.status_code != 200:
        return []
    body = _payload(response)
    if not isinstance(body, list):
        return []
    return [_contract(item) for item in body if isinstance(item, dict)]


def run_with_timeout(fn, seconds: float):
    box: dict = {}

    def target() -> None:
        try:
            box["value"] = fn()
        except Exception as exc:
            box["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        raise TimeoutError(f"timed out after {seconds} seconds")
    if "error" in box:
        raise box["error"]
    return box["value"]


def read_tickets(query: TicketQuery) -> list[dict]:
    return run_with_timeout(lambda: _read_tickets(query), TICKET_TIMEOUT_SECONDS)
