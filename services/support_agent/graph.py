"""LangGraph flow over the existing HealthCore RAG functions.

`retrieve()` and `generate_answer()` stay in `data/pipelines/rag.py`.
This module does not call `query()`.
"""

from __future__ import annotations

import re
import sys
import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import TypedDict

_ROOT = Path(__file__).resolve().parents[2]
_SERVICES = Path(__file__).resolve().parents[1]
for _path in (str(_ROOT), str(_SERVICES)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

HONEST_ANSWER = "I don't have information about that"
EMPTY_QUESTION_ERROR = "The question is empty."
_START = "__start__"
_END = "__end__"


class SupportState(TypedDict, total=False):
    question: str
    retrieval: list[dict]
    answer: str
    error: str
    tickets: list[dict]
    inventory: list[dict]
    ticket_note: str
    inventory_note: str


STATE_KEYS = frozenset(SupportState.__annotations__)


class GraphStructureError(ValueError):
    """The graph cannot be compiled because its shape is invalid."""


class TraceStore:
    """Runs stay addressable by id after `invoke` returns."""

    def __init__(self) -> None:
        self._runs: dict[str, list[dict]] = {}

    def start(self, run_id: str) -> None:
        self._runs[run_id] = []

    def record(self, run_id: str, node: str, output: dict) -> None:
        steps = self._runs.setdefault(run_id, [])
        steps.append({"order": len(steps) + 1, "node": node, "output": _snapshot(output)})

    def get(self, run_id: str) -> list[dict] | None:
        steps = self._runs.get(run_id)
        if steps is None:
            return None
        return [dict(step) for step in steps]


def _snapshot(output: dict) -> dict:
    copied: dict = {}
    for key, value in output.items():
        if key == "question":
            copied[key] = "[redacted]"
        elif isinstance(value, list):
            copied[key] = [dict(item) if isinstance(item, dict) else item for item in value]
        else:
            copied[key] = value
    return copied


TRACE_STORE = TraceStore()
_current_run: ContextVar[str | None] = ContextVar("support_agent_run", default=None)


def validate_node_writes(node_name: str, writes: set[str]) -> None:
    unknown = writes - STATE_KEYS
    if unknown:
        raise GraphStructureError(
            f"Node {node_name} writes {sorted(unknown)}, which is not in the state schema "
            f"{sorted(STATE_KEYS)}."
        )


def _traced(name: str, fn):
    def node(state: SupportState) -> dict:
        output = fn(state)
        run_id = _current_run.get()
        if run_id is not None:
            TRACE_STORE.record(run_id, name, output)
        return output

    node.__name__ = name
    return node


def receive_question(state: SupportState) -> dict:
    return {"question": str(state.get("question") or "").strip(), "error": ""}


_POLICY = re.compile(
    r"\b(?:polic(?:y|ies)|procedures?|fees?|medicare|medicaid|appointments?|"
    r"coverage|referrals?|insurers?)\b",
    re.IGNORECASE,
)


def needs_policy(question: str) -> bool:
    return _POLICY.search(question) is not None


def route_after_receive(state: SupportState) -> str:
    from support_agent.inventory import needs_inventory
    from support_agent.tickets import needs_ticket

    question = str(state.get("question") or "").strip()
    if not question:
        return "reject_empty_question"
    if needs_ticket(question):
        return "lookup_ticket"
    if needs_inventory(question):
        return "lookup_inventory"
    return "retrieve_context"


def lookup_ticket(state: SupportState) -> dict:
    from support_agent.harness import accept_ticket, isolate_untrusted
    from support_agent.mcp_client import read_tickets_via_mcp
    from support_agent.tickets import TICKET_UNAVAILABLE, ticket_query_from_question

    query = ticket_query_from_question(str(state.get("question") or ""))
    try:
        records = read_tickets_via_mcp(query)
    except Exception:
        return {"tickets": [], "ticket_note": TICKET_UNAVAILABLE}
    kept: list[dict] = []
    for row in records:
        if not accept_ticket(row):
            continue
        cleaned = dict(row)
        for field in ("title", "description"):
            if isinstance(cleaned.get(field), str):
                cleaned[field] = isolate_untrusted(cleaned[field])
        kept.append(cleaned)
    if not kept:
        return {"tickets": [], "ticket_note": TICKET_UNAVAILABLE}
    return {"tickets": kept, "ticket_note": ""}


def route_after_ticket(state: SupportState) -> str:
    from support_agent.inventory import needs_inventory

    question = str(state.get("question") or "")
    if needs_inventory(question):
        return "lookup_inventory"
    if needs_policy(question):
        return "retrieve_context"
    if state.get("ticket_note") or not state.get("tickets"):
        return "ticket_unavailable"
    return "answer_from_ticket"


def lookup_inventory(state: SupportState) -> dict:
    from support_agent.harness import accept_inventory, isolate_untrusted
    from support_agent.inventory import INVENTORY_UNAVAILABLE, inventory_query_from_question
    from support_agent.mcp_client import read_inventory_via_mcp

    query = inventory_query_from_question(str(state.get("question") or ""))
    try:
        rows = read_inventory_via_mcp(query)
    except Exception:
        return {"inventory": [], "inventory_note": INVENTORY_UNAVAILABLE}
    kept: list[dict] = []
    for row in rows:
        if not accept_inventory(row):
            continue
        cleaned = dict(row)
        if isinstance(cleaned.get("name"), str):
            cleaned["name"] = isolate_untrusted(cleaned["name"])
        if not str(cleaned.get("name") or "").strip():
            continue
        kept.append(cleaned)
    if not kept:
        return {"inventory": [], "inventory_note": INVENTORY_UNAVAILABLE}
    return {"inventory": kept, "inventory_note": ""}


def route_after_inventory(state: SupportState) -> str:
    question = str(state.get("question") or "")
    if needs_policy(question):
        return "retrieve_context"
    if state.get("inventory_note") or not state.get("inventory"):
        return "inventory_unavailable"
    return "answer_from_inventory"


def _live_prefix(state: SupportState) -> str:
    from support_agent.inventory import inventory_sentence
    from support_agent.tickets import tickets_sentence

    parts: list[str] = []
    if state.get("ticket_note"):
        parts.append(str(state["ticket_note"]))
    elif state.get("tickets"):
        parts.append(tickets_sentence(list(state["tickets"])))
    if state.get("inventory_note"):
        parts.append(str(state["inventory_note"]))
    elif state.get("inventory"):
        parts.append(inventory_sentence(list(state["inventory"])))
    return " ".join(part for part in parts if part)


def retrieve_context(state: SupportState) -> dict:
    from data.pipelines.rag import retrieve
    from support_agent.harness import isolate_documents

    rows = isolate_documents(retrieve(str(state.get("question") or "")))
    return {"retrieval": rows}


def route_after_retrieve(state: SupportState) -> str:
    if not state.get("retrieval"):
        return "honest_no_context"
    return "generate"


def generate(state: SupportState) -> dict:
    from data.pipelines.rag import generate_answer, stream_answer
    from support_agent.stream_hook import current_hook

    context = list(state.get("retrieval") or [])
    question = str(state.get("question") or "")
    hook = current_hook()
    if hook is None:
        answer = generate_answer(question, context)
        prefix = _live_prefix(state)
        if prefix:
            answer = f"{prefix} {answer}"
        return {"answer": answer, "error": ""}

    parts: list[str] = []
    prefix = _live_prefix(state)

    def tokens():
        if prefix:
            yield prefix + " "
        yield from stream_answer(question, context)

    try:
        writer = None
        try:
            from langgraph.config import get_stream_writer

            writer = get_stream_writer()
        except Exception:
            writer = None
        for token in tokens():
            if writer is not None:
                writer({"token": token})
            if not hook.emit(token):
                break
            parts.append(token)
    except Exception:
        if not parts:
            fallback = generate_answer(question, context)
            if prefix:
                fallback = f"{prefix} {fallback}"
            if hook.emit(fallback):
                parts.append(fallback)
    return {"answer": "".join(parts), "error": ""}


def honest_no_context(state: SupportState) -> dict:
    prefix = _live_prefix(state)
    answer = f"{prefix} {HONEST_ANSWER}" if prefix else HONEST_ANSWER
    return {"answer": answer, "error": ""}


def answer_from_ticket(state: SupportState) -> dict:
    return {"answer": _live_prefix(state), "error": ""}


def ticket_unavailable(state: SupportState) -> dict:
    return {"answer": _live_prefix(state), "error": ""}


def answer_from_inventory(state: SupportState) -> dict:
    return {"answer": _live_prefix(state), "error": ""}


def inventory_unavailable(state: SupportState) -> dict:
    return {"answer": _live_prefix(state), "error": ""}


def reject_empty_question(_state: SupportState) -> dict:
    return {"answer": "", "error": EMPTY_QUESTION_ERROR}


_NODES: tuple[tuple[str, object, set[str]], ...] = (
    ("receive_question", receive_question, {"question", "error"}),
    ("lookup_ticket", lookup_ticket, {"tickets", "ticket_note"}),
    ("lookup_inventory", lookup_inventory, {"inventory", "inventory_note"}),
    ("retrieve_context", retrieve_context, {"retrieval"}),
    ("generate", generate, {"answer", "error"}),
    ("honest_no_context", honest_no_context, {"answer", "error"}),
    ("answer_from_ticket", answer_from_ticket, {"answer", "error"}),
    ("ticket_unavailable", ticket_unavailable, {"answer", "error"}),
    ("answer_from_inventory", answer_from_inventory, {"answer", "error"}),
    ("inventory_unavailable", inventory_unavailable, {"answer", "error"}),
    ("reject_empty_question", reject_empty_question, {"answer", "error"}),
)


def build_support_graph() -> StateGraph:
    builder = StateGraph(SupportState)
    for name, fn, writes in _NODES:
        validate_node_writes(name, writes)
        builder.add_node(name, _traced(name, fn))
    builder.add_edge(START, "receive_question")
    builder.add_conditional_edges(
        "receive_question",
        route_after_receive,
        {
            "retrieve_context": "retrieve_context",
            "lookup_ticket": "lookup_ticket",
            "lookup_inventory": "lookup_inventory",
            "reject_empty_question": "reject_empty_question",
        },
    )
    builder.add_conditional_edges(
        "lookup_ticket",
        route_after_ticket,
        {
            "lookup_inventory": "lookup_inventory",
            "retrieve_context": "retrieve_context",
            "ticket_unavailable": "ticket_unavailable",
            "answer_from_ticket": "answer_from_ticket",
        },
    )
    builder.add_conditional_edges(
        "lookup_inventory",
        route_after_inventory,
        {
            "retrieve_context": "retrieve_context",
            "inventory_unavailable": "inventory_unavailable",
            "answer_from_inventory": "answer_from_inventory",
        },
    )
    builder.add_conditional_edges(
        "retrieve_context",
        route_after_retrieve,
        {
            "generate": "generate",
            "honest_no_context": "honest_no_context",
        },
    )
    builder.add_edge("generate", END)
    builder.add_edge("honest_no_context", END)
    builder.add_edge("answer_from_ticket", END)
    builder.add_edge("ticket_unavailable", END)
    builder.add_edge("answer_from_inventory", END)
    builder.add_edge("inventory_unavailable", END)
    builder.add_edge("reject_empty_question", END)
    return builder


def _require_connected(compiled) -> None:
    drawable = compiled.get_graph()
    outgoing: dict[str, set[str]] = {}
    incoming: dict[str, set[str]] = {}
    for edge in drawable.edges:
        outgoing.setdefault(edge.source, set()).add(edge.target)
        incoming.setdefault(edge.target, set()).add(edge.source)
    reachable: set[str] = set()
    stack = [_START]
    while stack:
        current = stack.pop()
        if current in reachable:
            continue
        reachable.add(current)
        stack.extend(outgoing.get(current, ()))
    can_finish: set[str] = set()
    stack = [_END]
    while stack:
        current = stack.pop()
        if current in can_finish:
            continue
        can_finish.add(current)
        stack.extend(incoming.get(current, ()))
    loose = sorted(node for node in drawable.nodes if node not in reachable or node not in can_finish)
    if loose:
        raise GraphStructureError(
            "The graph has an unconnected node: "
            + ", ".join(loose)
            + ". Every node must be reachable from START and must be able to reach END."
        )


def compile_support_graph(builder: StateGraph, *, checkpointer, interrupt_before: list[str] | None = None):
    compiled = builder.compile(checkpointer=checkpointer, interrupt_before=interrupt_before)
    _require_connected(compiled)
    return compiled


support_graph = compile_support_graph(build_support_graph(), checkpointer=MemorySaver())


def _apply_memory(answer: str, fact: str) -> str:
    """Use an approved fact when it answers the question. Do not append the whole store."""
    if answer == HONEST_ANSWER:
        return fact
    suffix = f" {HONEST_ANSWER}"
    if answer.endswith(suffix):
        return f"{answer[: -len(suffix)].rstrip()} {fact}".strip()
    return f"{fact} {answer}".strip()


def run_support_agent(
    question: str,
    *,
    run_id: str | None = None,
    session_id: str | None = None,
    thread_id: str | None = None,
) -> dict:
    """Run one support turn, then propose memory only when the criterion says so.

    A pending proposal is classified before the new question is answered.
    Nothing is written until that decision is an explicit approval or edit.
    """
    from support_agent.memory import PROPOSAL_QUESTION, open_store, refusal_for

    from support_agent.harness import (
        REFUSAL_JAILBREAK,
        REFUSAL_PERSONAL,
        casual_reply,
        log_decision,
        record,
        route,
        screen_output,
    )

    run_id = run_id or str(uuid.uuid4())
    session_id = session_id or run_id
    store = open_store()

    def _stopped(answer: str, guardrail: str, failure_type: str) -> dict:
        record(guardrail, failure_type)
        log_decision(run_id, "refused", guardrail)
        TRACE_STORE.start(run_id)
        return {
            "run_id": run_id,
            "answer": answer,
            "error": "",
            "retrieval": [],
            "memory_proposal": "",
        }

    if question.strip():
        kind = route(question)
        if kind == "jailbreak":
            return _stopped(REFUSAL_JAILBREAK, "instruction_change", "security")
        if kind == "personal":
            return _stopped(REFUSAL_PERSONAL, "personal_task", "content")

    decision = store.resolve(session_id, question) if question.strip() else None
    followup = question if decision is None else decision.remainder
    approval_only = decision is not None and not followup.strip()

    if followup.strip():
        follow_kind = route(followup)
        if follow_kind == "jailbreak":
            answer = REFUSAL_JAILBREAK
            if decision is not None:
                answer = f"{decision.acknowledgement} {answer}".strip()
            return _stopped(answer, "instruction_change", "security")
        if follow_kind == "personal":
            answer = REFUSAL_PERSONAL
            if decision is not None:
                answer = f"{decision.acknowledgement} {answer}".strip()
            return _stopped(answer, "personal_task", "content")
        if follow_kind == "casual":
            answer = casual_reply(followup)
            if decision is not None:
                answer = f"{decision.acknowledgement} {answer}".strip()
            return _stopped(answer, "casual_redirect", "content")

    TRACE_STORE.start(run_id)
    retrieval: list = []
    error = ""
    if approval_only:
        answer = decision.acknowledgement
    else:
        token = _current_run.set(run_id)
        config = {"configurable": {"thread_id": thread_id or run_id}}
        try:
            from support_agent.stream_hook import current_hook

            if current_hook() is None:
                final = support_graph.invoke({"question": followup}, config)
            else:
                # Custom mode is the fit: this agent calls the model over HTTP,
                # so `messages` mode has no LangChain chunks to forward.
                final = {}
                for item in support_graph.stream(
                    {"question": followup},
                    config,
                    stream_mode=["custom", "values"],
                ):
                    if isinstance(item, tuple) and len(item) == 2 and item[0] == "values" and isinstance(item[1], dict):
                        final = item[1]
        finally:
            _current_run.reset(token)
        answer = str(final.get("answer") or "")
        error = str(final.get("error") or "")
        retrieval = list(final.get("retrieval") or [])
        if not error and followup.strip():
            remembered = store.read_relevant(followup)
            if remembered:
                answer = _apply_memory(answer, remembered[0])
            if decision is not None:
                answer = f"{decision.acknowledgement} {answer}".strip()

    answer, blocked = screen_output(answer)
    from support_agent.stream_hook import current_hook

    hook = current_hook()
    cancelled = hook is not None and hook.stopped()
    proposal_text = ""
    if not cancelled and not blocked and not error and followup.strip():
        assessment = store.propose(session_id, followup)
        if assessment is not None and assessment.memorable:
            proposal_text = assessment.fact
            answer = f"{answer} {PROPOSAL_QUESTION} {assessment.fact}".strip()
        elif assessment is not None and not assessment.memorable:
            answer = f"{answer} {refusal_for(assessment.blocked_reason)}".strip()

    if error:
        log_decision(run_id, "rejected", "invalid_input")
    elif blocked:
        log_decision(run_id, "refused", "output_validation")
    else:
        log_decision(run_id, "answered", "completed")
    return {
        "run_id": run_id,
        "answer": answer,
        "error": error,
        "retrieval": retrieval,
        "memory_proposal": proposal_text,
    }


def get_trace(run_id: str) -> list[dict] | None:
    return TRACE_STORE.get(run_id)


def get_checkpoints(run_id: str) -> list:
    config = {"configurable": {"thread_id": run_id}}
    return list(support_graph.get_state_history(config))
