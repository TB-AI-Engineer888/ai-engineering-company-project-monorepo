"""Upload and ticket routes. The graph lives under data/pipelines/rfp_intake."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlmodel import Session

_SERVICES = Path(__file__).resolve().parents[1]
_ROOT = _SERVICES.parent
for _path in (str(_ROOT), str(_SERVICES)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from data.pipelines.rfp_intake.phi import redact_phi
from data.pipelines.rfp_intake.repository import list_tickets, ticket_payload
from data.pipelines.rfp_intake.runner import process_ticket
from data.pipelines.rfp_approval.runner import start_approval, submit_decision
from data.pipelines.rfp_response.runner import draft_ticket
from database import get_db
from deps import get_current_user
from models import RfpTicket
from rfp_events import open_ticket_stream

class ApprovalDecision(BaseModel):
    decision: str
    note: str = ""


rfp_router = APIRouter(prefix="/api/rfp", tags=["rfp"])
_RAW_DIR = _ROOT / "data" / "raw"


def _safe_filename(name: str) -> str:
    cleaned = Path(name).name.strip() or "upload.pdf"
    redacted, found = redact_phi(cleaned)
    if found or "[removed]" in redacted.lower():
        return "upload.pdf"
    return cleaned[:180]


@rfp_router.post("/tickets", status_code=202)
async def create_rfp_ticket(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    _user: dict = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict[str, str]:
    filename = file.filename or "upload.pdf"
    if Path(filename).suffix.lower() != ".pdf":
        raise HTTPException(status_code=400, detail="Upload a PDF.")
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="The file is empty.")
    if not raw.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="The file is not a PDF.")

    ticket_id = uuid4().hex
    _RAW_DIR.mkdir(parents=True, exist_ok=True)
    relative = f"data/raw/{ticket_id}.pdf"
    (_ROOT / relative).write_bytes(raw)
    now = datetime.now(timezone.utc)
    session.add(
        RfpTicket(
            ticket_id=ticket_id,
            status="analyzing",
            raw_pdf_path=relative,
            original_filename=_safe_filename(filename),
            handoff_ready=False,
            created_at=now,
            updated_at=now,
        )
    )
    session.commit()
    background.add_task(process_ticket, ticket_id)
    return {"ticket_id": ticket_id, "status": "analyzing"}


@rfp_router.post("/tickets/{ticket_id}/response", status_code=202)
def start_rfp_response(
    ticket_id: str,
    background: BackgroundTasks,
    _user: dict = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict[str, str]:
    ticket = session.get(RfpTicket, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found.")
    if ticket.status != "intake_complete" or not ticket.handoff_ready:
        raise HTTPException(status_code=409, detail="Part 1 has not finished for this ticket.")
    ticket.status = "drafting"
    ticket.updated_at = datetime.now(timezone.utc)
    session.add(ticket)
    session.commit()
    background.add_task(draft_ticket, ticket_id)
    return {"ticket_id": ticket_id, "status": "drafting"}


@rfp_router.post("/tickets/{ticket_id}/approval")
def open_rfp_approval(
    ticket_id: str,
    _user: dict = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict:
    ticket = session.get(RfpTicket, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found.")
    if ticket.status not in {"under_evaluation", "needs_human_review"}:
        raise HTTPException(status_code=409, detail="Part 2 has not finished for this ticket.")
    start_approval(ticket_id)
    session.expire_all()
    payload = ticket_payload(session, ticket_id)
    if payload is None or payload["status"] != "waiting_for_approval":
        raise HTTPException(status_code=409, detail="Approval could not start.")
    return payload


@rfp_router.post("/tickets/{ticket_id}/approval/{department_id}")
def decide_rfp_approval(
    ticket_id: str,
    department_id: str,
    body: ApprovalDecision,
    _user: dict = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict:
    try:
        submit_decision(ticket_id, department_id, body.decision, body.note)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    session.expire_all()
    payload = ticket_payload(session, ticket_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Ticket not found.")
    return payload


@rfp_router.get("/tickets")
def get_rfp_tickets(
    _user: dict = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict[str, list[dict]]:
    return {"tickets": list_tickets(session)}


@rfp_router.get("/tickets/stream")
async def stream_rfp_tickets(
    request: Request,
    _user: dict = Depends(get_current_user),
):
    return open_ticket_stream(request)


@rfp_router.get("/tickets/{ticket_id}")
def get_rfp_ticket(
    ticket_id: str,
    _user: dict = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict:
    payload = ticket_payload(session, ticket_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Ticket not found.")
    return payload
