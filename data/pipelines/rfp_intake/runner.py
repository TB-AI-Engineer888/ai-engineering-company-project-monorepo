"""Run conversion and the intake graph for one ticket."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from data.pipelines.rfp_intake.convert import pdf_to_markdown
from data.pipelines.rfp_intake.graph import run_intake
from data.pipelines.rfp_intake.phi import redact_phi
from data.pipelines.rfp_intake.readability_metrics import readability_metrics
from data.pipelines.rfp_intake.repository import mark_failed, open_session, replace_analysis

logger = logging.getLogger("rfp_intake")
_ROOT = Path(__file__).resolve().parents[3]


def _publish_registered_rfp(ticket: object, metadata: dict) -> None:
    services = str(_ROOT / "services")
    if services not in sys.path:
        sys.path.insert(0, services)
    from rfp_events import publish_registered_rfp

    publish_registered_rfp(ticket, metadata)


def _pdf_path(relative: str) -> Path:
    path = Path(relative)
    if path.is_absolute():
        return path
    return _ROOT / path


def process_ticket(ticket_id: str) -> None:
    session = open_session()
    try:
        from models import RfpTicket

        ticket = session.get(RfpTicket, ticket_id)
        if ticket is None:
            return
        markdown = pdf_to_markdown(_pdf_path(ticket.raw_pdf_path))
        redacted, contains_phi = redact_phi(markdown)
        state = run_intake(redacted, contains_phi)
        replace_analysis(
            session,
            ticket_id,
            {
                "status": state["status"],
                "classification": state["classification"],
                "metadata": state["metadata"],
                "metrics": readability_metrics(redacted),
                "contains_phi": contains_phi,
                "sections": state["handoff"].get("workstreams", []) if state["status"] == "intake_complete" else [],
                "handoff": state["handoff"],
            },
        )
        session.commit()
        if state["status"] == "intake_complete":
            saved = session.get(RfpTicket, ticket_id)
            if saved is not None and saved.rfp_id:
                _publish_registered_rfp(saved, state["metadata"])
        logger.info("rfp intake %s -> %s", ticket_id, state["status"])
    except Exception as exc:
        session.rollback()
        logger.error("rfp intake failed for %s: %s", ticket_id, type(exc).__name__)
        failed = open_session()
        try:
            mark_failed(failed, ticket_id)
            failed.commit()
        finally:
            failed.close()
    finally:
        session.close()
