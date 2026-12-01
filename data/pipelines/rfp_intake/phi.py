"""Detect and remove patient identifiers before any agent or store sees them."""

from __future__ import annotations

import re

_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\bpatient name\s*[:#-]?\s*[^\n]+"),
    re.compile(r"(?i)\b(?:mrn|medical record(?: number)?|nhs number|nhs no\.?)\s*[:#-]?\s*[^\n]+"),
    re.compile(r"(?i)\b(?:date of birth|dob)\s*[:#-]\s*[^\n]+"),
    re.compile(r"(?i)\bdiagnosis\s*[:#-]\s*[^\n]+"),
)


def redact_phi(text: str) -> tuple[str, bool]:
    """Return text with identifier values removed, and whether any were found."""
    found = False
    redacted = text
    for pattern in _PATTERNS:
        if pattern.search(redacted):
            found = True
            redacted = pattern.sub("[removed]", redacted)
    return redacted, found
