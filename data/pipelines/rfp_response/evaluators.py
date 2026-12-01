"""Separate checks for readability, relevance, and HealthCore guideline compliance."""

from __future__ import annotations

import re

from data.pipelines.rfp_intake.readability_metrics import readability_metrics

_PHI = re.compile(r"(?i)\b(patient name|diagnosis\s*:|mrn\b|nhs number)\b")
_MONEY = re.compile(r"(?:USD|GBP|£|\$)\s*\d")
READABILITY_WORD_THRESHOLD = 100


def evaluate_readability(draft: str) -> dict:
    metrics = readability_metrics(draft)
    score = metrics.get("flesch_kincaid_grade")
    words = int(metrics.get("word_count") or 0)
    numeric = isinstance(score, float)
    passed = bool(numeric and words >= READABILITY_WORD_THRESHOLD)
    if passed:
        details = f"Flesch-Kincaid grade {score}, {words} words."
    else:
        details = (
            f"Readability threshold is {READABILITY_WORD_THRESHOLD} words "
            f"for a numeric Flesch-Kincaid grade. The section has {words} words."
        )
    return {"pass": passed, "score": score if numeric else None, "details": details}


def evaluate_relevance(draft: str, metadata: dict, department_id: str, key_aspects: list[str]) -> dict:
    missing: list[str] = []
    lowered = draft.lower()
    currency = metadata.get("currency")
    population = metadata.get("covered_population")
    budget = metadata.get("budget_range")
    if department_id == "revenue":
        if currency and str(currency).lower() not in lowered:
            missing.append(f"Quote the proposal in {currency}.")
        if not budget and "not stated" not in lowered:
            missing.append("Say that the budget is not stated, and do not invent a price.")
        if budget and str(budget).lower() not in lowered:
            missing.append(f"Include the stated budget: {budget}.")
    elif department_id == "clinical":
        if population and str(population).lower() not in lowered:
            missing.append(f"Include the covered population stated in the request: {population}.")
        if not population and "not stated" not in lowered:
            missing.append("Say that the covered population is not stated, and do not invent a headcount.")
    elif department_id == "compliance":
        country = metadata.get("client_country")
        if country == "US" and "hipaa" not in lowered:
            missing.append("Address HIPAA for this US client.")
        if country == "UK" and "uk gdpr" not in lowered:
            missing.append("Address UK GDPR for this UK client.")
    for aspect in key_aspects:
        text = str(aspect).strip()
        if text and text.lower() not in lowered and text not in missing:
            missing.append(text)
    return {"pass": not missing, "missing_aspects": missing}


def evaluate_compliance(draft: str, metadata: dict) -> dict:
    violations: list[str] = []
    rule_ids: list[str] = []
    country = metadata.get("client_country")
    currency = metadata.get("currency")
    budget = metadata.get("budget_range")
    if _PHI.search(draft):
        rule_ids.append("no-patient-identifiers")
        violations.append("The draft contains a patient identifier or a diagnosis label. Remove it.")
    if country == "US" and "business associate agreement" not in draft.lower() and "baa" not in draft.lower():
        rule_ids.append("baa-us")
        violations.append("A US proposal must include a Business Associate Agreement under HIPAA.")
    if country == "UK":
        lowered = draft.lower()
        if "data processing agreement" not in lowered and "dpa" not in lowered:
            rule_ids.append("dpa-uk")
            violations.append("A UK proposal must include a Data Processing Agreement referencing UK GDPR.")
        elif "uk gdpr" not in lowered:
            rule_ids.append("dpa-uk")
            violations.append("The UK Data Processing Agreement must reference UK GDPR.")
    if currency and str(currency).lower() not in draft.lower():
        rule_ids.append("currency-match")
        violations.append(f"Price this proposal in {currency}.")
    if not budget and _MONEY.search(draft):
        rule_ids.append("no-invented-budget")
        violations.append("The request states no budget. Remove the invented amount.")
    return {"pass": not violations, "rule_ids": rule_ids, "violations": violations}


def evaluate_section(draft: str, metadata: dict, workstream: dict) -> dict:
    """Score one section. Callers pass that department's text, metadata, and key aspects."""
    from concurrent.futures import ThreadPoolExecutor

    department_id = str(workstream.get("department_id") or "")
    key_aspects = [str(item) for item in workstream.get("key_aspects") or []]
    with ThreadPoolExecutor(max_workers=3) as pool:
        readability_future = pool.submit(evaluate_readability, draft)
        relevance_future = pool.submit(evaluate_relevance, draft, metadata, department_id, key_aspects)
        compliance_future = pool.submit(evaluate_compliance, draft, metadata)
        readability = readability_future.result()
        relevance = relevance_future.result()
        compliance = compliance_future.result()
    feedback_parts: list[str] = []
    if not readability["pass"]:
        feedback_parts.append(str(readability["details"]))
    feedback_parts.extend(str(item) for item in relevance["missing_aspects"])
    feedback_parts.extend(
        f"Failed rule {rule_id}: {violation}"
        for rule_id, violation in zip(compliance["rule_ids"], compliance["violations"])
    )
    return {
        "department_id": workstream.get("department_id"),
        "readability": readability,
        "relevance": relevance,
        "compliance": compliance,
        "overall_pass": bool(readability["pass"] and relevance["pass"] and compliance["pass"]),
        "feedback_for_generator": " ".join(feedback_parts),
    }
