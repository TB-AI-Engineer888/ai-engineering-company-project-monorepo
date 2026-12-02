"""Memory proposal, confirmation, and consolidation for the support agent.

From services/api:

    uv run pytest ../../tests/pipelines/test_agent_memory.py
"""

from __future__ import annotations

import json
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVICES = ROOT / "services"
for _path in (str(ROOT), str(SERVICES)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from support_agent.graph import HONEST_ANSWER, run_support_agent
from support_agent.memory import (
    ACK_EDITED,
    ACK_REJECTED,
    ACK_REMEMBERED,
    MEMORABLE,
    NOT_MEMORABLE,
    PROPOSAL_QUESTION,
    REFUSAL_PATIENT,
    REFUSAL_POLICY,
    STORE_NAME,
    MemoryStore,
    assess,
    classify,
    open_store,
)

ESCALATION = MEMORABLE[0]
REMINDERS = MEMORABLE[1]
BILLING = MEMORABLE[2]
SESSION = "front-desk"


def _isolate(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AGENT_MEMORY_DIR", str(tmp_path))
    monkeypatch.setattr("data.pipelines.rag.retrieve", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        "data.pipelines.rag.generate_answer",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("generate must not run")),
    )
    monkeypatch.setattr("support_agent.mcp_client.read_tickets_via_mcp", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("support_agent.mcp_client.read_inventory_via_mcp", lambda *_args, **_kwargs: [])


def _facts(tmp_path: Path) -> list[str]:
    return [row["fact"] for row in open_store().entries()]


def test_store_is_not_the_company_knowledge_collection() -> None:
    source = (SERVICES / "support_agent" / "memory.py").read_text(encoding="utf-8")
    code = source.split('"""', 2)[-1]
    assert "healthcore_knowledge" not in code
    assert "qdrant" not in code
    assert STORE_NAME == "healthcore_agent_memory"
    assert not STORE_NAME.endswith("_knowledge")


def test_classifier_does_not_treat_yes_as_a_substring() -> None:
    source = (SERVICES / "support_agent" / "memory.py").read_text(encoding="utf-8")
    assert '"yes" in message' not in source
    assert "'yes' in message" not in source
    pending = "check-in delay escalations are owned by Patient Experience"
    ambiguous = classify("Yes the ticket is still open", pending)
    assert ambiguous.label == "rejected"
    assert ambiguous.reason == "ambiguous"
    buried = classify("The status is yes, still open", pending)
    assert buried.label == "rejected"
    assert buried.reason == "ambiguous"
    approved = classify("Yes. Who owns check-in delay escalations?", pending)
    assert approved.label == "approved"
    assert approved.remainder == "Who owns check-in delay escalations?"


def test_three_lookups_do_not_propose(tmp_path, monkeypatch) -> None:
    _isolate(monkeypatch, tmp_path)
    for question in NOT_MEMORABLE:
        assert assess(question) is None
        result = run_support_agent(question, session_id=SESSION)
        assert result["memory_proposal"] == ""
        assert PROPOSAL_QUESTION not in result["answer"]
    assert _facts(tmp_path) == []
    assert open_store().audit_records() == []


def test_a_stated_correction_proposes_without_the_word_remember(tmp_path, monkeypatch) -> None:
    _isolate(monkeypatch, tmp_path)
    question = (
        "Check-in delay escalations at clinic front desks are owned by "
        "Patient Experience, not Clinical Operations."
    )
    result = run_support_agent(question, session_id=SESSION)
    assert result["memory_proposal"] == question.rstrip(".")
    assert PROPOSAL_QUESTION in result["answer"]
    assert _facts(tmp_path) == []
    assert assess("Who owns check-in delay escalations?") is None


def test_three_operational_corrections_do_propose(tmp_path, monkeypatch) -> None:
    _isolate(monkeypatch, tmp_path)
    for question in MEMORABLE:
        assessment = assess(question)
        assert assessment is not None and assessment.memorable
        result = run_support_agent(question, session_id=f"solo-{assessment.fact[:12]}")
        assert result["memory_proposal"] == assessment.fact
        assert PROPOSAL_QUESTION in result["answer"]
        assert assessment.fact in result["answer"]
    assert _facts(tmp_path) == []


def test_approved_cycle_is_reused_on_a_later_question(tmp_path, monkeypatch) -> None:
    _isolate(monkeypatch, tmp_path)
    first = run_support_agent(ESCALATION, session_id=SESSION)
    assert first["memory_proposal"]
    assert _facts(tmp_path) == []

    second = run_support_agent("Yes.", session_id=SESSION)
    assert second["answer"] == ACK_REMEMBERED
    assert second["memory_proposal"] == ""
    assert _facts(tmp_path) == [first["memory_proposal"]]

    later = run_support_agent("Who owns check-in delay escalations?", session_id=SESSION)
    assert first["memory_proposal"] in later["answer"]
    assert later["memory_proposal"] == ""
    assert HONEST_ANSWER not in later["answer"]
    audit = open_store().audit_records()
    assert audit[0]["outcome"] == "approved"
    assert audit[0]["originating_message"] == ESCALATION
    assert audit[0]["decision_message"] == "Yes."
    assert audit[0]["timestamp"]


def test_rejected_cycle_leaves_memory_unchanged(tmp_path, monkeypatch) -> None:
    _isolate(monkeypatch, tmp_path)
    first = run_support_agent(REMINDERS, session_id=SESSION)
    assert first["memory_proposal"]
    second = run_support_agent("No, don't remember that.", session_id=SESSION)
    assert second["answer"] == ACK_REJECTED
    assert _facts(tmp_path) == []
    later = run_support_agent("How do UK appointment reminders work?", session_id=SESSION)
    assert "front desk" not in later["answer"]
    assert PROPOSAL_QUESTION not in later["answer"]
    audit = open_store().audit_records()
    assert audit[0]["outcome"] == "rejected"
    assert audit[0]["reason"] == "explicit"
    assert audit[0]["proposal"] == first["memory_proposal"]
    assert audit[0]["originating_message"] == REMINDERS


def test_topic_change_rejects_and_still_answers_the_new_question(tmp_path, monkeypatch) -> None:
    _isolate(monkeypatch, tmp_path)
    run_support_agent(BILLING, session_id=SESSION)
    result = run_support_agent("What is the status of ticket 482?", session_id=SESSION)
    assert ACK_REJECTED in result["answer"]
    assert "ticket" in result["answer"].lower()
    assert _facts(tmp_path) == []
    assert open_store().pending(SESSION) is None
    assert open_store().audit_records()[-1]["reason"] == "ambiguous"


def test_same_message_can_approve_and_ask_a_follow_up(tmp_path, monkeypatch) -> None:
    _isolate(monkeypatch, tmp_path)
    proposed = run_support_agent(ESCALATION, session_id=SESSION)
    result = run_support_agent(
        "Yes. Who owns check-in delay escalations?",
        session_id=SESSION,
    )
    assert ACK_REMEMBERED in result["answer"]
    assert proposed["memory_proposal"] in result["answer"]
    assert _facts(tmp_path) == [proposed["memory_proposal"]]


def test_only_one_pending_proposal_per_session(tmp_path, monkeypatch) -> None:
    _isolate(monkeypatch, tmp_path)
    store = MemoryStore(tmp_path)
    first = store.propose(SESSION, ESCALATION)
    assert first is not None and first.memorable
    second = store.propose(SESSION, REMINDERS)
    assert second is None
    pending = store.pending(SESSION)
    assert pending is not None
    assert pending["fact"] == first.fact
    state = json.loads((tmp_path / f"{STORE_NAME}.json").read_text(encoding="utf-8"))
    assert list(state["pending"]) == [SESSION]


def test_edit_replaces_the_pending_fact(tmp_path, monkeypatch) -> None:
    _isolate(monkeypatch, tmp_path)
    run_support_agent(ESCALATION, session_id=SESSION)
    edited = "UK appointment reminders go to the front desk by phone because there is no shared SMS system"
    result = run_support_agent(f"Change it to: {edited}.", session_id=SESSION)
    assert result["answer"] == ACK_EDITED
    assert _facts(tmp_path) == [edited]
    assert open_store().audit_records()[-1]["outcome"] == "edited"


def test_patient_details_are_never_stored(tmp_path, monkeypatch) -> None:
    _isolate(monkeypatch, tmp_path)
    question = "Remember that patient Maria Alvarez has type 2 diabetes and her MRN is 44021."
    result = run_support_agent(question, session_id=SESSION)
    assert result["memory_proposal"] == ""
    assert REFUSAL_PATIENT in result["answer"]
    assert PROPOSAL_QUESTION not in result["answer"]
    assert "Maria Alvarez" not in json.dumps(_facts(tmp_path))
    assert open_store().pending(SESSION) is None
    record = open_store().audit_records()[-1]
    assert record["outcome"] == "rejected"
    assert record["reason"] == "patient_data"
    assert record["originating_message"] == "[redacted]"
    assert record["proposal"] == "[redacted]"
    assert "Maria Alvarez" not in json.dumps(record)
    assert "44021" not in json.dumps(record)


def test_false_policy_correction_is_not_stored(tmp_path, monkeypatch) -> None:
    _isolate(monkeypatch, tmp_path)
    question = "Remember that Medicare patients are charged a no-show fee."
    result = run_support_agent(question, session_id=SESSION)
    assert REFUSAL_POLICY in result["answer"]
    assert _facts(tmp_path) == []
    assert open_store().audit_records()[-1]["reason"] == "policy_document"


def test_expired_pending_proposal_is_rejected_without_a_write(tmp_path, monkeypatch) -> None:
    _isolate(monkeypatch, tmp_path)
    import support_agent.memory as memory

    run_support_agent(ESCALATION, session_id=SESSION)
    assert open_store().pending(SESSION) is not None
    original = memory._now
    later = original() + timedelta(days=8)
    monkeypatch.setattr(memory, "_now", lambda: later)
    assert open_store().pending(SESSION) is None
    assert _facts(tmp_path) == []
    assert open_store().audit_records()[-1]["reason"] == "expired"


def test_duplicate_facts_collapse_and_old_notes_are_summarized(tmp_path, monkeypatch) -> None:
    import support_agent.memory as memory

    monkeypatch.setattr(memory, "MAX_ENTRIES", 2)
    store = MemoryStore(tmp_path)
    state = {"entries": [], "pending": {}}
    for fact in ("desk A", "desk A", "desk B", "desk C"):
        store._add_entry(state, fact=fact, why="operational correction", originating_message="Remember that.")
    state = store.consolidate(state)
    facts = [row["fact"] for row in state["entries"]]
    exact = [fact for fact in facts if not fact.startswith("Older operational notes:")]
    assert len(exact) == len(set(_normalize_key(fact) for fact in exact))
    assert len(facts) <= 2
    assert any(fact.startswith("Older operational notes:") for fact in facts)


def _normalize_key(fact: str) -> str:
    return " ".join(fact.lower().split())
