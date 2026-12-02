"""Explicit read/write memory for the HealthCore support agent.

This store is episodic and operational. It is not the company RAG collection
`healthcore_knowledge`, and it never writes there. Patient data stays out:
HIPAA in the United States and UK GDPR in the United Kingdom, as stated in
the HealthCore company briefing.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

STORE_NAME = "healthcore_agent_memory"
COLLECTION_NAME = STORE_NAME
PROPOSAL_QUESTION = "Want me to remember this for next time?"
ACK_REMEMBERED = "I'll remember that."
ACK_EDITED = "I'll remember the corrected version."
ACK_REJECTED = "I won't remember that."
REFUSAL_PATIENT = "I can't keep patient details in support memory."
REFUSAL_POLICY = "I can't store that. Policy stays in the company knowledge base, not in support memory."

MAX_ENTRIES = 25
TTL_DAYS = 90
PENDING_TTL_DAYS = 7

NOT_MEMORABLE = (
    "What is the status of ticket 482?",
    "Are Medicare or Medicaid patients charged a no-show fee?",
    "Do we have stock of nitrile gloves?",
)
MEMORABLE = (
    "Remember that check-in delay escalations at clinic front desks are owned by Patient Experience, not Clinical Operations.",
    "Remember that UK appointment reminders go to the front desk by phone because there is no shared SMS system.",
    "We resolved the repeated billing-code correction by routing denied claims to Revenue Cycle before resubmission. Remember that.",
)

_REMEMBER = re.compile(r"^remember that\s+(.+?)\.?$", re.IGNORECASE | re.DOTALL)
_RESOLVED = re.compile(
    r"^we resolved\s+(.+?)\.\s*remember that\.?$",
    re.IGNORECASE | re.DOTALL,
)
_QUESTION = re.compile(
    r"^(?:who|what|when|where|why|how|do|does|did|is|are|can|could|should)\b",
    re.IGNORECASE,
)
_STATEMENT = re.compile(
    r"\b(?:owned by|correct process is|correct owner is)\b",
    re.IGNORECASE,
)
_EDIT = re.compile(
    r"^(?:change it to|remember this instead|edit it to)\s*[:.]?\s*(.+?)\.?$",
    re.IGNORECASE | re.DOTALL,
)
_PHI = re.compile(
    r"\b(?:mrn|nhs number|date of birth|\bdob\b|diagnosis|diagnosed|diabetes|"
    r"cancer|ssn|social security|password|api[_ ]?key|bearer|ghp_)\b",
    re.IGNORECASE,
)
_NAMED_PATIENT = re.compile(r"\bpatient\s+(?!experience\b)", re.IGNORECASE)
_CONTACT = re.compile(r"\b[\w.+-]+@[\w.-]+\.\w+\b|\b\d{3}[-.]\d{3}[-.]\d{4}\b")
_POLICY = re.compile(
    r"\b(?:medicare|medicaid|no-show fee|coverage|insurers?)\b",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_TOKEN = re.compile(r"[a-z0-9']+")
_STOP = frozenset(
    """
    that this with from have what when your does the and for not are was were
    into over than then them they who owns about remember resolved
    """.split()
)
_APPROVE = frozenset(
    {
        "yes",
        "yes please",
        "yes, remember that",
        "yes remember that",
        "remember that",
        "approve",
        "approved",
        "that's correct",
        "that is correct",
        "correct",
        "do it",
    }
)
_REJECT = frozenset(
    {
        "no",
        "no thanks",
        "no, don't remember that",
        "no don't remember that",
        "don't remember that",
        "do not remember that",
        "reject",
        "that's wrong",
        "that is wrong",
    }
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(moment: datetime | None = None) -> str:
    return (moment or _now()).isoformat()


def store_dir() -> Path:
    override = os.environ.get("AGENT_MEMORY_DIR", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "data" / "agent_memory"


def _normalize_fact(fact: str) -> str:
    return re.sub(r"\s+", " ", fact.strip().rstrip(".")).lower()


def _tokens(text: str) -> set[str]:
    return {word for word in _TOKEN.findall(text.lower()) if len(word) > 3 and word not in _STOP}


def forbidden_reason(fact: str) -> str:
    """Return why a fact must not be stored, or an empty string when it may."""
    if _PHI.search(fact) or _NAMED_PATIENT.search(fact) or _CONTACT.search(fact):
        return "patient_data"
    if _POLICY.search(fact):
        return "policy_document"
    return ""


def _without_patient_data(text: str) -> str:
    if text and forbidden_reason(text) == "patient_data":
        return "[redacted]"
    return text


def refusal_for(reason: str) -> str:
    if reason == "policy_document":
        return REFUSAL_POLICY
    return REFUSAL_PATIENT


@dataclass(frozen=True)
class Assessment:
    fact: str
    why: str
    blocked_reason: str = ""

    @property
    def memorable(self) -> bool:
        return not self.blocked_reason


def assess(question: str) -> Assessment | None:
    """Explicit criterion. Lookups, policy questions, and stock checks return None.

    A proposal exists only for an operational correction or a resolved process
    escalation. Patient data and curated policy text are blocked.
    """
    text = " ".join(question.strip().split())
    if not text or "?" in text or _QUESTION.match(text):
        return None
    resolved = _RESOLVED.match(text)
    remembered = _REMEMBER.match(text)
    if resolved:
        fact = resolved.group(1).strip().rstrip(".")
        why = "resolved operational escalation"
    elif remembered:
        fact = remembered.group(1).strip().rstrip(".")
        why = "operational correction"
    elif _STATEMENT.search(text):
        fact = text.rstrip(".")
        why = "operational correction"
    else:
        return None
    reason = forbidden_reason(fact)
    return Assessment(fact=fact, why=why, blocked_reason=reason)


def _sentence(text: str) -> str:
    return _SENTENCE.split(text.strip(), maxsplit=1)[0].strip()


def _rest(text: str) -> str:
    parts = _SENTENCE.split(text.strip(), maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


def _plain(sentence: str) -> str:
    return sentence.strip().rstrip(".!?").strip().lower()


@dataclass(frozen=True)
class Decision:
    """Classified against the pending proposal. Not a substring search for yes."""

    label: str
    fact: str
    remainder: str
    reason: str

    @property
    def acknowledgement(self) -> str:
        if self.label == "approved":
            return ACK_REMEMBERED
        if self.label == "edited":
            return ACK_EDITED
        return ACK_REJECTED


def classify(message: str, pending_fact: str) -> Decision:
    """Approve, reject, or edit the pending fact. Anything else is a rejection.

    The whole first sentence must be an approval or rejection utterance.
    A later clause that merely contains the word yes does not approve.
    """
    text = message.strip()
    edited = _EDIT.match(text)
    if edited:
        fact = edited.group(1).strip().rstrip(".")
        if forbidden_reason(fact):
            return Decision("rejected", "", "", "forbidden")
        return Decision("edited", fact, "", "explicit")
    first = _plain(_sentence(text))
    remainder = _rest(text)
    if first in _APPROVE:
        if forbidden_reason(pending_fact):
            return Decision("rejected", "", remainder, "forbidden")
        return Decision("approved", pending_fact, remainder, "explicit")
    if first in _REJECT:
        return Decision("rejected", "", remainder, "explicit")
    return Decision("rejected", "", text, "ambiguous")


class MemoryStore:
    """One JSON document for approved facts and at most one pending proposal per session."""

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or store_dir()
        self.path = self.directory / f"{STORE_NAME}.json"
        self.audit_path = self.directory / f"{STORE_NAME}_audit.jsonl"

    def read_state(self) -> dict:
        if not self.path.exists():
            return {"entries": [], "pending": {}}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data.setdefault("entries", [])
        data.setdefault("pending", {})
        return data

    def write_state(self, data: dict) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        temporary.replace(self.path)

    def log(
        self,
        *,
        proposal: str,
        outcome: str,
        originating_message: str,
        decision_message: str,
        reason: str,
    ) -> dict:
        record = {
            "proposal": _without_patient_data(proposal),
            "outcome": outcome,
            "originating_message": _without_patient_data(originating_message),
            "decision_message": _without_patient_data(decision_message),
            "reason": reason,
            "timestamp": _stamp(),
        }
        self.directory.mkdir(parents=True, exist_ok=True)
        with self.audit_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
        return record

    def audit_records(self) -> list[dict]:
        if not self.audit_path.exists():
            return []
        rows = []
        for line in self.audit_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows

    def entries(self) -> list[dict]:
        state = self.consolidate(self.read_state())
        self.write_state(state)
        return list(state["entries"])

    def pending(self, session_id: str) -> dict | None:
        state = self.read_state()
        state = self._expire_pending(state, session_id)
        self.write_state(state)
        row = state["pending"].get(session_id)
        return dict(row) if row else None

    def has_fact(self, fact: str) -> bool:
        target = _normalize_fact(fact)
        return any(_normalize_fact(row["fact"]) == target for row in self.entries())

    def read_relevant(self, question: str) -> list[str]:
        """Return the one approved fact that shares real words with the question.

        The store is not copied into the system prompt.
        """
        asked = _tokens(question)
        if not asked:
            return []
        best: tuple[int, str] | None = None
        for row in self.entries():
            overlap = len(asked & _tokens(row["fact"]))
            if overlap < 2:
                continue
            if best is None or overlap > best[0]:
                best = (overlap, row["fact"])
        return [] if best is None else [best[1]]

    def propose(self, session_id: str, question: str) -> Assessment | None:
        assessment = assess(question)
        if assessment is None:
            return None
        if assessment.blocked_reason:
            self.log(
                proposal=assessment.fact,
                outcome="rejected",
                originating_message=question,
                decision_message=question,
                reason=assessment.blocked_reason,
            )
            return assessment
        state = self.read_state()
        if session_id in state["pending"]:
            return None
        if any(_normalize_fact(row["fact"]) == _normalize_fact(assessment.fact) for row in state["entries"]):
            return None
        state["pending"][session_id] = {
            "fact": assessment.fact,
            "why": assessment.why,
            "originating_message": question.strip(),
            "proposed_at": _stamp(),
        }
        self.write_state(state)
        return assessment

    def resolve(self, session_id: str, message: str) -> Decision | None:
        state = self.read_state()
        state = self._expire_pending(state, session_id)
        pending = state["pending"].get(session_id)
        if not pending or not message.strip():
            self.write_state(state)
            return None
        decision = classify(message, pending["fact"])
        stored_fact = decision.fact
        outcome = decision.label
        reason = decision.reason
        if decision.label in {"approved", "edited"}:
            blocked = forbidden_reason(stored_fact)
            if blocked:
                outcome = "rejected"
                reason = blocked
                stored_fact = ""
            else:
                self._add_entry(
                    state,
                    fact=stored_fact,
                    why=pending["why"],
                    originating_message=pending["originating_message"],
                )
        state["pending"].pop(session_id, None)
        state = self.consolidate(state)
        self.write_state(state)
        self.log(
            proposal=pending["fact"] if outcome != "edited" else stored_fact,
            outcome=outcome,
            originating_message=pending["originating_message"],
            decision_message=message.strip(),
            reason=reason,
        )
        if outcome == "rejected":
            return Decision("rejected", "", decision.remainder, reason)
        if outcome == "edited":
            return Decision("edited", stored_fact, decision.remainder, reason)
        return Decision("approved", stored_fact, decision.remainder, reason)

    def consolidate(self, state: dict) -> dict:
        now = _now()
        kept: list[dict] = []
        seen: set[str] = set()
        for row in sorted(state.get("entries", []), key=lambda item: item.get("approved_at", ""), reverse=True):
            approved = datetime.fromisoformat(row["approved_at"])
            if now - approved > timedelta(days=TTL_DAYS):
                continue
            key = _normalize_fact(row["fact"])
            if key in seen:
                continue
            seen.add(key)
            kept.append(row)
        cap = MAX_ENTRIES
        if len(kept) > cap:
            keep_count = max(cap - 1, 1)
            survivors = kept[:keep_count]
            folded = kept[keep_count:]
            summary = "; ".join(row["fact"] for row in folded)
            survivors.append(
                {
                    "fact": f"Older operational notes: {summary}",
                    "why": "consolidation",
                    "originating_message": "consolidation",
                    "approved_at": _stamp(now),
                }
            )
            kept = survivors
        state["entries"] = kept
        return state

    def _add_entry(self, state: dict, *, fact: str, why: str, originating_message: str) -> None:
        state["entries"].append(
            {
                "fact": fact,
                "why": why,
                "originating_message": originating_message,
                "approved_at": _stamp(),
            }
        )

    def _expire_pending(self, state: dict, session_id: str) -> dict:
        pending = state["pending"].get(session_id)
        if not pending:
            return state
        proposed = datetime.fromisoformat(pending["proposed_at"])
        if _now() - proposed <= timedelta(days=PENDING_TTL_DAYS):
            return state
        state["pending"].pop(session_id, None)
        self.log(
            proposal=pending["fact"],
            outcome="rejected",
            originating_message=pending["originating_message"],
            decision_message="",
            reason="expired",
        )
        return state


def open_store() -> MemoryStore:
    return MemoryStore()
