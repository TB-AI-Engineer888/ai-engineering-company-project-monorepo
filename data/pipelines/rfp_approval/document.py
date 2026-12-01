"""Final proposal. It is built only after every required approval, and never with PHI."""

from __future__ import annotations

from data.pipelines.rfp_approval.conflicts import detect_conflicts
from data.pipelines.rfp_intake.departments import DEPARTMENTS
from data.pipelines.rfp_intake.phi import redact_phi

_ORDER = ("revenue", "clinical", "compliance")


def render_final_document(metadata: dict, sections: dict[str, dict]) -> str | None:
    if set(sections) != set(_ORDER):
        return None
    if any(not sections[department_id].get("approved") for department_id in _ORDER):
        return None
    if any(item["trigger_id"] == "phi-detected" for item in detect_conflicts(metadata, sections)):
        return None
    for section in sections.values():
        _, found = redact_phi(str(section.get("draft") or ""))
        if found or section.get("contains_phi"):
            return None
    client = metadata.get("client_name") or "Client"
    lines = [
        "HealthCore proposal",
        f"Client: {client}",
        f"Country: {metadata.get('client_country') or 'Not stated'}",
        f"Currency: {metadata.get('currency') or 'Not stated'}",
        f"Program: {metadata.get('program_type') or 'Not stated'}",
        f"Covered population: {metadata.get('covered_population') or 'Not stated'}",
        "",
    ]
    for department_id in _ORDER:
        profile = DEPARTMENTS[department_id]
        section = sections[department_id]
        lines.append(profile["department"])
        lines.append(f"Approved by {profile['contact_name']}")
        lines.append(str(section.get("draft") or "").strip())
        lines.append("")
    return "\n".join(lines).strip() + "\n"
