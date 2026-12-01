"""The ticket stays waiting until every department resumes, then the proposal is stored."""

from __future__ import annotations

import os
from pathlib import Path

from tests.test_rfp_intake import FORMAL, _auth, _pdf, _use_sqlite, client
import database


def test_one_department_can_approve_while_another_stays_interrupted(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("RFP_CHECKPOINT_PATH", str(tmp_path / "approval.sqlite"))
    os.environ["RFP_CHECKPOINT_PATH"] = str(tmp_path / "approval.sqlite")
    previous = _use_sqlite(tmp_path)
    headers = _auth()
    try:
        created = client.post(
            "/api/rfp/tickets",
            files={"file": ("request.pdf", _pdf(FORMAL), "application/pdf")},
            headers=headers,
        )
        ticket_id = created.json()["ticket_id"]
        finished = client.get(f"/api/rfp/tickets/{ticket_id}", headers=headers).json()
        assert finished["status"] == "intake_complete"
        drafted = client.post(f"/api/rfp/tickets/{ticket_id}/response", headers=headers)
        assert drafted.status_code == 202
        opened = client.post(f"/api/rfp/tickets/{ticket_id}/approval", headers=headers)
        assert opened.status_code == 200
        body = opened.json()
        assert body["status"] == "waiting_for_approval"
        assert {row["approval_status"] for row in body["sections"]} == {"interrupted"}
        assert body["traces"]
        assert all(item["agent"] and item["timestamp"] and "input" in item and "output" in item for item in body["traces"])

        clinical = client.post(
            f"/api/rfp/tickets/{ticket_id}/approval/clinical",
            headers=headers,
            json={"decision": "approve", "note": ""},
        )
        assert clinical.status_code == 200
        after = clinical.json()
        assert after["status"] == "waiting_for_approval"
        by_id = {row["department_id"]: row for row in after["sections"]}
        assert by_id["clinical"]["approval_status"] == "approved"
        assert by_id["clinical"]["approver"] == "Dr. Marcus Reid"
        assert by_id["revenue"]["approval_status"] == "interrupted"
        assert after["final_document"] is None

        rejected = client.post(
            f"/api/rfp/tickets/{ticket_id}/approval/revenue",
            headers=headers,
            json={"decision": "not-a-decision"},
        )
        assert rejected.status_code == 400
        still = client.get(f"/api/rfp/tickets/{ticket_id}", headers=headers).json()
        assert still["status"] == "waiting_for_approval"

        for department_id in ("revenue", "compliance"):
            response = client.post(
                f"/api/rfp/tickets/{ticket_id}/approval/{department_id}",
                headers=headers,
                json={"decision": "approve", "note": ""},
            )
            assert response.status_code == 200
        done = client.get(f"/api/rfp/tickets/{ticket_id}", headers=headers).json()
        assert done["status"] == "done"
        assert done["final_document"]["body"]
        assert "Tom Callahan" in done["final_document"]["body"]
        assert "Claire Whitfield" in done["final_document"]["body"]
        assert "Dr. Marcus Reid" in done["final_document"]["body"]
    finally:
        database._engine = previous
