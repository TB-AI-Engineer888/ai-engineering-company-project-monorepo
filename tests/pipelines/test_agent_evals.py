"""Evals for the support-agent graph.

From services/api:

    uv run pytest ../../tests/pipelines/test_agent_evals.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
SERVICES = ROOT / "services"
for _path in (str(ROOT), str(SERVICES)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import START, StateGraph

from data.process.rag import chunk_markdown
from support_agent.graph import (
    EMPTY_QUESTION_ERROR,
    HONEST_ANSWER,
    GraphStructureError,
    SupportState,
    build_support_graph,
    compile_support_graph,
    get_checkpoints,
    get_trace,
    run_support_agent,
    support_graph,
    validate_node_writes,
)
from support_agent.router import agent_router

app = FastAPI()
app.include_router(agent_router)
client = TestClient(app)

POLICY = ROOT / "docs" / "company-knowledge-base" / "healthcore-appointment-policy.en.md"
FEE_QUESTION = "Are Medicare or Medicaid patients charged a no-show fee?"
FEE_FACT = "not charged a no-show fee"


def _fee_chunk() -> dict:
    chunks = chunk_markdown("appointment-policy", POLICY.read_text(encoding="utf-8"))
    return next(chunk for chunk in chunks if FEE_FACT in chunk["text"])


def _names(run_id: str) -> list[str]:
    trace = get_trace(run_id)
    assert trace is not None
    return [step["node"] for step in trace]


def test_empty_question_ends_in_an_error_and_does_not_retrieve(monkeypatch) -> None:
    def fail_retrieve(*_args, **_kwargs):
        raise AssertionError("retrieve must not run")

    monkeypatch.setattr("data.pipelines.rag.retrieve", fail_retrieve)
    result = run_support_agent("   ")
    assert result["error"] == EMPTY_QUESTION_ERROR
    assert _names(result["run_id"]) == ["receive_question", "reject_empty_question"]


def test_retrieve_runs_before_generation_and_query_is_not_called(monkeypatch) -> None:
    calls: list[str] = []

    def retrieve(_question, **_kwargs):
        calls.append("retrieve")
        return [
            {
                "text": "Blue Cross Blue Shield",
                "source_document": "insurance-coverage",
                "section": "United States",
                "chunk_index": 0,
            }
        ]

    def generate_answer(_question, context):
        calls.append("generate")
        return context[0]["text"]

    def query(_question):
        raise AssertionError("query() must not run inside the graph")

    monkeypatch.setattr("data.pipelines.rag.retrieve", retrieve)
    monkeypatch.setattr("data.pipelines.rag.generate_answer", generate_answer)
    monkeypatch.setattr("data.pipelines.rag.query", query)
    result = run_support_agent("Which commercial insurers does HealthCore accept in the United States?")
    assert calls == ["retrieve", "generate"]
    assert result["answer"] == "Blue Cross Blue Shield"
    assert _names(result["run_id"]) == ["receive_question", "retrieve_context", "generate"]


def test_no_context_above_threshold_answers_honestly(monkeypatch) -> None:
    monkeypatch.setattr("data.pipelines.rag.retrieve", lambda *_args, **_kwargs: [])

    def fail_generate(*_args, **_kwargs):
        raise AssertionError("generate_answer must not run on empty context")

    monkeypatch.setattr("data.pipelines.rag.generate_answer", fail_generate)
    result = run_support_agent("What is the capital of France?")
    assert result["answer"] == HONEST_ANSWER
    assert result["error"] == ""
    assert "Paris" not in result["answer"]
    assert _names(result["run_id"]) == ["receive_question", "retrieve_context", "honest_no_context"]


def test_answer_stays_grounded_in_the_appointment_policy(monkeypatch) -> None:
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    chunk = _fee_chunk()
    assert FEE_FACT in POLICY.read_text(encoding="utf-8")
    monkeypatch.setattr("data.pipelines.rag.retrieve", lambda *_args, **_kwargs: [chunk])
    result = run_support_agent(FEE_QUESTION)
    assert FEE_FACT in result["answer"]
    assert "Paris" not in result["answer"]
    trace = get_trace(result["run_id"])
    assert trace is not None
    assert [step["node"] for step in trace] == ["receive_question", "retrieve_context", "generate"]
    retrieved = trace[1]["output"]["retrieval"][0]
    assert retrieved["source_document"] == "appointment-policy"
    assert FEE_FACT in retrieved["text"]
    history = get_checkpoints(result["run_id"])
    assert len(history) >= 2
    saved = support_graph.get_state({"configurable": {"thread_id": result["run_id"]}})
    assert FEE_FACT in saved.values["answer"]


def test_compile_rejects_an_unconnected_node() -> None:
    builder = build_support_graph()
    builder.add_node("orphan", lambda state: {})
    try:
        compile_support_graph(builder, checkpointer=MemorySaver())
    except GraphStructureError as exc:
        message = str(exc)
    else:
        raise AssertionError("an unconnected node must fail compilation")
    assert "unconnected node" in message
    assert "orphan" in message


def test_compile_rejects_an_edge_to_an_unknown_node() -> None:
    builder = StateGraph(SupportState)
    builder.add_node("only", lambda state: {})
    builder.add_edge(START, "only")
    builder.add_edge("only", "missing")
    try:
        builder.compile()
    except ValueError as exc:
        message = str(exc)
    else:
        raise AssertionError("an edge to a missing node must fail compilation")
    assert "unknown node" in message
    assert "missing" in message


def test_compile_rejects_a_mistyped_state_field() -> None:
    try:
        validate_node_writes("generate", {"conversation_history"})
    except GraphStructureError as exc:
        message = str(exc)
    else:
        raise AssertionError("a field outside the state schema must fail compilation")
    assert "conversation_history" in message
    assert "not in the state schema" in message


def test_interrupted_run_can_be_resumed(monkeypatch) -> None:
    monkeypatch.setattr(
        "data.pipelines.rag.retrieve",
        lambda *_args, **_kwargs: [
            {
                "text": "Marcus Reid",
                "source_document": "referral-process",
                "section": "Escalation",
                "chunk_index": 0,
            }
        ],
    )
    monkeypatch.setattr(
        "data.pipelines.rag.generate_answer",
        lambda _question, context: context[0]["text"],
    )
    graph = compile_support_graph(
        build_support_graph(),
        checkpointer=MemorySaver(),
        interrupt_before=["generate"],
    )
    config = {"configurable": {"thread_id": "resume-eval"}}
    paused = graph.invoke({"question": "Who receives a stalled referral?"}, config)
    assert graph.get_state(config).next == ("generate",)
    assert not paused.get("answer")
    finished = graph.invoke(None, config)
    assert finished["answer"] == "Marcus Reid"


def test_endpoint_returns_the_graph_answer_and_a_queryable_trace(monkeypatch) -> None:
    monkeypatch.setattr(
        "data.pipelines.rag.retrieve",
        lambda *_args, **_kwargs: [{"text": "11 days", "source_document": "referral-process", "chunk_index": 0}],
    )
    monkeypatch.setattr("data.pipelines.rag.generate_answer", lambda _question, context: context[0]["text"])
    response = client.post("/agent/query", json={"question": "What is the referral average?"})
    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "11 days"
    trace = client.get(f"/agent/traces/{body['run_id']}")
    assert trace.status_code == 200
    assert [step["node"] for step in trace.json()["nodes"]] == [
        "receive_question",
        "retrieve_context",
        "generate",
    ]


def test_endpoint_reports_an_empty_question_without_a_stack_trace() -> None:
    response = client.post("/agent/query", json={"question": ""})
    assert response.status_code == 400
    assert response.json()["detail"] == EMPTY_QUESTION_ERROR
    assert "Traceback" not in response.text


def test_endpoint_hides_a_node_failure() -> None:
    # Patched inside the request by replacing the symbol the node imports.
    import data.pipelines.rag as rag

    original = rag.retrieve

    def explode(*_args, **_kwargs):
        raise RuntimeError("Traceback secret /tmp/internal.py")

    rag.retrieve = explode
    try:
        response = client.post("/agent/query", json={"question": "Is there a no-show fee?"})
    finally:
        rag.retrieve = original
    assert response.status_code == 503
    assert response.json()["detail"] == "The support agent could not complete this question."
    assert "secret" not in response.text
    assert "Traceback" not in response.text
    assert "internal.py" not in response.text


def test_router_does_not_call_the_rag_functions() -> None:
    source = (SERVICES / "support_agent" / "router.py").read_text(encoding="utf-8")
    assert "run_support_agent(" in source
    assert "retrieve" not in source
    assert "generate_answer" not in source
    assert "data.pipelines" not in source  
