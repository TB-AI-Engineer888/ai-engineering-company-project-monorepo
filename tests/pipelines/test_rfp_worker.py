"""Worker checks: cited figures only, and one department agent."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data.pipelines.rfp_intake.graph import run_intake
from data.pipelines.rfp_intake.phi import redact_phi
from data.pipelines.rfp_intake.synthesizer import find_conflicts
from data.pipelines.rfp_intake.workers import analyze_department
from tests.pipelines.test_rfp_classifier import FORMAL, INFORMAL, INVALID


def test_clinical_worker_does_not_invent_a_headcount() -> None:
    result = analyze_department(
        "clinical",
        {"covered_population": None, "client_country": "US", "currency": "USD", "budget_range": None},
        ["On-site occupational health clinic staffed 3 days/week"],
        False,
    )
    blob = json.dumps(result)
    assert "800" not in blob
    assert "Covered population is not stated." in result["open_questions"]


def test_clinical_worker_keeps_a_stated_population() -> None:
    result = analyze_department(
        "clinical",
        {
            "covered_population": "800 employees",
            "client_country": "US",
            "currency": "USD",
            "budget_range": None,
            "client_contact": None,
        },
        ["Annual wellness screenings for all 800 employees"],
        False,
    )
    assert any("800 employees" in str(aspect) for aspect in result["key_aspects"])
    assert result["contact_name"] == "Dr. Marcus Reid"


def test_unknown_department_is_not_assigned_a_worker() -> None:
    text = FORMAL + "\nPlease also send this to the Marketing department.\n"
    state = run_intake(*redact_phi(text))
    ids = [section["department_id"] for section in state["handoff"]["workstreams"]]
    assert ids == ["revenue", "clinical", "compliance"]
    assert "Marketing" in state["unrecognized_departments"]


def test_workers_do_not_receive_patient_identifiers() -> None:
    secret_name = "SAMPLE" + "SUBJECT"
    secret_condition = "SAMPLE" + "CONDITION"
    secret_mrn = "MRN: " + "ABC12345"
    text = (
        FORMAL
        + f"\nPatient name: {secret_name}\nDiagnosis: {secret_condition}\n{secret_mrn}\n"
    )
    redacted, found = redact_phi(text)
    assert found is True
    assert secret_name not in redacted
    assert secret_condition not in redacted
    state = run_intake(redacted, found)
    blob = json.dumps(state["handoff"])
    assert secret_name not in blob
    assert secret_condition not in blob
    assert "ABC12345" not in blob
    compliance = next(item for item in state["handoff"]["workstreams"] if item["department_id"] == "compliance")
    assert compliance["contains_phi"] is True


def test_contradictory_populations_are_not_resolved() -> None:
    conflicts = find_conflicts(
        [
            {
                "department": "Clinical Operations",
                "department_id": "clinical",
                "key_aspects": ["Covered population stated in the request: 800 employees."],
                "open_questions": [],
            },
            {
                "department": "Revenue Cycle",
                "department_id": "revenue",
                "key_aspects": ["Covered population stated in the request: 1200 employees."],
                "open_questions": [],
            },
        ]
    )
    assert conflicts
    assert "Neither figure is chosen." in conflicts[0]


def test_sample_documents_route_to_the_three_owners() -> None:
    formal = run_intake(*redact_phi(FORMAL))
    informal = run_intake(*redact_phi(INFORMAL))
    invalid = run_intake(*redact_phi(INVALID))
    assert formal["status"] == "intake_complete"
    assert informal["status"] == "intake_complete"
    assert invalid["status"] == "discarded"
    assert invalid["handoff"] == {}
    for state, country, population in (
        (formal, "US", "800 employees"),
        (informal, "UK", "around 3,000 students"),
    ):
        assert state["metadata"]["client_country"] == country
        assert state["metadata"]["covered_population"] == population
        contacts = {item["department_id"]: item["contact_name"] for item in state["handoff"]["workstreams"]}
        assert contacts == {
            "revenue": "Tom Callahan",
            "clinical": "Dr. Marcus Reid",
            "compliance": "Claire Whitfield",
        }
        assert state["handoff"]["ready_for_part_2"] is True
        assert state["handoff"]["part_2_starts_at"] == "drafting"
