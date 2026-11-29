"""LangGraph flow over the existing HealthCore RAG functions.

`retrieve()` and `generate_answer()` stay in `data/pipelines/rag.py`.
This module does not call `query()`.
"""

from __future__ import annotations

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
        if isinstance(value, list):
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


def route_after_receive(state: SupportState) -> str:
    if not str(state.get("question") or "").strip():
        return "reject_empty_question"
    return "retrieve_context"


def retrieve_context(state: SupportState) -> dict:
    from data.pipelines.rag import retrieve

    rows = retrieve(str(state.get("question") or ""))
    return {"retrieval": rows}


def route_after_retrieve(state: SupportState) -> str:
    if not state.get("retrieval"):
        return "honest_no_context"
    return "generate"


def generate(state: SupportState) -> dict:
    from data.pipelines.rag import generate_answer

    context = list(state.get("retrieval") or [])
    answer = generate_answer(str(state.get("question") or ""), context)
    return {"answer": answer, "error": ""}


def honest_no_context(_state: SupportState) -> dict:
    return {"answer": HONEST_ANSWER, "error": ""}


def reject_empty_question(_state: SupportState) -> dict:
    return {"answer": "", "error": EMPTY_QUESTION_ERROR}


_NODES: tuple[tuple[str, object, set[str]], ...] = (
    ("receive_question", receive_question, {"question", "error"}),
    ("retrieve_context", retrieve_context, {"retrieval"}),
    ("generate", generate, {"answer", "error"}),
    ("honest_no_context", honest_no_context, {"answer", "error"}),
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
            "reject_empty_question": "reject_empty_question",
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


def run_support_agent(question: str, *, run_id: str | None = None) -> dict:
    run_id = run_id or str(uuid.uuid4())
    TRACE_STORE.start(run_id)
    token = _current_run.set(run_id)
    config = {"configurable": {"thread_id": run_id}}
    try:
        final = support_graph.invoke({"question": question}, config)
    finally:
        _current_run.reset(token)
    return {
        "run_id": run_id,
        "answer": str(final.get("answer") or ""),
        "error": str(final.get("error") or ""),
        "retrieval": list(final.get("retrieval") or []),
    }


def get_trace(run_id: str) -> list[dict] | None:
    return TRACE_STORE.get(run_id)


def get_checkpoints(run_id: str) -> list:
    config = {"configurable": {"thread_id": run_id}}
    return list(support_graph.get_state_history(config))
