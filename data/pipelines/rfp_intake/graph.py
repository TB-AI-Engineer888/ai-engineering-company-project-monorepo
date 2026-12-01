"""Dedicated rfp_intake graph. It is not attached to another agent."""

from __future__ import annotations

import operator
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

from data.pipelines.rfp_intake.classifier import classify_markdown
from data.pipelines.rfp_intake.departments import DEPARTMENT_IDS
from data.pipelines.rfp_intake.metadata_extract import extract_metadata
from data.pipelines.rfp_intake.synthesizer import synthesize
from data.pipelines.rfp_intake.workers import analyze_department, department_extract


class IntakeState(TypedDict):
    redacted_markdown: str
    contains_phi: bool
    classification: dict
    metadata: dict
    departments: list[str]
    extracts: dict[str, list[str]]
    unrecognized_departments: list[str]
    worker_outputs: Annotated[list[dict], operator.add]
    summary: str
    conflicts: list[str]
    handoff: dict
    status: str


def _classify(state: IntakeState) -> dict:
    classification = classify_markdown(state["redacted_markdown"])
    metadata = extract_metadata(state["redacted_markdown"], is_rfp=bool(classification["is_rfp"]))
    return {"classification": classification, "metadata": metadata}


def _route(state: IntakeState) -> str:
    if state["classification"]["is_rfp"]:
        return "orchestrate"
    return "discard"


def _orchestrate(state: IntakeState) -> dict:
    text = state["redacted_markdown"]
    departments = list(DEPARTMENT_IDS)
    extracts = {department_id: department_extract(text, department_id) for department_id in departments}
    unrecognized = list(state["metadata"].get("unrecognized_departments") or [])
    return {
        "departments": departments,
        "extracts": extracts,
        "unrecognized_departments": unrecognized,
    }


def _worker(department_id: str):
    def run(state: IntakeState) -> dict:
        if department_id not in state.get("departments", []):
            return {"worker_outputs": []}
        result = analyze_department(
            department_id,
            state["metadata"],
            state["extracts"].get(department_id, []),
            state["contains_phi"],
        )
        return {"worker_outputs": [result]}

    run.__name__ = f"{department_id}_worker"
    return run


def _synthesize(state: IntakeState) -> dict:
    result = synthesize(state["worker_outputs"], state.get("unrecognized_departments") or [])
    return {"summary": result["summary"], "conflicts": result["conflicts"]}


def _handoff(state: IntakeState) -> dict:
    order = {"revenue": 0, "clinical": 1, "compliance": 2}
    sections = []
    for output in sorted(state["worker_outputs"], key=lambda item: order.get(str(item["department_id"]), 9)):
        sections.append(
            {
                "department_id": output["department_id"],
                "department": output["department"],
                "contact_name": output["contact_name"],
                "contact_role": output["contact_role"],
                "key_aspects": output["key_aspects"],
                "open_questions": output["open_questions"],
                "contains_phi": output["contains_phi"],
            }
        )
    payload = {
        "part": 1,
        "ready_for_part_2": True,
        "part_2_starts_at": "drafting",
        "metadata": state["metadata"],
        "workstreams": sections,
        "sales_summary": state["summary"],
        "conflicts": state["conflicts"],
        "unrecognized_departments": state.get("unrecognized_departments") or [],
        "contains_phi": state["contains_phi"],
    }
    return {"handoff": payload, "status": "intake_complete"}


def _discard(state: IntakeState) -> dict:
    return {
        "status": "discarded",
        "summary": str(state["classification"]["reason"]),
        "conflicts": [],
        "handoff": {},
        "worker_outputs": [],
    }


def build_graph():
    graph = StateGraph(IntakeState)
    graph.add_node("classify", _classify)
    graph.add_node("orchestrate", _orchestrate)
    graph.add_node("revenue_worker", _worker("revenue"))
    graph.add_node("clinical_worker", _worker("clinical"))
    graph.add_node("compliance_worker", _worker("compliance"))
    graph.add_node("synthesize", _synthesize)
    graph.add_node("handoff", _handoff)
    graph.add_node("discard", _discard)
    graph.add_edge(START, "classify")
    graph.add_conditional_edges("classify", _route, {"orchestrate": "orchestrate", "discard": "discard"})
    graph.add_edge("orchestrate", "revenue_worker")
    graph.add_edge("orchestrate", "clinical_worker")
    graph.add_edge("orchestrate", "compliance_worker")
    graph.add_edge("revenue_worker", "synthesize")
    graph.add_edge("clinical_worker", "synthesize")
    graph.add_edge("compliance_worker", "synthesize")
    graph.add_edge("synthesize", "handoff")
    graph.add_edge("handoff", END)
    graph.add_edge("discard", END)
    return graph.compile()


intake_graph = build_graph()


def run_intake(redacted_markdown: str, contains_phi: bool) -> IntakeState:
    return intake_graph.invoke(
        {
            "redacted_markdown": redacted_markdown,
            "contains_phi": contains_phi,
            "classification": {},
            "metadata": {},
            "departments": [],
            "extracts": {},
            "unrecognized_departments": [],
            "worker_outputs": [],
            "summary": "",
            "conflicts": [],
            "handoff": {},
            "status": "analyzing",
        }
    )
