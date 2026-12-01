"""HealthCore departments that take part in an institutional proposal."""

from __future__ import annotations

DEPARTMENTS: dict[str, dict[str, str]] = {
    "revenue": {
        "department_id": "revenue",
        "department": "Revenue Cycle",
        "contact_name": "Tom Callahan",
        "contact_role": "Revenue Cycle Director",
    },
    "clinical": {
        "department_id": "clinical",
        "department": "Clinical Operations",
        "contact_name": "Dr. Marcus Reid",
        "contact_role": "Clinical Operations",
    },
    "compliance": {
        "department_id": "compliance",
        "department": "Compliance and Data Governance",
        "contact_name": "Claire Whitfield",
        "contact_role": "Compliance and Data Governance",
    },
}

DEPARTMENT_IDS: tuple[str, ...] = ("revenue", "clinical", "compliance")

_UNKNOWN_DEPARTMENTS: tuple[tuple[str, str], ...] = (
    (r"\bmarketing department\b", "Marketing"),
    (r"\blegal department\b", "Legal"),
    (r"\bfinance department\b", "Finance"),
    (r"\bit department\b", "Information Technology"),
    (r"\bhuman resources department\b", "Human Resources"),
    (r"\bprocurement department\b", "Procurement"),
)


def unknown_departments(text: str) -> list[str]:
    import re

    found: list[str] = []
    for pattern, name in _UNKNOWN_DEPARTMENTS:
        if re.search(pattern, text, flags=re.IGNORECASE) and name not in found:
            found.append(name)
    return found
