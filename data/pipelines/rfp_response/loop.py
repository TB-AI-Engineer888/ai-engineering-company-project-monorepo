"""Generator-evaluator loop. One department does not block the others."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from data.pipelines.rfp_response.evaluators import evaluate_section
from data.pipelines.rfp_response.generators import draft_section

ITERATION_LIMIT = 3


def _workstream_map(handoff: dict) -> list[dict]:
    streams = list(handoff.get("workstreams") or [])
    return [dict(item) for item in streams]


def run_department(
    workstream: dict,
    metadata: dict,
    *,
    limit: int = ITERATION_LIMIT,
    generate=draft_section,
) -> dict:
    department_id = str(workstream["department_id"])
    feedback = ""
    draft = ""
    evaluation: dict = {}
    for iteration in range(1, limit + 1):
        draft = generate(department_id, metadata, workstream, feedback)
        evaluation = evaluate_section(draft, metadata, workstream)
        evaluation["iteration"] = iteration
        if evaluation["overall_pass"]:
            return {
                "department_id": department_id,
                "draft_content": draft,
                "evaluation": evaluation,
                "needs_human_review": False,
                "iterations": iteration,
            }
        feedback = str(evaluation.get("feedback_for_generator") or "")
    evaluation["needs_human_review"] = True
    return {
        "department_id": department_id,
        "draft_content": draft,
        "evaluation": evaluation,
        "needs_human_review": True,
        "iterations": limit,
    }


def generate_and_evaluate(handoff: dict, *, limit: int = ITERATION_LIMIT, generate=draft_section) -> dict:
    """Draft every department from the Part 1 handoff. The PDF is not read."""
    metadata = dict(handoff.get("metadata") or {})
    if handoff.get("contains_phi"):
        metadata["contains_phi"] = True
    streams = _workstream_map(handoff)
    with ThreadPoolExecutor(max_workers=max(1, len(streams))) as pool:
        sections = list(pool.map(lambda stream: run_department(stream, metadata, limit=limit, generate=generate), streams))
    needs_review = [item["department_id"] for item in sections if item["needs_human_review"]]
    status = "needs_human_review" if needs_review else "under_evaluation"
    part_3 = {
        "part": 2,
        "ready_for_part_3": True,
        "ticket_id": handoff.get("ticket_id"),
        "rfp_id": handoff.get("rfp_id"),
        "evaluation_outcome": "needs_human_review" if needs_review else "passed",
        "needs_human_review": needs_review,
        "sections": sections,
    }
    return {"status": status, "sections": sections, "part_3_handoff": part_3}
