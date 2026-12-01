"""PDF to Markdown. Agents are not called from this step."""

from __future__ import annotations

import re
from pathlib import Path

_CID = re.compile(r"\(cid:\d+\)")
_CONTINUES = ("with", "and", "or", "the", "a", "an", "to", "of", "for", "in", "on")


def _continues(previous: str, line: str) -> bool:
    if line[:1].islower() or line[:1].isdigit():
        return True
    words = previous.rstrip(".,;:").split()
    return bool(words) and words[-1].lower() in _CONTINUES


def normalize_markdown(text: str) -> str:
    """Join wrapped PDF lines and drop glyph placeholders."""
    cleaned = _CID.sub("", text.replace("\x0c", "\n"))
    merged: list[str] = []
    for raw in cleaned.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if not line:
            if merged and merged[-1] != "":
                merged.append("")
            continue
        if merged and merged[-1] and _continues(merged[-1], line):
            merged[-1] = f"{merged[-1]} {line}"
            continue
        merged.append(line)
    return "\n".join(merged).strip()


def pdf_to_markdown(path: Path) -> str:
    from markitdown import MarkItDown

    result = MarkItDown().convert(str(path))
    return normalize_markdown(result.text_content or "")
