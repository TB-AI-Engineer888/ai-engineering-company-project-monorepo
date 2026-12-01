"""Run one RFP from intake through a simulated approval. No UI clicks."""

from __future__ import annotations

from data.pipelines.rfp_approval.document import render_final_document
from data.pipelines.rfp_approval.graph import branch_waiting, resume_branch, start_branch
from data.pipelines.rfp_intake.departments import DEPARTMENT_IDS, DEPARTMENTS
from data.pipelines.rfp_intake.graph import run_intake
from data.pipelines.rfp_intake.phi import redact_phi
from data.pipelines.rfp_response.loop import generate_and_evaluate

SAMPLE_RFP = """
REQUEST FOR PROPOSAL
Issuing Organization: Meridian Manufacturing, Inc.
Country: United States
We are seeking a healthcare partner for occupational health and corporate wellness.
Covered population: 800 employees.
The proposal is due August 23, 2026.
No budget is stated.
A Business Associate Agreement under HIPAA is required.
"""


def _initial(ticket_id: str, department_id: str, draft: str, evaluation: dict, metadata: dict, snapshots: dict) -> dict:
    return {
        "ticket_id": ticket_id,
        "department_id": department_id,
        "approver_name": DEPARTMENTS[department_id]["contact_name"],
        "draft": draft,
        "evaluation": evaluation,
        "metadata": metadata,
        "sections_snapshot": snapshots,
        "decision": "",
        "note": "",
        "iterations": 0,
        "approved": False,
        "conflicts": [],
        "status": "started",
        "trace": [],
    }


def simulate(ticket_id: str = "e2e-meridian", decisions: dict[str, str] | None = None, path=None) -> dict:
    """Intake, draft, then resume each department with an explicit decision."""
    redacted, found = redact_phi(SAMPLE_RFP)
    intake = run_intake(redacted, found)
    if intake["status"] != "intake_complete":
        raise RuntimeError("The sample did not finish intake.")
    handoff = dict(intake["handoff"])
    handoff["ticket_id"] = ticket_id
    handoff["contains_phi"] = found
    drafted = generate_and_evaluate(handoff)
    metadata = dict(handoff.get("metadata") or {})
    metadata["contains_phi"] = found
    snapshots = {}
    drafts = {}
    evaluations = {}
    for item in drafted["sections"]:
        department_id = item["department_id"]
        drafts[department_id] = item["draft_content"]
        evaluations[department_id] = item["evaluation"]
        snapshots[department_id] = {
            "draft": item["draft_content"],
            "contains_phi": bool(item["evaluation"].get("contains_phi")),
            "committed_capacity": None,
            "key_aspects": [],
            "approved": False,
        }
    chosen = decisions or {department_id: "approve" for department_id in DEPARTMENT_IDS}
    states = {}
    for department_id in DEPARTMENT_IDS:
        states[department_id] = start_branch(
            _initial(ticket_id, department_id, drafts[department_id], evaluations[department_id], metadata, snapshots),
            path,
        )
    waiting_after_start = {
        department_id: branch_waiting(ticket_id, department_id, path) for department_id in DEPARTMENT_IDS
    }
    for department_id in DEPARTMENT_IDS:
        states[department_id] = resume_branch(ticket_id, department_id, chosen[department_id], "", path)
        snapshots[department_id]["draft"] = states[department_id].get("draft") or drafts[department_id]
        snapshots[department_id]["approved"] = bool(states[department_id].get("approved"))
    document = render_final_document(metadata, snapshots)
    return {
        "intake_status": intake["status"],
        "draft_status": drafted["status"],
        "client_name": metadata.get("client_name"),
        "currency": metadata.get("currency"),
        "waiting_after_start": waiting_after_start,
        "states": states,
        "document": document,
    }
