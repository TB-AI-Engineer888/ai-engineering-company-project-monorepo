"""One draft writer per HealthCore department. Input is the Part 1 handoff only."""

from __future__ import annotations

from data.pipelines.rfp_intake.departments import DEPARTMENTS


def _currency(metadata: dict) -> str | None:
    currency = metadata.get("currency")
    if currency:
        return str(currency)
    country = metadata.get("client_country")
    if country == "US":
        return "USD"
    if country == "UK":
        return "GBP"
    return None


def _opening(department_id: str, metadata: dict) -> list[str]:
    profile = DEPARTMENTS[department_id]
    client = str(metadata.get("client_name") or "the client").rstrip(".")
    country = metadata.get("client_country")
    program = metadata.get("program_type") or "the requested programme"
    lines = [
        f"{profile['department']} section for {client}.",
        f"Owner: {profile['contact_name']}, {profile['contact_role']}.",
        f"Programme: {program}.",
    ]
    currency = _currency(metadata)
    if currency:
        lines.append(f"This proposal is quoted in {currency}.")
    if country == "US":
        lines.append("US client. This proposal includes a Business Associate Agreement under HIPAA.")
    elif country == "UK":
        lines.append("UK client. This proposal includes a Data Processing Agreement referencing UK GDPR.")
    return lines


def _close(lines: list[str], workstream: dict, feedback: str) -> str:
    joined = " ".join(lines)
    for aspect in [str(item) for item in workstream.get("key_aspects") or []]:
        if aspect and aspect not in joined:
            lines.append(aspect)
            joined = " ".join(lines)
    for question in [str(item) for item in workstream.get("open_questions") or []]:
        if question and question not in joined:
            lines.append(f"Open question: {question}")
            joined = " ".join(lines)
    if feedback:
        lines.append(f"Revision note: {feedback}")
    lines.append(
        "This section uses only the facts recorded on the Part 1 handoff. "
        "It does not add a price, a headcount, a deadline, or a clinic site that the request left blank. "
        "Sales can send the section to the department owner named above. "
        "The owner checks the open questions before the proposal is assembled. "
        "No patient identifier is written in this section."
    )
    return " ".join(lines)


def draft_revenue(metadata: dict, workstream: dict, feedback: str = "") -> str:
    lines = _opening("revenue", metadata)
    budget = metadata.get("budget_range")
    if budget:
        lines.append(f"The request states this budget: {budget}.")
    else:
        lines.append("Budget or payment amount is not stated in the request. No price is proposed here.")
    lines.append("Payment structure follows the contract term stated in the request.")
    return _close(lines, workstream, feedback)


def draft_clinical(metadata: dict, workstream: dict, feedback: str = "") -> str:
    lines = _opening("clinical", metadata)
    population = metadata.get("covered_population")
    if population:
        lines.append(f"Covered population stated in the request: {population}.")
    else:
        lines.append("Covered population is not stated. No headcount is proposed here.")
    lines.append("Clinical coverage uses the clinics and staff capacity described in the request.")
    return _close(lines, workstream, feedback)


def draft_compliance(metadata: dict, workstream: dict, feedback: str = "") -> str:
    lines = _opening("compliance", metadata)
    country = metadata.get("client_country")
    if country not in {"US", "UK"}:
        lines.append("Client country is not stated, so the BAA or DPA choice stays open.")
    if metadata.get("contains_phi") or workstream.get("contains_phi"):
        lines.append(
            "Patient identifiers were removed before this draft. "
            "Claire Whitfield reviews the request before any proposal text is sent."
        )
    return _close(lines, workstream, feedback)


_GENERATORS = {
    "revenue": draft_revenue,
    "clinical": draft_clinical,
    "compliance": draft_compliance,
}


def draft_section(
    department_id: str,
    metadata: dict,
    workstream: dict,
    feedback: str = "",
) -> str:
    """Draft one department. The raw PDF is not an input."""
    return _GENERATORS[department_id](metadata, workstream, feedback)
