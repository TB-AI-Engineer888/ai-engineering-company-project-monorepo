"""Decide whether a Markdown document is a HealthCore client RFP."""

from __future__ import annotations

_CARE = (
    "occupational health",
    "corporate wellness",
    "wellness program",
    "referral partnership",
    "referral network",
    "healthcare partner",
)
_ASK = (
    "request for proposal",
    "put together a proposal",
    "proposal for us",
    "proposals must be submitted",
    "seeking a healthcare partner",
)
_VENDOR = (
    "our unified ehr",
    "modernize your ehr",
    "our platform",
    "would you be open to a quick call",
    "replace your legacy",
)


def classify_markdown(text: str) -> dict[str, object]:
    lowered = text.lower()
    asks = any(phrase in lowered for phrase in _ASK)
    requests_care = any(phrase in lowered for phrase in _CARE)
    sells_software = any(phrase in lowered for phrase in _VENDOR)
    formal = "request for proposal" in lowered
    is_rfp = bool(asks and requests_care and not sells_software)
    if sells_software and not requests_care:
        reason = "The document offers a product to HealthCore. It is not a client request for care."
    elif is_rfp and formal:
        reason = "The document is a request for HealthCore to propose care services."
    elif is_rfp:
        reason = "The document is an informal request for HealthCore to propose care services."
    else:
        reason = (
            "The document does not ask HealthCore for occupational health, "
            "corporate wellness, or a referral partnership."
        )
    return {"is_rfp": is_rfp, "formal": formal, "reason": reason}
