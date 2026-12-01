"""Evaluator checks, including a briefing rule that fails a US draft with no BAA."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data.pipelines.rfp_response.evaluators import evaluate_compliance, evaluate_section
from data.pipelines.rfp_response.generators import draft_section
from data.pipelines.rfp_response.loop import generate_and_evaluate

US = {
    "client_name": "Meridian Manufacturing, Inc.",
    "client_country": "US",
    "program_type": "occupational health and corporate wellness",
    "covered_population": "800 employees",
    "currency": "USD",
    "budget_range": None,
}

STREAMS = [
    {"department_id": "revenue", "key_aspects": ["Contract term: 12 months."], "open_questions": ["Budget is not stated."]},
    {"department_id": "clinical", "key_aspects": [], "open_questions": []},
    {"department_id": "compliance", "key_aspects": [], "open_questions": []},
]


def test_us_draft_without_a_baa_fails_compliance() -> None:
    draft = (
        "Revenue Cycle section for Meridian Manufacturing, Inc. "
        "This proposal is quoted in USD. Budget or payment amount is not stated in the request. "
        "The clinics will staff the occupational health programme for 800 employees across the year. "
        "No patient identifiers are included in this section."
    )
    result = evaluate_compliance(draft, US)
    assert result["pass"] is False
    assert "baa-us" in result["rule_ids"]


def test_a_generated_section_can_pass_evaluation() -> None:
    draft = draft_section("compliance", US, STREAMS[2])
    result = evaluate_section(draft, US, STREAMS[2])
    assert result["overall_pass"] is True
    assert result["compliance"]["pass"] is True
    assert result["readability"]["pass"] is True


def test_a_short_section_fails_and_the_limit_keeps_the_last_draft() -> None:
    def stuck(_department_id: str, _metadata: dict, _workstream: dict, _feedback: str) -> str:
        return "Too short."

    outcome = generate_and_evaluate(
        {"ticket_id": "t1", "rfp_id": "HCR-TEST", "metadata": US, "workstreams": STREAMS, "contains_phi": False},
        generate=stuck,
    )
    assert outcome["status"] == "needs_human_review"
    assert len(outcome["sections"]) == 3
    assert all(item["draft_content"] == "Too short." for item in outcome["sections"])
    assert all(item["needs_human_review"] for item in outcome["sections"])
    assert all(item["iterations"] == 3 for item in outcome["sections"])
    assert "100" in outcome["sections"][0]["evaluation"]["feedback_for_generator"]
    assert outcome["part_3_handoff"]["ready_for_part_3"] is True


def test_one_failing_department_does_not_drop_the_others() -> None:
    def selective(department_id: str, metadata: dict, workstream: dict, feedback: str) -> str:
        if department_id == "revenue":
            return "Too short."
        return draft_section(department_id, metadata, workstream, feedback)

    outcome = generate_and_evaluate(
        {"ticket_id": "t2", "rfp_id": "HCR-TEST", "metadata": US, "workstreams": STREAMS, "contains_phi": False},
        generate=selective,
    )
    by_id = {item["department_id"]: item for item in outcome["sections"]}
    assert by_id["revenue"]["needs_human_review"] is True
    assert by_id["clinical"]["evaluation"]["overall_pass"] is True
    assert by_id["compliance"]["evaluation"]["overall_pass"] is True
    assert outcome["part_3_handoff"]["needs_human_review"] == ["revenue"]
