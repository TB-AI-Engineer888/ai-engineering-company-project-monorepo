"""Persist department approvals on the ticket opened in Part 1."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from sqlmodel import select

from data.pipelines.rfp_approval.document import render_final_document
from data.pipelines.rfp_approval.graph import branch_waiting, resume_branch, start_branch
from data.pipelines.rfp_intake.departments import DEPARTMENT_IDS, DEPARTMENTS

logger = logging.getLogger("rfp_approval")

_START_STATUSES = {"under_evaluation", "needs_human_review"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load(value: str | None, fallback: object) -> object:
    if not value:
        return fallback
    try:
        loaded = json.loads(value)
    except json.JSONDecodeError:
        return fallback
    return loaded


def _snapshot(row, evaluation: dict) -> dict:
    aspects = _load(row.key_aspects, [])
    return {
        "draft": row.draft_content or "",
        "contains_phi": bool(evaluation.get("contains_phi")),
        "committed_capacity": evaluation.get("committed_capacity"),
        "key_aspects": aspects if isinstance(aspects, list) else [],
        "approved": False,
    }


def _replace_traces(session, ticket_id: str, department_id: str, trace: list) -> None:
    from models import RfpNodeTrace

    rows = session.exec(
        select(RfpNodeTrace).where(
            RfpNodeTrace.ticket_id == ticket_id,
            RfpNodeTrace.department_id == department_id,
        )
    ).all()
    for row in rows:
        session.delete(row)
    for item in trace:
        stamp = item.get("timestamp")
        created = _now()
        if isinstance(stamp, str):
            try:
                created = datetime.fromisoformat(stamp)
            except ValueError:
                created = _now()
        session.add(
            RfpNodeTrace(
                ticket_id=ticket_id,
                department_id=department_id,
                agent=str(item.get("agent") or ""),
                input_text=str(item.get("input") or ""),
                output_text=str(item.get("output") or ""),
                created_at=created,
            )
        )


def _store_branch(session, row, state: dict, ticket_id: str) -> None:
    waiting = branch_waiting(ticket_id, row.department_id)
    if state.get("approved") and not waiting:
        row.approval_status = "approved"
        row.approver = DEPARTMENTS[row.department_id]["contact_name"]
        row.approved_at = _now()
    elif state.get("status") == "iteration_limit":
        row.approval_status = "iteration_limit"
        row.approver = None
        row.approved_at = None
    else:
        row.approval_status = "interrupted"
        row.approver = None
        row.approved_at = None
    if state.get("draft"):
        row.draft_content = state["draft"]
    session.add(row)
    _replace_traces(session, ticket_id, row.department_id, list(state.get("trace") or []))


def _maybe_finish(session, ticket, metadata, rows: list) -> None:
    from models import RfpFinalDocument

    if any(row.approval_status != "approved" for row in rows):
        ticket.status = "waiting_for_approval"
        return
    sections = {}
    for row in rows:
        evaluation = _load(row.evaluation_results, {}) or {}
        if not isinstance(evaluation, dict):
            evaluation = {}
        sections[row.department_id] = _snapshot(row, evaluation)
        sections[row.department_id]["approved"] = True
    meta = {
        "client_name": metadata.client_name if metadata is not None else None,
        "client_country": metadata.client_country if metadata is not None else None,
        "program_type": metadata.program_type if metadata is not None else None,
        "covered_population": metadata.covered_population if metadata is not None else None,
        "currency": metadata.currency if metadata is not None else None,
        "contains_phi": bool(metadata.contains_phi) if metadata is not None else False,
    }
    body = render_final_document(meta, sections)
    if body is None:
        ticket.status = "waiting_for_approval"
        return
    existing = session.exec(select(RfpFinalDocument).where(RfpFinalDocument.ticket_id == ticket.ticket_id)).first()
    if existing is None:
        existing = RfpFinalDocument(
            ticket_id=ticket.ticket_id,
            currency=meta["currency"],
            body=body,
            sections_json=json.dumps(sections, ensure_ascii=True),
            generated_at=_now(),
        )
    else:
        existing.body = body
        existing.currency = meta["currency"]
        existing.sections_json = json.dumps(sections, ensure_ascii=True)
        existing.generated_at = _now()
    session.add(existing)
    ticket.status = "done"


def start_approval(ticket_id: str) -> None:
    from data.pipelines.rfp_intake.repository import open_session
    from models import DepartmentSection, RfpMetadata, RfpTicket

    session = open_session()
    try:
        ticket = session.get(RfpTicket, ticket_id)
        if ticket is None or ticket.status not in _START_STATUSES:
            return
        metadata = session.exec(select(RfpMetadata).where(RfpMetadata.ticket_id == ticket_id)).first()
        rows = list(session.exec(select(DepartmentSection).where(DepartmentSection.ticket_id == ticket_id)).all())
        by_id = {row.department_id: row for row in rows}
        if any(department_id not in by_id or not by_id[department_id].draft_content for department_id in DEPARTMENT_IDS):
            return
        meta = {
            "client_name": metadata.client_name if metadata is not None else None,
            "client_country": metadata.client_country if metadata is not None else None,
            "program_type": metadata.program_type if metadata is not None else None,
            "covered_population": metadata.covered_population if metadata is not None else None,
            "currency": metadata.currency if metadata is not None else None,
            "contains_phi": bool(metadata.contains_phi) if metadata is not None else False,
        }
        snapshots = {}
        for department_id in DEPARTMENT_IDS:
            evaluation = _load(by_id[department_id].evaluation_results, {}) or {}
            if not isinstance(evaluation, dict):
                evaluation = {}
            snapshots[department_id] = _snapshot(by_id[department_id], evaluation)
        ticket.status = "waiting_for_approval"
        ticket.updated_at = _now()
        session.add(ticket)
        for department_id in DEPARTMENT_IDS:
            row = by_id[department_id]
            evaluation = _load(row.evaluation_results, {}) or {}
            if not isinstance(evaluation, dict):
                evaluation = {}
            state = start_branch(
                {
                    "ticket_id": ticket_id,
                    "department_id": department_id,
                    "approver_name": DEPARTMENTS[department_id]["contact_name"],
                    "draft": row.draft_content or "",
                    "evaluation": evaluation,
                    "metadata": meta,
                    "sections_snapshot": snapshots,
                    "decision": "",
                    "note": "",
                    "iterations": 0,
                    "approved": False,
                    "conflicts": [],
                    "status": "started",
                    "trace": [],
                }
            )
            _store_branch(session, row, state, ticket_id)
        session.commit()
        logger.info("rfp approval %s waiting_for_approval", ticket_id)
    except Exception as exc:
        session.rollback()
        logger.error("rfp approval failed for %s: %s", ticket_id, type(exc).__name__)
        raise
    finally:
        session.close()


def submit_decision(ticket_id: str, department_id: str, decision: str, note: str = "") -> None:
    from data.pipelines.rfp_intake.repository import open_session
    from models import DepartmentSection, RfpMetadata, RfpTicket

    if department_id not in DEPARTMENT_IDS:
        raise ValueError("Unknown department.")
    session = open_session()
    try:
        ticket = session.get(RfpTicket, ticket_id)
        if ticket is None or ticket.status != "waiting_for_approval":
            raise RuntimeError("This ticket is not waiting for approval.")
        row = session.exec(
            select(DepartmentSection).where(
                DepartmentSection.ticket_id == ticket_id,
                DepartmentSection.department_id == department_id,
            )
        ).first()
        if row is None:
            raise RuntimeError("This department has no section.")
        state = resume_branch(ticket_id, department_id, decision, note)
        _store_branch(session, row, state, ticket_id)
        session.commit()
        session.refresh(row)
        metadata = session.exec(select(RfpMetadata).where(RfpMetadata.ticket_id == ticket_id)).first()
        rows = list(session.exec(select(DepartmentSection).where(DepartmentSection.ticket_id == ticket_id)).all())
        _maybe_finish(session, ticket, metadata, rows)
        ticket.updated_at = _now()
        session.add(ticket)
        session.commit()
    except Exception as exc:
        session.rollback()
        logger.error("rfp decision failed for %s: %s", ticket_id, type(exc).__name__)
        raise
    finally:
        session.close()
