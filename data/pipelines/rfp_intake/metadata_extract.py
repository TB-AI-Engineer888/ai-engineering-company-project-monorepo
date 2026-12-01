"""Pull the briefing fields from Markdown. Missing figures stay empty."""

from __future__ import annotations

import re

from data.pipelines.rfp_intake.departments import DEPARTMENT_IDS, unknown_departments


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip(" \t:-")


def _search(text: str, pattern: str) -> str | None:
    match = re.search(pattern, text, flags=re.IGNORECASE)
    if not match:
        return None
    value = _clean(match.group(1))
    if not value or value == "[removed]":
        return None
    return value


def _country(text: str) -> str | None:
    lowered = text.lower()
    uk_at = lowered.find("united kingdom")
    if uk_at < 0:
        uk_at = lowered.find("uk gdpr")
    us_markers = ("austin", "texas", "florida", "georgia", "hipaa", "united states")
    us_at = min((lowered.find(marker) for marker in us_markers if marker in lowered), default=-1)
    if uk_at >= 0 and (us_at < 0 or uk_at < us_at):
        return "UK"
    if us_at >= 0:
        return "US"
    return None


def _program(text: str) -> str | None:
    lowered = text.lower()
    parts: list[str] = []
    if "occupational health" in lowered:
        parts.append("occupational health")
    if "wellness" in lowered:
        parts.append("corporate wellness")
    if "referral" in lowered:
        parts.append("referral network")
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return " and ".join(parts)


def _population(text: str) -> str | None:
    around_students = re.search(
        r"\b(around\s+[\d,]+\s+students)\b",
        text,
        flags=re.IGNORECASE,
    )
    if around_students:
        return _clean(around_students.group(1))
    students_then_count = re.search(
        r"\bstudents?\s*\(\s*(around\s+[\d,]+)",
        text,
        flags=re.IGNORECASE,
    )
    if students_then_count:
        return _clean(f"{students_then_count.group(1)} students")
    students = re.search(r"\b([\d,]+\s+students)\b", text, flags=re.IGNORECASE)
    if students:
        return _clean(students.group(1))
    employees = re.search(
        r"\b([\d,]+)\s*-?\s*employees?\b",
        text,
        flags=re.IGNORECASE,
    )
    if employees:
        count = employees.group(1).replace(",", "")
        return f"{int(count)} employees"
    return None


def _deadline(text: str) -> str | None:
    labelled = _search(text, r"proposal due date:\s*([A-Za-z]+\s+\d{1,2},\s+\d{4})")
    if labelled:
        return labelled
    proposals_due = _search(text, r"proposals due\s*([A-Za-z]+\s+\d{1,2},\s+\d{4})")
    if proposals_due:
        return proposals_due
    around = _search(text, r"(around\s+[A-Za-z]+\s+\d{1,2}(?:st|nd|rd|th)?)")
    if around:
        return around
    return None


def _budget(text: str) -> str | None:
    labelled = _search(text, r"\bbudget(?:\s+range)?\s*[:\-]\s*([^\n]+)")
    if labelled:
        return labelled
    money = re.search(r"(?:USD|GBP|£|\$)\s*[\d,]+(?:\.\d+)?(?:\s*(?:-|to)\s*(?:USD|GBP|£|\$)?\s*[\d,]+)?", text)
    if money:
        return _clean(money.group(0))
    return None


def _client_name(text: str) -> str | None:
    issuing = _search(text, r"issuing organization:\s*([^\n]+)")
    if issuing:
        return issuing.rstrip(",")
    behalf = _search(text, r"on behalf of\s+([A-Z][A-Za-z0-9&.,' -]+?)(?:'s|\s+student|\s+we\b)")
    if behalf:
        return behalf.rstrip(",")
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    org = re.match(r"([A-Z][A-Za-z0-9&.' -]+?)(?:\s+[—-]\s+|\s*$)", first)
    if org and "request for proposal" not in org.group(1).lower():
        return _clean(org.group(1))
    return None


def _client_contact(text: str) -> str | None:
    block = re.search(
        r"(?is)(?:^|\n)\s*\d*\.?\s*contact\s*\n+([^\n]+)\n+([^\n]+)",
        text,
    )
    if block:
        return _clean(f"{block.group(1)}, {block.group(2)}")
    signoff = re.search(
        r"(?im)^(?:best|regards|sincerely),?\s*\n+([A-Z][^\n]+)\n+([^\n]+)",
        text,
    )
    if signoff:
        return _clean(f"{signoff.group(1)}, {signoff.group(2)}")
    return None


def extract_metadata(text: str, *, is_rfp: bool) -> dict[str, object]:
    country = _country(text)
    currency = {"US": "USD", "UK": "GBP"}.get(country or "", None)
    departments = list(DEPARTMENT_IDS) if is_rfp else []
    return {
        "client_name": _client_name(text),
        "client_country": country,
        "program_type": _program(text),
        "covered_population": _population(text),
        "deadline": _deadline(text),
        "budget_range": _budget(text),
        "departments_needed": departments,
        "currency": currency,
        "client_contact": _client_contact(text),
        "unrecognized_departments": unknown_departments(text),
    }
