"""Briefing §7. A named person or a fixed rule resolves each trigger."""

from __future__ import annotations

import copy
import re

from data.pipelines.rfp_intake.phi import redact_phi

_CAPACITY = re.compile(
    r"(?i)(?:committed|staff|clinic)\s+capacity\s*[:\-]?\s*(\d[\d,]*)"
)
_BAA = "This proposal includes a Business Associate Agreement under HIPAA."
_DPA = "This proposal includes a Data Processing Agreement referencing UK GDPR."


def _number(text: object) -> int | None:
    if isinstance(text, int):
        return text
    if not isinstance(text, str):
        return None
    match = re.search(r"\d[\d,]*", text)
    if match is None:
        return None
    return int(match.group(0).replace(",", ""))


def _rules(section: dict) -> set[str]:
    evaluation = section.get("evaluation") or {}
    compliance = evaluation.get("compliance") if isinstance(evaluation, dict) else None
    raw = []
    if isinstance(compliance, dict):
        raw = compliance.get("rule_ids") or []
    elif section.get("rule_ids"):
        raw = section.get("rule_ids") or []
    return {str(item) for item in raw}


def _drop_rules(section: dict, rule_ids: set[str]) -> None:
    evaluation = section.get("evaluation")
    if not isinstance(evaluation, dict):
        return
    evaluation = copy.deepcopy(evaluation)
    evaluation["contains_phi"] = False
    compliance = evaluation.get("compliance")
    if isinstance(compliance, dict):
        compliance["rule_ids"] = [item for item in compliance.get("rule_ids") or [] if item not in rule_ids]
        if not compliance["rule_ids"]:
            compliance["pass"] = True
    section["evaluation"] = evaluation


def _capacity(section: dict) -> int | None:
    stated = section.get("committed_capacity")
    if isinstance(stated, int):
        return stated
    if isinstance(stated, str) and stated.replace(",", "").isdigit():
        return int(stated.replace(",", ""))
    evaluation = section.get("evaluation") or {}
    if isinstance(evaluation, dict) and isinstance(evaluation.get("committed_capacity"), int):
        return evaluation["committed_capacity"]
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


def _has_dpa_name(draft: str) -> bool:
    lowered = draft.lower()
    return "data processing agreement" in lowered or bool(re.search(r"\bdpa\b", lowered))


def _has_uk_gdpr(draft: str) -> bool:
    return "uk gdpr" in draft.lower()


def _sentences(draft: str) -> list[str]:
    parts = re.split(r"(?<=[.])\s+", draft.strip())
    return [part for part in parts if part]


def _without(draft: str, reject) -> str:
    kept = [sentence for sentence in _sentences(draft) if not reject(sentence)]
    return " ".join(kept).strip()


def _ensure(draft: str, sentence: str) -> str:
    if sentence.lower() in draft.lower():
        return draft
    text = draft.strip()
    if text and not text.endswith("."):
        text += "."
    return f"{text} {sentence}".strip()


def _correct_clause(country: str, draft: str) -> str:
    if country == "US":
        cleaned = _without(
            draft,
            lambda sentence: _has_dpa_name(sentence) or _has_uk_gdpr(sentence),
        )
        return _ensure(cleaned, _BAA)
    if country == "UK":
        cleaned = _without(draft, _has_baa)
        return _ensure(cleaned, _DPA)
    return draft


def _clause_problem(country: object, draft: str, rules: set[str]) -> bool:
    if country == "US":
        missing = (not _has_baa(draft)) or ("baa-us" in rules)
        wrong = _has_dpa_name(draft) or _has_uk_gdpr(draft)
        return missing or wrong
    if country == "UK":
        missing = (not (_has_dpa_name(draft) and _has_uk_gdpr(draft))) or ("dpa-uk" in rules)
        wrong = _has_baa(draft)
        return missing or wrong
    return False


def _phi_problem(section: dict) -> bool:
    evaluation = section.get("evaluation") if isinstance(section.get("evaluation"), dict) else {}
    if section.get("contains_phi") or evaluation.get("contains_phi"):
        return True
    if "no-patient-identifiers" in _rules(section):
        return True
    _, found = redact_phi(str(section.get("draft") or ""))
    return found


def _conflict(trigger_id: str, department_id: str, arbiter: str) -> dict:
    return {
        "trigger_id": trigger_id,
        "department_id": department_id,
        "arbiter": arbiter,
        "resolution": "request_changes",
    }


def find_conflicts(metadata: dict, sections: dict[str, dict]) -> list[dict]:
    """Read-only check. The final document calls this and must get an empty list."""
    conflicts: list[dict] = []
    phi_departments = [department_id for department_id, section in sections.items() if _phi_problem(section)]
    if phi_departments and "compliance" in sections and "compliance" not in phi_departments:
        phi_departments.append("compliance")
    for department_id in phi_departments:
        conflicts.append(_conflict("phi-detected", department_id, "Claire Whitfield"))
    country = metadata.get("client_country")
    clause_departments = [
        department_id
        for department_id, section in sections.items()
        if _clause_problem(country, str(section.get("draft") or ""), _rules(section))
    ]
    if clause_departments and "compliance" in sections and "compliance" not in clause_departments:
        clause_departments.append("compliance")
    for department_id in clause_departments:
        conflicts.append(_conflict("baa-dpa-mismatch", department_id, "Claire Whitfield"))
    if phi_departments:
        return conflicts
    compliance = sections.get("compliance") or {}
    if not compliance.get("approved"):
        return conflicts
    population = _number(metadata.get("covered_population"))
    capacity = _capacity(sections.get("clinical") or {})
    if population is not None and capacity is not None and capacity < population:
        for department_id in ("revenue", "clinical"):
            if department_id in sections:
                conflicts.append(_conflict("capacity-vs-population", department_id, "Tom Callahan"))
    return conflicts


def _rewrite_population(draft: str, previous: str, reduced: str) -> str:
    updated = draft.replace(previous, reduced) if previous and previous in draft else draft
    sentence = (
        f"Covered population is reduced to {reduced} because committed clinic capacity "
        "cannot cover the requested volume."
    )
    return _ensure(updated, sentence)


def resolve_conflicts(
    metadata: dict,
    sections: dict[str, dict],
    approving: str | None = None,
) -> tuple[dict, dict, list[dict]]:
    """Apply the fixed resolution, then return the conflicts that send sections back."""
    metadata = copy.deepcopy(metadata)
    sections = copy.deepcopy(sections)
    conflicts: list[dict] = []

    phi_departments: list[str] = []
    for department_id, section in sections.items():
        if not _phi_problem(section):
            continue
        draft, _found = redact_phi(str(section.get("draft") or ""))
        section["draft"] = draft
        section["contains_phi"] = False
        _drop_rules(section, {"no-patient-identifiers"})
        phi_departments.append(department_id)
    if phi_departments and "compliance" in sections and "compliance" not in phi_departments:
        phi_departments.append("compliance")
    for department_id in phi_departments:
        conflicts.append(_conflict("phi-detected", department_id, "Claire Whitfield"))

    country = metadata.get("client_country")
    clause_departments: list[str] = []
    for department_id, section in sections.items():
        draft = str(section.get("draft") or "")
        if not _clause_problem(country, draft, _rules(section)):
            continue
        section["draft"] = _correct_clause(str(country), draft)
        _drop_rules(section, {"baa-us", "dpa-uk"})
        clause_departments.append(department_id)
    if clause_departments and "compliance" in sections and "compliance" not in clause_departments:
        clause_departments.append("compliance")
    for department_id in clause_departments:
        conflicts.append(_conflict("baa-dpa-mismatch", department_id, "Claire Whitfield"))

    blocked = {item["department_id"] for item in conflicts}
    if approving and approving in sections and approving not in blocked:
        sections[approving]["approved"] = True

    if not phi_departments and (sections.get("compliance") or {}).get("approved"):
        population = _number(metadata.get("covered_population"))
        capacity = _capacity(sections.get("clinical") or {})
        if population is not None and capacity is not None and capacity < population:
            previous = str(metadata.get("covered_population") or "")
            reduced = f"{capacity} employees"
            metadata["covered_population"] = reduced
            for department_id in ("revenue", "clinical"):
                section = sections.get(department_id)
                if section is None:
                    continue
                section["draft"] = _rewrite_population(str(section.get("draft") or ""), previous, reduced)
                section["approved"] = False
                conflicts.append(_conflict("capacity-vs-population", department_id, "Tom Callahan"))
    return metadata, sections, conflicts


def resolution_note(conflicts: list[dict], metadata: dict) -> str:
    if not conflicts:
        return ""
    parts: list[str] = []
    seen: set[str] = set()
    for item in conflicts:
        trigger_id = item["trigger_id"]
        if trigger_id in seen:
            continue
        seen.add(trigger_id)
        departments: list[str] = []
        for other in conflicts:
            if other["trigger_id"] == trigger_id and other["department_id"] not in departments:
                departments.append(other["department_id"])
        sentence = (
            f"{trigger_id} is resolved by {item['arbiter']}: "
            f"request_changes for {', '.join(departments)}."
        )
        if trigger_id == "phi-detected":
            sentence += " Identifiers were removed."
        elif trigger_id == "capacity-vs-population":
            sentence += f" Covered population is reduced to {metadata.get('covered_population')}."
        parts.append(sentence)
    return " ".join(parts)
