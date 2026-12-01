"""Persist Part 2 drafts onto the ticket created in Part 1."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from sqlmodel import select

from data.pipelines.rfp_response.loop import generate_and_evaluate

logger = logging.getLogger("rfp_response")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load(value: str | None) -> dict:
    if not value:
        return {}
    try:
        loaded = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _set_status(session, ticket, status: str) -> None:
    ticket.status = status
    ticket.updated_at = _now()
    session.add(ticket)
    session.commit()


def draft_ticket(ticket_id: str) -> None:
    from data.pipelines.rfp_intake.repository import open_session
    from models import DepartmentSection, RfpTicket

    session = open_session()
    try:
        ticket = session.get(RfpTicket, ticket_id)
        if ticket is None or not ticket.handoff_ready or not ticket.handoff_payload:
            return
        handoff = _load(ticket.handoff_payload)
        if not handoff.get("workstreams"):
            return
        handoff["ticket_id"] = ticket.ticket_id
        handoff["rfp_id"] = ticket.rfp_id
        _set_status(session, ticket, "drafting")
        _set_status(session, ticket, "under_evaluation")
        result = generate_and_evaluate(handoff)
        sections = session.exec(select(DepartmentSection).where(DepartmentSection.ticket_id == ticket_id)).all()
        by_id = {row.department_id: row for row in sections}
        for item in result["sections"]:
            row = by_id.get(item["department_id"])
            if row is None:
                continue
            evaluation = dict(item["evaluation"])
            evaluation["contains_phi"] = bool(handoff.get("contains_phi"))
            evaluation["needs_human_review"] = bool(item["needs_human_review"])
            row.draft_content = item["draft_content"]
            row.evaluation_results = json.dumps(evaluation, ensure_ascii=True)
            session.add(row)
        payload = dict(handoff)
        payload["part_2"] = result["part_3_handoff"]
        payload["ready_for_part_3"] = True
        ticket.handoff_payload = json.dumps(payload, ensure_ascii=True)
        ticket.handoff_ready = True
        ticket.status = result["status"]
        ticket.error_message = None
        ticket.updated_at = _now()
        session.add(ticket)
        session.commit()
        logger.info("rfp response %s -> %s", ticket_id, result["status"])
    except Exception as exc:
        session.rollback()
        logger.error("rfp response failed for %s: %s", ticket_id, type(exc).__name__)
        failed = open_session()
        try:
            current = failed.get(RfpTicket, ticket_id)
            if current is not None and current.status in {"drafting", "under_evaluation"}:
                current.error_message = (
                    "The draft stopped before it finished. "
                    "Run scripts/run_rfp_response.py for this ticket."
                )
                current.status = "needs_human_review"
                current.updated_at = _now()
                failed.add(current)
                failed.commit()
        finally:
            failed.close()
    finally:
        session.close()
