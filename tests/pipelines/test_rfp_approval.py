"""Approval pauses one department, resumes there, and arbitrates from structured state."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data.pipelines.rfp_approval.document import render_final_document
from data.pipelines.rfp_approval.graph import (
    ITERATION_LIMIT,
    branch_waiting,
    resume_branch,
    start_branch,
    thread_id,
)
from data.pipelines.rfp_approval.simulate import simulate

US = {
    "client_name": "Meridian Manufacturing, Inc.",
    "client_country": "US",
    "currency": "USD",
    "program_type": "occupational health",
    "covered_population": "800 employees",
    "contains_phi": False,
}
DRAFT = (
    "This proposal is quoted in USD. "
    "This proposal includes a Business Associate Agreement under HIPAA."
)


def _state(ticket: str, department: str, draft: str = DRAFT, **section_extra) -> dict:
    clinical = {"draft": DRAFT, "contains_phi": False, "committed_capacity": None, "key_aspects": [], "approved": False}
    own = {"draft": draft, "contains_phi": False, "key_aspects": [], "approved": False, **section_extra}
    snapshots = {"revenue": dict(clinical), "clinical": dict(clinical), "compliance": dict(clinical)}
    snapshots[department] = own
    return {
        "ticket_id": ticket,
        "department_id": department,
        "approver_name": "Claire Whitfield" if department == "compliance" else "Tom Callahan",
        "draft": draft,
        "evaluation": {"overall_pass": True, "feedback_for_generator": "", "contains_phi": False},
        "metadata": US,
        "sections_snapshot": snapshots,
        "decision": "",
        "note": "",
        "iterations": 0,
        "approved": False,
        "conflicts": [],
        "status": "started",
        "trace": [],
    }


def test_interrupt_then_resume_from_the_same_point(tmp_path: Path) -> None:
    path = tmp_path / "approval.sqlite"
    start_branch(_state("ticket-a", "compliance"), path)
    assert branch_waiting("ticket-a", "compliance", path) is True
    assert thread_id("ticket-a", "compliance") == "rfp-ticket-a:compliance"
    state = resume_branch("ticket-a", "compliance", "approve", "", path)
    assert state["approved"] is True
    assert state["iterations"] == 0
    agents = [item["agent"] for item in state["trace"]]
    assert agents[0] == "prepare"
    assert "approval_gate" in agents
    assert "arbitrate" in agents
    assert all(item["timestamp"] and item["input"] and item["output"] for item in state["trace"])
    with_bad = resume_branch
    try:
        with_bad("ticket-a", "compliance", "approve", "", path)
    except RuntimeError:
        pass
    else:
        raise AssertionError("A finished branch must not restart.")


def test_request_changes_stops_at_the_iteration_limit(tmp_path: Path) -> None:
    path = tmp_path / "limit.sqlite"
    start_branch(_state("ticket-limit", "revenue"), path)
    state = {}
    for _ in range(ITERATION_LIMIT):
        state = resume_branch("ticket-limit", "revenue", "request_changes", "Shorten the payment sentence.", path)
    assert state["status"] == "iteration_limit"
    assert state["iterations"] == ITERATION_LIMIT
    assert state["approved"] is False
    assert branch_waiting("ticket-limit", "revenue", path) is False


def test_phi_approval_is_sent_back_by_claire_whitfield(tmp_path: Path) -> None:
    path = tmp_path / "phi.sqlite"
    draft = DRAFT + " Diagnosis: sample condition."
    start_branch(_state("ticket-phi", "compliance", draft, contains_phi=True), path)
    state = resume_branch("ticket-phi", "compliance", "approve", "", path)
    assert state["approved"] is False
    assert state["conflicts"][0]["trigger_id"] == "phi-detected"
    assert state["conflicts"][0]["arbiter"] == "Claire Whitfield"
    assert "sample condition" not in state["draft"]
    assert "sample condition" not in " ".join(item["input"] + item["output"] for item in state["trace"])
    state = resume_branch("ticket-phi", "compliance", "approve", "", path)
    assert state["approved"] is True


def test_wrong_clause_sends_compliance_back_with_claire(tmp_path: Path) -> None:
    path = tmp_path / "baa.sqlite"
    bad = "This proposal is quoted in USD. This proposal includes a Data Processing Agreement referencing UK GDPR."
    start_branch(_state("ticket-baa", "revenue", bad), path)
    state = resume_branch("ticket-baa", "revenue", "approve", "", path)
    assert state["approved"] is False
    triggers = {item["trigger_id"] for item in state["conflicts"]}
    departments = {item["department_id"] for item in state["conflicts"]}
    assert triggers == {"baa-dpa-mismatch"}
    assert "Claire Whitfield" in {item["arbiter"] for item in state["conflicts"]}
    assert {"revenue", "compliance"} <= departments
    assert "Business Associate Agreement" in state["draft"]
    assert "Data Processing Agreement" not in state["draft"]


def test_capacity_waits_for_compliance_then_tom_reduces_population(tmp_path: Path) -> None:
    path = tmp_path / "capacity.sqlite"
    early = _state("ticket-capacity", "revenue")
    early["sections_snapshot"]["clinical"]["committed_capacity"] = 100
    start_branch(early, path)
    state = resume_branch("ticket-capacity", "revenue", "approve", "", path)
    assert state["approved"] is True
    assert state["metadata"]["covered_population"] == "800 employees"

    path = tmp_path / "capacity-after.sqlite"
    later = _state("ticket-capacity-2", "compliance")
    later["sections_snapshot"]["clinical"]["committed_capacity"] = 100
    later["sections_snapshot"]["compliance"]["approved"] = False
    start_branch(later, path)
    state = resume_branch("ticket-capacity-2", "compliance", "approve", "", path)
    assert state["approved"] is True
    capacity = [item for item in state["conflicts"] if item["trigger_id"] == "capacity-vs-population"]
    assert {item["department_id"] for item in capacity} == {"revenue", "clinical"}
    assert {item["arbiter"] for item in capacity} == {"Tom Callahan"}
    assert state["metadata"]["covered_population"] == "100 employees"


def test_approving_clinical_leaves_revenue_interrupted(tmp_path: Path) -> None:
    path = tmp_path / "parallel.sqlite"
    start_branch(_state("ticket-parallel", "revenue"), path)
    start_branch(_state("ticket-parallel", "clinical"), path)
    resume_branch("ticket-parallel", "clinical", "approve", "", path)
    assert branch_waiting("ticket-parallel", "revenue", path) is True
    assert branch_waiting("ticket-parallel", "clinical", path) is False


def test_final_document_waits_for_every_approval() -> None:
    sections = {
        department: {"draft": DRAFT, "approved": True, "contains_phi": False}
        for department in ("revenue", "clinical", "compliance")
    }
    assert render_final_document(US, sections) is not None
    sections["clinical"]["approved"] = False
    assert render_final_document(US, sections) is None


def test_sample_rfp_runs_from_intake_through_the_final_document(tmp_path: Path) -> None:
    result = simulate("ticket-e2e", path=tmp_path / "e2e.sqlite")
    assert result["intake_status"] == "intake_complete"
    assert result["draft_status"] == "under_evaluation"
    assert result["waiting_after_start"] == {"revenue": True, "clinical": True, "compliance": True}
    assert result["document"] is not None
    assert "Tom Callahan" in result["document"]
    assert "Dr. Marcus Reid" in result["document"]
    assert "Claire Whitfield" in result["document"]
    assert "USD" in result["document"]
