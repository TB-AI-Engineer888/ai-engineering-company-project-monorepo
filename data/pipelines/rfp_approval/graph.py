"""One checkpointed branch per department. Interrupt only that branch."""

from __future__ import annotations

import json
import operator
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from data.pipelines.rfp_approval.conflicts import resolution_note, resolve_conflicts
from data.pipelines.rfp_intake.phi import redact_phi

DECISIONS = ("approve", "reject", "request_changes")
ITERATION_LIMIT = 3

_GRAPHS: dict[str, object] = {}


class ApprovalState(TypedDict):
    ticket_id: str
    department_id: str
    approver_name: str
    draft: str
    evaluation: dict
    metadata: dict
    sections_snapshot: dict
    decision: str
    note: str
    iterations: int
    approved: bool
    conflicts: list
    status: str
    trace: Annotated[list, operator.add]


def thread_id(ticket_id: str, department_id: str) -> str:
    return f"rfp-{ticket_id}:{department_id}"


def _safe(value: object) -> str:
    if isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, ensure_ascii=True, default=str)
    redacted, _found = redact_phi(text)
    return redacted[:2000]


def trace_event(agent: str, incoming: object, outgoing: object) -> dict:
    return {
        "agent": agent,
        "input": _safe(incoming),
        "output": _safe(outgoing),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def _visible(state: ApprovalState) -> dict:
    evaluation = state.get("evaluation") or {}
    metadata = state.get("metadata") or {}
    return {
        "department_id": state["department_id"],
        "approver": state["approver_name"],
        "client_name": metadata.get("client_name"),
        "client_country": metadata.get("client_country"),
        "currency": metadata.get("currency"),
        "evaluation_pass": evaluation.get("overall_pass"),
        "feedback": evaluation.get("feedback_for_generator") or "",
        "draft": state.get("draft") or "",
    }


def _prepare(state: ApprovalState) -> dict:
    return {
        "status": "preparing",
        "trace": [trace_event("prepare", state["department_id"], "ready for approval")],
    }


def _mark_pause(state: ApprovalState) -> dict:
    payload = _visible(state)
    return {
        "status": "interrupted",
        "trace": [trace_event("approval_gate", payload, "paused")],
    }


def _interrupt_node(state: ApprovalState) -> dict:
    answer = interrupt(_visible(state))
    decision = answer.get("decision") if isinstance(answer, dict) else None
    if decision not in DECISIONS:
        return {
            "decision": "invalid",
            "status": "invalid",
            "trace": [trace_event("approval_gate", answer, "rejected")],
        }
    updates = {
        "decision": decision,
        "note": str(answer.get("note") or ""),
        "status": "resumed",
        "trace": [trace_event("approval_gate", _visible(state), decision)],
    }
    if isinstance(answer, dict):
        if isinstance(answer.get("sections_snapshot"), dict):
            updates["sections_snapshot"] = answer["sections_snapshot"]
        if isinstance(answer.get("metadata"), dict):
            updates["metadata"] = answer["metadata"]
        if isinstance(answer.get("draft"), str):
            updates["draft"] = answer["draft"]
    return updates


def _route_decision(state: ApprovalState) -> str:
    if state.get("decision") not in DECISIONS:
        return END
    if state["decision"] == "approve":
        return "arbitrate"
    return "revise"


def _arbitrate(state: ApprovalState) -> dict:
    snapshot = dict(state.get("sections_snapshot") or {})
    current = dict(snapshot.get(state["department_id"]) or {})
    current["draft"] = state.get("draft") or ""
    snapshot[state["department_id"]] = current
    metadata, snapshot, found = resolve_conflicts(
        state.get("metadata") or {},
        snapshot,
        approving=state["department_id"],
    )
    draft = str((snapshot.get(state["department_id"]) or {}).get("draft") or state.get("draft") or "")
    mine = [item for item in found if item["department_id"] == state["department_id"]]
    if mine:
        note = resolution_note(found, metadata)
        return {
            "approved": False,
            "conflicts": found,
            "decision": "request_changes",
            "note": note,
            "draft": draft,
            "metadata": metadata,
            "status": "arbitrated",
            "sections_snapshot": snapshot,
            "trace": [trace_event("arbitrate", [item["trigger_id"] for item in found], note)],
        }
    return {
        "approved": True,
        "conflicts": found,
        "draft": draft,
        "metadata": metadata,
        "status": "approved",
        "sections_snapshot": snapshot,
        "trace": [trace_event("arbitrate", "no trigger" if not found else [item["trigger_id"] for item in found], "approved")],
    }


def _route_arbiter(state: ApprovalState) -> str:
    if state.get("approved"):
        return "finish"
    return "revise"


def _revise(state: ApprovalState) -> dict:
    iterations = int(state.get("iterations") or 0) + 1
    note = str(state.get("note") or "").strip()
    if iterations >= ITERATION_LIMIT:
        return {
            "iterations": iterations,
            "approved": False,
            "status": "iteration_limit",
            "trace": [trace_event("revise", note, f"iteration limit {ITERATION_LIMIT}")],
        }
    draft = str(state.get("draft") or "").strip()
    revision = f"Revision requested: {note or 'the approver asked for a change.'}"
    updated = f"{draft} {revision}".strip()
    snapshot = dict(state.get("sections_snapshot") or {})
    current = dict(snapshot.get(state["department_id"]) or {})
    current["draft"] = updated
    snapshot[state["department_id"]] = current
    return {
        "iterations": iterations,
        "draft": updated,
        "approved": False,
        "status": "revising",
        "sections_snapshot": snapshot,
        "trace": [trace_event("revise", note, f"iteration {iterations}")],
    }


def _route_revise(state: ApprovalState) -> str:
    if state.get("status") == "iteration_limit":
        return END
    return "mark_pause"


def _finish(state: ApprovalState) -> dict:
    return {
        "status": "approved",
        "trace": [trace_event("finish", state["department_id"], "approved")],
    }


def build_graph():
    graph = StateGraph(ApprovalState)
    graph.add_node("prepare", _prepare)
    graph.add_node("mark_pause", _mark_pause)
    graph.add_node("approval_gate", _interrupt_node)
    graph.add_node("arbitrate", _arbitrate)
    graph.add_node("revise", _revise)
    graph.add_node("finish", _finish)
    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "mark_pause")
    graph.add_edge("mark_pause", "approval_gate")
    graph.add_conditional_edges(
        "approval_gate",
        _route_decision,
        {"arbitrate": "arbitrate", "revise": "revise", END: END},
    )
    graph.add_conditional_edges("arbitrate", _route_arbiter, {"finish": "finish", "revise": "revise"})
    graph.add_conditional_edges("revise", _route_revise, {"mark_pause": "mark_pause", END: END})
    graph.add_edge("finish", END)
    return graph


def checkpoint_path() -> Path:
    import os

    override = os.environ.get("RFP_CHECKPOINT_PATH", "").strip()
    if override:
        return Path(override)
    root = Path(__file__).resolve().parents[3]
    return root / "data" / "checkpoints" / "rfp_approval.sqlite"


def get_graph(path: Path | None = None):
    target = path or checkpoint_path()
    key = str(target.resolve())
    cached = _GRAPHS.get(key)
    if cached is not None:
        return cached
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(target), check_same_thread=False)
    saver = SqliteSaver(connection)
    saver.setup()
    compiled = build_graph().compile(checkpointer=saver)
    _GRAPHS[key] = compiled
    return compiled


def config_for(ticket_id: str, department_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id(ticket_id, department_id)}}


def start_branch(initial: ApprovalState, path: Path | None = None) -> dict:
    graph = get_graph(path)
    config = config_for(initial["ticket_id"], initial["department_id"])
    snapshot = graph.get_state(config)
    if snapshot.values:
        return graph.get_state(config).values
    graph.invoke(initial, config)
    return graph.get_state(config).values


def resume_branch(
    ticket_id: str,
    department_id: str,
    decision: str,
    note: str = "",
    path: Path | None = None,
    sections_snapshot: dict | None = None,
    metadata: dict | None = None,
    draft: str | None = None,
) -> dict:
    if decision not in DECISIONS:
        raise ValueError("Decision must be approve, reject, or request_changes.")
    graph = get_graph(path)
    config = config_for(ticket_id, department_id)
    snapshot = graph.get_state(config)
    if not snapshot.next:
        raise RuntimeError("This department is not waiting for approval.")
    payload: dict = {"decision": decision, "note": note}
    if sections_snapshot is not None:
        payload["sections_snapshot"] = sections_snapshot
    if metadata is not None:
        payload["metadata"] = metadata
    if draft is not None:
        payload["draft"] = draft
    graph.invoke(Command(resume=payload), config)
    return graph.get_state(config).values


def return_to_interrupt(ticket_id: str, department_id: str, updates: dict, path: Path | None = None) -> dict:
    """Send a department back to its interrupt after another branch changes the shared state."""
    graph = get_graph(path)
    config = config_for(ticket_id, department_id)
    snapshot = graph.get_state(config)
    if not snapshot.values:
        raise RuntimeError("This department has no approval branch.")
    if snapshot.next:
        graph.update_state(config, updates)
        return graph.get_state(config).values
    graph.update_state(config, updates, as_node="mark_pause")
    graph.invoke(None, config)
    return graph.get_state(config).values


def branch_waiting(ticket_id: str, department_id: str, path: Path | None = None) -> bool:
    graph = get_graph(path)
    snapshot = graph.get_state(config_for(ticket_id, department_id))
    return bool(snapshot.next)
