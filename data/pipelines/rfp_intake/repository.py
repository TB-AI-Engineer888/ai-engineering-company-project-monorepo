"""PostgreSQL persistence for tickets, metadata, and department key aspects."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
_SERVICES = _ROOT / "services"
if str(_SERVICES) not in sys.path:
    sys.path.insert(0, str(_SERVICES))

from sqlmodel import Session, select

from models import DepartmentSection, RfpFinalDocument, RfpMetadata, RfpNodeTrace, RfpTicket


def _now() -> datetime:
    return datetime.now(timezone.utc)


def open_session() -> Session:
    from database import get_engine

    return Session(get_engine())


def _dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=True)


def _load(value: str | None, fallback: object) -> object:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return fallback


def replace_analysis(session: Session, ticket_id: str, result: dict) -> None:
    ticket = session.get(RfpTicket, ticket_id)
    if ticket is None:
        raise LookupError(ticket_id)
    for row in session.exec(select(RfpMetadata).where(RfpMetadata.ticket_id == ticket_id)).all():
        session.delete(row)
    for row in session.exec(select(DepartmentSection).where(DepartmentSection.ticket_id == ticket_id)).all():
        session.delete(row)

    metadata = result["metadata"]
    metrics = result["metrics"]
    status = result["status"]
    session.add(
        RfpMetadata(
            ticket_id=ticket_id,
            client_name=metadata.get("client_name"),
            client_country=metadata.get("client_country"),
            program_type=metadata.get("program_type"),
            covered_population=metadata.get("covered_population"),
            deadline=metadata.get("deadline"),
            budget_range=metadata.get("budget_range"),
            departments_needed=_dump(metadata.get("departments_needed") or []),
            currency=metadata.get("currency"),
            flesch_kincaid_grade=metrics.get("flesch_kincaid_grade"),
            flesch_reading_ease=metrics.get("flesch_reading_ease"),
            gunning_fog=metrics.get("gunning_fog"),
            smog_index=metrics.get("smog_index"),
            coleman_liau_index=metrics.get("coleman_liau_index"),
            automated_readability_index=metrics.get("automated_readability_index"),
            word_count=int(metrics.get("word_count") or 0),
            estimated_tokens=int(metrics.get("estimated_tokens") or 0),
            processing_cost_band=metrics.get("processing_cost_band"),
            is_rfp=bool(result["classification"]["is_rfp"]),
            classification_reason=result["classification"]["reason"],
            contains_phi=bool(result["contains_phi"]),
        )
    )
    if status == "intake_complete":
        ticket.rfp_id = f"HCR-{ticket_id[:8].upper()}"
        ticket.handoff_ready = True
        handoff = dict(result["handoff"])
        handoff["ticket_id"] = ticket_id
        handoff["rfp_id"] = ticket.rfp_id
        ticket.handoff_payload = _dump(handoff)
        for section in result["sections"]:
            session.add(
                DepartmentSection(
                    ticket_id=ticket_id,
                    department_id=section["department_id"],
                    key_aspects=_dump(section["key_aspects"]),
                    open_questions=_dump(section["open_questions"]),
                    contact_name=section["contact_name"],
                    contact_role=section["contact_role"],
                    evaluation_results=_dump({"contains_phi": bool(section["contains_phi"])}),
                )
            )
    else:
        ticket.rfp_id = None
        ticket.handoff_ready = False
        ticket.handoff_payload = None
    ticket.status = status
    ticket.error_message = None
    ticket.updated_at = _now()
    session.add(ticket)


def mark_failed(session: Session, ticket_id: str) -> None:
    ticket = session.get(RfpTicket, ticket_id)
    if ticket is None or ticket.status != "analyzing":
        return
    ticket.error_message = (
        "The intake stopped before it finished. "
        "Run scripts/reprocess_rfp_intake.py for this ticket."
    )
    ticket.handoff_ready = False
    ticket.updated_at = _now()
    session.add(ticket)


def ticket_payload(session: Session, ticket_id: str) -> dict | None:
    ticket = session.get(RfpTicket, ticket_id)
    if ticket is None:
        return None
    metadata = session.exec(select(RfpMetadata).where(RfpMetadata.ticket_id == ticket_id)).first()
    sections = session.exec(select(DepartmentSection).where(DepartmentSection.ticket_id == ticket_id)).all()
    final_document = session.exec(select(RfpFinalDocument).where(RfpFinalDocument.ticket_id == ticket_id)).first()
    traces = session.exec(select(RfpNodeTrace).where(RfpNodeTrace.ticket_id == ticket_id)).all()
    return _public_ticket(ticket, metadata, sections, final_document, traces)


def list_tickets(session: Session) -> list[dict]:
    tickets = session.exec(select(RfpTicket).order_by(RfpTicket.created_at.desc())).all()
    payloads = []
    for ticket in tickets:
        payload = ticket_payload(session, ticket.ticket_id)
        if payload is not None:
            payloads.append(payload)
    return payloads


def _public_ticket(
    ticket: RfpTicket,
    metadata: RfpMetadata | None,
    sections: list[DepartmentSection],
    final_document: RfpFinalDocument | None = None,
    traces: list[RfpNodeTrace] | None = None,
) -> dict:
    meta = None
    if metadata is not None:
        meta = {
            "client_name": metadata.client_name,
            "client_country": metadata.client_country,
            "program_type": metadata.program_type,
            "covered_population": metadata.covered_population,
            "deadline": metadata.deadline,
            "budget_range": metadata.budget_range,
            "departments_needed": _load(metadata.departments_needed, []),
            "currency": metadata.currency,
            "word_count": metadata.word_count,
            "estimated_tokens": metadata.estimated_tokens,
            "processing_cost_band": metadata.processing_cost_band,
            "flesch_kincaid_grade": metadata.flesch_kincaid_grade,
            "flesch_reading_ease": metadata.flesch_reading_ease,
            "gunning_fog": metadata.gunning_fog,
            "smog_index": metadata.smog_index,
            "coleman_liau_index": metadata.coleman_liau_index,
            "automated_readability_index": metadata.automated_readability_index,
            "is_rfp": metadata.is_rfp,
            "classification_reason": metadata.classification_reason,
            "contains_phi": metadata.contains_phi,
        }
    visible_sections = []
    if ticket.status in {
        "intake_complete",
        "drafting",
        "under_evaluation",
        "needs_human_review",
        "waiting_for_approval",
        "done",
    }:
        for section in sections:
            evaluation = _load(section.evaluation_results, {}) or {}
            if not isinstance(evaluation, dict):
                evaluation = {}
            visible_sections.append(
                {
                    "department_id": section.department_id,
                    "contact_name": section.contact_name,
                    "contact_role": section.contact_role,
                    "key_aspects": _load(section.key_aspects, []),
                    "open_questions": _load(section.open_questions, []),
                    "contains_phi": bool(evaluation.get("contains_phi")),
                    "draft_content": section.draft_content,
                    "evaluation": evaluation if "overall_pass" in evaluation else None,
                    "needs_human_review": bool(evaluation.get("needs_human_review")),
                    "approval_status": section.approval_status,
                    "approver": section.approver,
                    "approved_at": section.approved_at.isoformat() if section.approved_at else None,
                }
            )
    return {
        "ticket_id": ticket.ticket_id,
        "rfp_id": ticket.rfp_id,
        "status": ticket.status,
        "original_filename": ticket.original_filename,
        "error_message": ticket.error_message,
        "handoff_ready": ticket.handoff_ready,
        "handoff": _load(ticket.handoff_payload, None) if ticket.handoff_ready else None,
        "created_at": ticket.created_at.isoformat(),
        "updated_at": ticket.updated_at.isoformat(),
        "metadata": meta,
        "sections": visible_sections,
        "final_document": None
        if final_document is None
        else {
            "ticket_id": final_document.ticket_id,
            "sections": _load(final_document.sections_json, {}),
            "currency": final_document.currency,
            "body": final_document.body,
            "generated_at": final_document.generated_at.isoformat(),
        },
        "traces": [
            {
                "department_id": item.department_id,
                "agent": item.agent,
                "input": item.input_text,
                "output": item.output_text,
                "timestamp": item.created_at.isoformat(),
            }
            for item in (traces or [])
        ],
    }
