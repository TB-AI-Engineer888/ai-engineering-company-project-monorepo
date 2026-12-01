"""Per-department extracts and key aspects. Figures come only from the text."""

from __future__ import annotations

import re

from data.pipelines.rfp_intake.departments import DEPARTMENTS

_LINE_WORDS: dict[str, tuple[str, ...]] = {
    "revenue": (
        "budget",
        "pric",
        "payment",
        "fee",
        "contract",
        "cost",
        "invoice",
        "usd",
        "gbp",
        "£",
        "$",
    ),
    "clinical": (
        "clinic",
        "staff",
        "employee",
        "student",
        "on-site",
        "occupational",
        "wellness",
        "screening",
        "injury",
        "referral",
        "capacity",
        "chronic",
    ),
    "compliance": (
        "hipaa",
        "gdpr",
        "baa",
        "dpa",
        "business associate",
        "data processing",
        "privacy",
        "compliant",
        "data security",
    ),
}


def lines_of(text: str) -> list[str]:
    rows: list[str] = []
    for raw in text.splitlines():
        line = raw.strip().lstrip("•-*").strip()
        if line and line != "[removed]":
            rows.append(re.sub(r"\s+", " ", line))
    return rows


def _useful_line(line: str) -> bool:
    if len(line) >= 40:
        return True
    lowered = line.lower()
    if any(token in lowered for token in ("hipaa", "gdpr", "baa", "dpa", "usd", "gbp")):
        return True
    return any(character.isdigit() for character in line)


def department_extract(text: str, department_id: str) -> list[str]:
    words = _LINE_WORDS[department_id]
    chosen: list[str] = []
    for line in lines_of(text):
        if not _useful_line(line):
            continue
        if re.match(r"(?i)^(best|regards|sincerely|hello|hi there|head of|dr\.|vp of)\b", line):
            continue
        lowered = line.lower()
        if any(word in lowered for word in words) and line not in chosen:
            chosen.append(line)
    return chosen[:8]


def _aspects_from_lines(extract: list[str]) -> list[str]:
    aspects: list[str] = []
    for line in extract:
        if "[removed]" in line.lower():
            continue
        if line not in aspects:
            aspects.append(line)
    return aspects[:6]


def analyze_department(
    department_id: str,
    metadata: dict[str, object],
    extract: list[str],
    contains_phi: bool,
) -> dict[str, object]:
    profile = DEPARTMENTS[department_id]
    aspects = _aspects_from_lines(extract)
    questions: list[str] = []
    population = metadata.get("covered_population")
    budget = metadata.get("budget_range")
    country = metadata.get("client_country")
    currency = metadata.get("currency")
    contact = metadata.get("client_contact")

    if department_id == "revenue":
        if currency:
            aspects.insert(0, f"Quote in {currency}.")
        if not budget:
            questions.append("Budget or payment structure is not stated.")
        if isinstance(contact, str) and contact and contact not in " ".join(aspects):
            aspects.append(f"Client contact named in the request: {contact}.")
    elif department_id == "clinical":
        if isinstance(population, str) and population:
            stated = f"Covered population stated in the request: {population}."
            if stated not in aspects:
                aspects.insert(0, stated)
        else:
            questions.append("Covered population is not stated.")
    elif department_id == "compliance":
        if country == "US":
            aspects.insert(0, "US client. A Business Associate Agreement under HIPAA is required.")
        elif country == "UK":
            aspects.insert(0, "UK client. A Data Processing Agreement referencing UK GDPR is required.")
        else:
            questions.append("Client country is not stated, so the BAA or DPA choice is open.")
        if contains_phi:
            aspects.append(
                "Patient identifiers were removed from this intake. "
                "Claire Whitfield has to review the request before any section is drafted."
            )

    if not aspects and not questions:
        questions.append("The request does not state a figure this department can confirm.")

    return {
        "department_id": department_id,
        "department": profile["department"],
        "contact_name": profile["contact_name"],
        "contact_role": profile["contact_role"],
        "key_aspects": aspects,
        "open_questions": questions,
        "contains_phi": bool(contains_phi and department_id == "compliance"),
    }
