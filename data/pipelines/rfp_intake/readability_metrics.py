"""Estimate model cost from the Markdown. The scores are not a literary grade."""

from __future__ import annotations

import re


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9']+", text)


def _band(estimated_tokens: int) -> str:
    if estimated_tokens < 400:
        return "low"
    if estimated_tokens < 1200:
        return "medium"
    return "high"


def _ensure_tokenizer() -> None:
    import nltk

    try:
        nltk.data.find("tokenizers/punkt_tab")
    except LookupError:
        nltk.download("punkt_tab", quiet=True)


def _try_score(reader: object, method: str, attr: str) -> float | None:
    try:
        score = getattr(reader, method)()
        value = getattr(score, attr)
    except Exception:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def readability_metrics(text: str) -> dict[str, object]:
    words = _words(text)
    word_count = len(words)
    estimated_tokens = int(round(word_count * 1.3))
    metrics: dict[str, object] = {
        "word_count": word_count,
        "estimated_tokens": estimated_tokens,
        "processing_cost_band": _band(estimated_tokens),
        "flesch_kincaid_grade": None,
        "flesch_reading_ease": None,
        "gunning_fog": None,
        "smog_index": None,
        "coleman_liau_index": None,
        "automated_readability_index": None,
    }
    if word_count < 30:
        return metrics
    try:
        _ensure_tokenizer()
        from readability import Readability

        reader = Readability(text)
    except Exception:
        return metrics
    metrics["flesch_kincaid_grade"] = _try_score(reader, "flesch_kincaid", "grade_level")
    metrics["flesch_reading_ease"] = _try_score(reader, "flesch", "score")
    metrics["gunning_fog"] = _try_score(reader, "gunning_fog", "score")
    metrics["smog_index"] = _try_score(reader, "smog", "score")
    metrics["coleman_liau_index"] = _try_score(reader, "coleman_liau", "score")
    metrics["automated_readability_index"] = _try_score(reader, "ari", "score")
    return metrics
