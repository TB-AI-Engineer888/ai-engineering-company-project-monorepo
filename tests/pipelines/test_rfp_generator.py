"""Department draft writers use the Part 1 handoff and do not invent figures."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data.pipelines.rfp_response.generators import draft_section

METADATA = {
    "client_name": "Meridian Manufacturing, Inc.",
    "client_country": "US",
    "program_type": "occupational health and corporate wellness",
    "covered_population": "800 employees",
    "currency": "USD",
    "budget_range": None,
    "contains_phi": False,
}


def test_revenue_generator_quotes_usd_and_does_not_invent_a_budget() -> None:
    draft = draft_section(
        "revenue",
        METADATA,
        {"department_id": "revenue", "key_aspects": ["Contract term: 12 months."], "open_questions": []},
    )
    assert "quoted in USD" in draft
    assert "not stated" in draft
    assert "$" not in draft
    assert "Tom Callahan" in draft
    assert "800" not in draft or "Contract term" in draft


def test_clinical_generator_keeps_the_stated_population() -> None:
    draft = draft_section(
        "clinical",
        METADATA,
        {"department_id": "clinical", "key_aspects": [], "open_questions": []},
    )
    assert "800 employees" in draft
    assert "Dr. Marcus Reid" in draft
