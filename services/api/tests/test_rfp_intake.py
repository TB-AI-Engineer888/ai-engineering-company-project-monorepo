"""Upload one PDF per ticket and keep a failed ticket on analyzing."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("TINYDB_PATH", str(Path(tempfile.mkdtemp()) / "tinydb.json"))
os.environ.setdefault("SECRET_KEY", "test-signing-secret")
os.environ.setdefault("ACCESS_TOKEN_EXPIRE_MINUTES", "30")

from fastapi.testclient import TestClient
from sqlmodel import SQLModel, create_engine

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "services"))
sys.path.insert(0, str(ROOT / "services" / "api"))

import database  # noqa: E402
from main import app  # noqa: E402

client = TestClient(app)


def _pdf(text: str) -> bytes:
    commands = ["BT /F1 10 Tf 36 760 Td"]
    for index, line in enumerate(text.splitlines()):
        if index:
            commands.append("0 -14 Td")
        safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        commands.append(f"({safe}) Tj")
    commands.append("ET")
    stream = "\n".join(commands).encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


FORMAL = """
REQUEST FOR PROPOSAL (RFP)
Issuing Organization: Meridian Manufacturing, Inc.
Proposal Due Date: August 23, 2026
Meridian Manufacturing operates an 800-employee manufacturing facility in Austin, Texas.
We are seeking a healthcare partner to provide on-site occupational health services and a corporate wellness program.
Vendor must be able to execute a Business Associate Agreement (BAA) in compliance with HIPAA.
"""

VENDOR = """
Subject: Modernize your EHR with MedFlow
Our unified EHR platform could replace your legacy systems.
Would you be open to a quick call to discuss?
"""

PHI = FORMAL + "\nPatient name: SAMPLESUBJECT\nDiagnosis: SAMPLECONDITION\nMRN: ABC12345\n"


def _auth() -> dict[str, str]:
    email = "rfp-intake@healthcore.test"
    client.post("/users", json={"email": email, "password": "correct-horse", "name": "RFP"})
    response = client.post("/auth/login", json={"email": email, "password": "correct-horse"})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _use_sqlite(tmp_path: Path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'rfp.db'}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)
    previous = database._engine
    database._engine = engine
    return previous


def test_upload_is_async_and_a_reject_does_not_stop_another_ticket(tmp_path: Path) -> None:
    previous = _use_sqlite(tmp_path)
    headers = _auth()
    try:
        accepted = client.post(
            "/api/rfp/tickets",
            files={"file": ("request.pdf", _pdf(FORMAL), "application/pdf")},
            headers=headers,
        )
        assert accepted.status_code == 202
        assert accepted.json()["status"] == "analyzing"
        ticket_id = accepted.json()["ticket_id"]
        finished = client.get(f"/api/rfp/tickets/{ticket_id}", headers=headers)
        assert finished.status_code == 200
        body = finished.json()
        assert body["status"] == "intake_complete"
        assert body["handoff_ready"] is True
        assert body["metadata"]["client_name"] == "Meridian Manufacturing, Inc."
        assert body["metadata"]["currency"] == "USD"
        assert {row["contact_name"] for row in body["sections"]} == {
            "Tom Callahan",
            "Dr. Marcus Reid",
            "Claire Whitfield",
        }
        assert "raw_pdf_path" not in body

        rejected = client.post(
            "/api/rfp/tickets",
            files={"file": ("pitch.pdf", _pdf(VENDOR), "application/pdf")},
            headers=headers,
        )
        assert rejected.status_code == 202
        dropped = client.get(f"/api/rfp/tickets/{rejected.json()['ticket_id']}", headers=headers).json()
        assert dropped["status"] == "discarded"
        assert dropped["sections"] == []
        still = client.get(f"/api/rfp/tickets/{ticket_id}", headers=headers).json()
        assert still["status"] == "intake_complete"
    finally:
        database._engine = previous


def test_phi_values_are_absent_from_the_ticket(tmp_path: Path) -> None:
    previous = _use_sqlite(tmp_path)
    headers = _auth()
    try:
        created = client.post(
            "/api/rfp/tickets",
            files={"file": ("Patient name SAMPLESUBJECT.pdf", _pdf(PHI), "application/pdf")},
            headers=headers,
        )
        assert created.status_code == 202
        payload = client.get(f"/api/rfp/tickets/{created.json()['ticket_id']}", headers=headers)
        text = payload.text
        assert "SAMPLESUBJECT" not in text
        assert "SAMPLECONDITION" not in text
        assert "ABC12345" not in text
        body = payload.json()
        assert body["original_filename"] == "upload.pdf"
        assert body["metadata"]["contains_phi"] is True
        assert body["status"] == "intake_complete"
    finally:
        database._engine = previous


def test_a_crash_stays_analyzing_without_document_text(tmp_path: Path, monkeypatch) -> None:
    previous = _use_sqlite(tmp_path)
    headers = _auth()

    def explode(_path: Path) -> str:
        raise RuntimeError("document text must not be logged")

    monkeypatch.setattr("data.pipelines.rfp_intake.runner.pdf_to_markdown", explode)
    try:
        created = client.post(
            "/api/rfp/tickets",
            files={"file": ("request.pdf", _pdf(FORMAL), "application/pdf")},
            headers=headers,
        )
        body = client.get(f"/api/rfp/tickets/{created.json()['ticket_id']}", headers=headers).json()
        assert body["status"] == "analyzing"
        assert body["handoff_ready"] is False
        assert "document text" not in (body["error_message"] or "")
        assert "reprocess" in (body["error_message"] or "")
    finally:
        database._engine = previous


def test_response_drafts_after_the_pdf_is_deleted_and_a_discarded_ticket_is_rejected(tmp_path: Path) -> None:
    previous = _use_sqlite(tmp_path)
    headers = _auth()
    created: list[str] = []
    try:
        accepted = client.post(
            "/api/rfp/tickets",
            files={"file": ("request.pdf", _pdf(FORMAL), "application/pdf")},
            headers=headers,
        )
        assert accepted.status_code == 202
        ticket_id = accepted.json()["ticket_id"]
        created.append(ticket_id)
        ready = client.get(f"/api/rfp/tickets/{ticket_id}", headers=headers).json()
        assert ready["status"] == "intake_complete"
        pdf_path = ROOT / "data" / "raw" / f"{ticket_id}.pdf"
        assert pdf_path.is_file()
        pdf_path.unlink()
        assert not pdf_path.exists()

        started = client.post(f"/api/rfp/tickets/{ticket_id}/response", headers=headers)
        assert started.status_code == 202
        assert started.json()["status"] == "drafting"
        finished = client.get(f"/api/rfp/tickets/{ticket_id}", headers=headers).json()
        assert finished["status"] == "under_evaluation"
        assert finished["handoff"]["ready_for_part_3"] is True
        assert finished["handoff"]["part_2"]["evaluation_outcome"] == "passed"
        assert len(finished["sections"]) == 3
        for section in finished["sections"]:
            assert section["draft_content"]
            assert section["evaluation"]["overall_pass"] is True
            assert isinstance(section["evaluation"]["readability"]["score"], float)

        rejected = client.post(
            "/api/rfp/tickets",
            files={"file": ("pitch.pdf", _pdf(VENDOR), "application/pdf")},
            headers=headers,
        )
        assert rejected.status_code == 202
        discarded_id = rejected.json()["ticket_id"]
        created.append(discarded_id)
        blocked = client.post(f"/api/rfp/tickets/{discarded_id}/response", headers=headers)
        assert blocked.status_code == 409
    finally:
        database._engine = previous
        for ticket_id in created:
            (ROOT / "data" / "raw" / f"{ticket_id}.pdf").unlink(missing_ok=True)


def test_non_pdf_is_rejected(tmp_path: Path) -> None:
    previous = _use_sqlite(tmp_path)
    headers = _auth()
    try:
        response = client.post(
            "/api/rfp/tickets",
            files={"file": ("notes.txt", b"not a pdf", "text/plain")},
            headers=headers,
        )
        assert response.status_code == 400
    finally:
        database._engine = previous
