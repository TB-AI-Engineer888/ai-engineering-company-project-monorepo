"""Briefing conflict triggers. A named person or a fixed rule resolves them."""

from __future__ import annotations

import re

from data.pipelines.rfp_intake.phi import redact_phi

_CAPACITY = re.compile(r"(?i)committed capacity\s*[:\-]?\s*(\d[\d,]*)")


def _number(text: object) -> int | None:
    if isinstance(text, int):
        return text
    if not isinstance(text, str):
        return None
    match = re.search(r"\d[\d,]*", text)
    if match is None:
        return None
    return int(match.group(0).replace(",", ""))


def _capacity(section: dict) -> int | None:
    stated = section.get("committed_capacity")
    if isinstance(stated, int):
        return stated
    if isinstance(stated, str) and stated.replace(",", "").isdigit():
        return int(stated.replace(",", ""))
    blob = " ".join(
        [str(section.get("draft") or "")]
        + [str(item) for item in section.get("key_aspects") or []]
    )
    match = _CAPACITY.search(blob)
    if match is None:
        return None
    return int(match.group(1).replace(",", ""))


def _has_baa(draft: str) -> bool:
    lowered = draft.lower()
    return "business associate agreement" in lowered or bool(re.search(r"\bbaa\b", lowered))


def _has_dpa(draft: str) -> bool:
    lowered = draft.lower()
    has_name = "data processing agreement" in lowered or bool(re.search(r"\bdpa\b", lowered))
    return has_name and "uk gdpr" in lowered


def _draft_has_phi(draft: str) -> bool:
    _, found = redact_phi(draft)
    return found


def detect_conflicts(metadata: dict, sections: dict[str, dict]) -> list[dict]:
    """Return structured conflicts. Agents do not vote on these."""
    conflicts: list[dict] = []
    phi_departments: list[str] = []
    for department_id, section in sections.items():
        if section.get("contains_phi") or _draft_has_phi(str(section.get("draft") or "")):
            phi_departments.append(str(department_id))
    if metadata.get("contains_phi") and "compliance" not in phi_departments:
        phi_departments.append("compliance")
    for department_id in phi_departments:
        conflicts.append(
            {
                "trigger_id": "phi-detected",
                "department_id": department_id,
                "arbiter": "Claire Whitfield",
                "resolution": "request_changes",
            }
        )
    country = metadata.get("client_country")
    for department_id, section in sections.items():
        draft = str(section.get("draft") or "")
        if country == "US" and not _has_baa(draft):
            conflicts.append(
                {
                    "trigger_id": "baa-dpa-mismatch",
                    "department_id": department_id,
                    "arbiter": "Claire Whitfield",
                    "resolution": "request_changes",
                }
            )
        if country == "UK" and not _has_dpa(draft):
            conflicts.append(
                {
                    "trigger_id": "baa-dpa-mismatch",
                    "department_id": department_id,
                    "arbiter": "Claire Whitfield",
                    "resolution": "request_changes",
                }
            )
    phi_open = any(item["trigger_id"] == "phi-detected" for item in conflicts)
    population = _number(metadata.get("covered_population"))
    capacity = _capacity(sections.get("clinical") or {})
    if population is not None and capacity is not None and capacity < population and not phi_open:
        for department_id in ("revenue", "clinical"):
            if department_id in sections:
                conflicts.append(
                    {
                        "trigger_id": "capacity-vs-population",
                        "department_id": department_id,
                        "arbiter": "Tom Callahan",
                        "resolution": "request_changes",
                    }
                )
    return conflicts


def conflicts_for(department_id: str, metadata: dict, sections: dict[str, dict]) -> list[dict]:
    return [item for item in detect_conflicts(metadata, sections) if item["department_id"] == department_id]
