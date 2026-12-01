"""Ticket persistence and isolation. Uses SQLite so the test does not need Supabase."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVICES = ROOT / "services"
for path in (str(ROOT), str(SERVICES)):
    if path not in sys.path:
        sys.path.insert(0, path)

from sqlmodel import Session, SQLModel, create_engine

from data.pipelines.rfp_intake import repository
from data.pipelines.rfp_intake.graph import run_intake
from data.pipelines.rfp_intake.phi import redact_phi
from data.pipelines.rfp_intake.readability_metrics import readability_metrics
from models import DepartmentSection, RfpMetadata, RfpTicket
from tests.pipelines.test_rfp_classifier import FORMAL, INVALID


def _session() -> Session:
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    return Session(engine)


def _store(session: Session, ticket_id: str, text: str) -> None:
    now = datetime.now(timezone.utc)
    session.add(
        RfpTicket(
            ticket_id=ticket_id,
            status="analyzing",
            raw_pdf_path=f"data/raw/{ticket_id}.pdf",
            original_filename=f"{ticket_id}.pdf",
            created_at=now,
            updated_at=now,
        )
    )
    session.commit()
    redacted, contains_phi = redact_phi(text)
    state = run_intake(redacted, contains_phi)
    repository.replace_analysis(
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


def test_completed_ticket_stores_key_aspects_and_a_part_2_handoff() -> None:
    session = _session()
    _store(session, "formal-ticket", FORMAL)
    payload = repository.ticket_payload(session, "formal-ticket")
    assert payload is not None
    assert payload["status"] == "intake_complete"
    assert payload["handoff_ready"] is True
    assert payload["handoff"]["ticket_id"] == "formal-ticket"
    assert payload["metadata"]["client_name"] == "Meridian Manufacturing, Inc."
    assert payload["metadata"]["currency"] == "USD"
    assert payload["metadata"]["processing_cost_band"] in {"low", "medium", "high"}
    assert {row["department_id"] for row in payload["sections"]} == {"revenue", "clinical", "compliance"}
    stored = session.get(DepartmentSection, payload and 1)
    assert stored is not None
    assert session.get(RfpMetadata, 1) is not None


def test_discarded_ticket_does_not_change_another_ticket() -> None:
    session = _session()
    _store(session, "keep", FORMAL)
    _store(session, "drop", INVALID)
    kept = repository.ticket_payload(session, "keep")
    dropped = repository.ticket_payload(session, "drop")
    assert kept is not None and dropped is not None
    assert kept["status"] == "intake_complete"
    assert dropped["status"] == "discarded"
    assert dropped["sections"] == []
    assert dropped["handoff_ready"] is False
    assert kept["handoff"]["ticket_id"] == "keep"


def test_failed_job_stays_analyzing() -> None:
    session = _session()
    now = datetime.now(timezone.utc)
    session.add(
        RfpTicket(
            ticket_id="crashed",
            status="analyzing",
            raw_pdf_path="data/raw/crashed.pdf",
            original_filename="crashed.pdf",
            created_at=now,
            updated_at=now,
        )
    )
    session.commit()
    repository.mark_failed(session, "crashed")
    session.commit()
    payload = repository.ticket_payload(session, "crashed")
    assert payload is not None
    assert payload["status"] == "analyzing"
    assert payload["handoff_ready"] is False
    assert payload["error_message"]
