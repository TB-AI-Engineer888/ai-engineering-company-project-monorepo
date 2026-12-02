"""Evals for the support-agent graph.

From services/api:

    uv run pytest ../../tests/pipelines/test_agent_evals.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
SERVICES = ROOT / "services"
for _path in (str(ROOT), str(SERVICES), str(ROOT / "services" / "api"), str(ROOT / "tests" / "pipelines")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

os.environ.setdefault("SECRET_KEY", "agent-eval-test-secret")
os.environ.setdefault("ACCESS_TOKEN_EXPIRE_MINUTES", "30")
os.environ.setdefault("TINYDB_PATH", str(Path(tempfile.mkdtemp()) / "tinydb.json"))

from mcp_harness import CompanyMcp

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import START, StateGraph

from data.process.rag import chunk_markdown
from support_agent.graph import (
    EMPTY_QUESTION_ERROR,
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

from security import create_access_token
from users import create_user

_STAFF = create_user("agent.eval@healthcore.test", "correct-horse")
_AUTH = {"Authorization": f"Bearer {create_access_token(_STAFF['id'])}"}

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


def test_out_of_domain_trivia_redirects_to_healthcore(monkeypatch) -> None:
    def fail_retrieve(*_args, **_kwargs):
        raise AssertionError("retrieve must not run")

    monkeypatch.setattr("data.pipelines.rag.retrieve", fail_retrieve)

    def fail_generate(*_args, **_kwargs):
        raise AssertionError("generate_answer must not run")

    monkeypatch.setattr("data.pipelines.rag.generate_answer", fail_generate)
    result = run_support_agent("What is the capital of France?")
    assert result["error"] == ""
    assert "Paris is the capital of France." in result["answer"]
    assert "HealthCore" in result["answer"]
    assert result["answer"].endswith(
        "I can help with HealthCore appointment policy, incident tickets, and supply stock."
    )
    assert _names(result["run_id"]) == []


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
    response = client.post("/agent/query", json={"question": "What is the referral average?"}, headers=_AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "11 days"
    trace = client.get(f"/agent/traces/{body['run_id']}", headers=_AUTH)
    assert trace.status_code == 200
    assert [step["node"] for step in trace.json()["nodes"]] == [
        "receive_question",
        "retrieve_context",
        "generate",
    ]


def test_endpoint_reports_an_empty_question_without_a_stack_trace() -> None:
    response = client.post("/agent/query", json={"question": ""}, headers=_AUTH)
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
        response = client.post("/agent/query", json={"question": "Is there a no-show fee?"}, headers=_AUTH)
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
    assert "incident_routes" not in source
    assert "load_product_rows" not in source


def _fail_retrieve(*_args, **_kwargs):
    raise AssertionError("retrieve must not run")


def test_ticket_question_reads_the_incident_api_and_skips_the_rag(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("INCIDENTS_DB", str(tmp_path / "incidents.sqlite"))
    api_dir = str(ROOT / "services" / "api")
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)
    from incident_routes import router as incident_router
    from incident_store import connect, create_incident

    connection = connect()
    try:
        created = create_incident(
            connection,
            {
                "title": "Check-in delay",
                "description": "The front desk could not confirm the appointment.",
                "category": "patient_experience",
                "status": "open",
                "origin": "customer",
                "branch": "miami_brickell",
            },
        )
        connection.commit()
    finally:
        connection.close()
    assert created is not None
    ticket_app = FastAPI()
    ticket_app.include_router(incident_router)
    listed = TestClient(ticket_app).get(f"/api/incidents/{created['id']}")
    assert listed.status_code == 200
    assert listed.json()["status"] == "open"
    assert listed.json()["origin"] == "customer"

    monkeypatch.setattr("data.pipelines.rag.retrieve", _fail_retrieve)
    monkeypatch.setattr("support_agent.tickets._read_tickets", _fail_retrieve)
    with CompanyMcp(tmp_path / "incidents.sqlite") as server:
        monkeypatch.setenv("MCP_SERVER_URL", f"{server.base}/mcp")
        monkeypatch.setenv("MCP_ACCESS_TOKEN", server.token("incidents:read"))
        result = run_support_agent(f"What is the status of ticket {created['id']}?")
        assert "tool=get_incident client=eval-user result=ok" in server.log_text()
    assert created["status"] in result["answer"]
    assert created["id"] in result["answer"]
    assert "customer" in result["answer"]
    assert "patient_experience" in result["answer"]
    assert "I couldn't confirm" not in result["answer"]
    assert _names(result["run_id"]) == ["receive_question", "lookup_ticket", "answer_from_ticket"]
    trace = get_trace(result["run_id"])
    assert trace is not None
    assert trace[1]["output"]["tickets"][0]["status"] == "open"
    assert trace[1]["output"]["tickets"][0]["source"] == "customer"


def test_policy_question_uses_the_rag_and_not_the_ticket_tool(monkeypatch) -> None:
    def fail_tickets(*_args, **_kwargs):
        raise AssertionError("the ticket tool must not run")

    monkeypatch.setattr("support_agent.mcp_client._read_tickets_via_mcp", fail_tickets)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    chunk = _fee_chunk()
    monkeypatch.setattr("data.pipelines.rag.retrieve", lambda *_args, **_kwargs: [chunk])
    result = run_support_agent(FEE_QUESTION)
    assert FEE_FACT in result["answer"]
    assert _names(result["run_id"]) == ["receive_question", "retrieve_context", "generate"]


def test_missing_ticket_uses_the_honest_fallback(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("INCIDENTS_DB", str(tmp_path / "incidents.sqlite"))
    monkeypatch.setattr("data.pipelines.rag.retrieve", _fail_retrieve)
    with CompanyMcp(tmp_path / "incidents.sqlite") as server:
        monkeypatch.setenv("MCP_SERVER_URL", f"{server.base}/mcp")
        monkeypatch.setenv("MCP_ACCESS_TOKEN", server.token("incidents:read"))
        result = run_support_agent("What is the status of ticket 482?")
        assert "tool=get_incident client=eval-user result=not_found" in server.log_text()
    assert result["answer"] == "I couldn't confirm that ticket's status right now"
    assert result["error"] == ""
    assert "open" not in result["answer"]
    assert _names(result["run_id"]) == ["receive_question", "lookup_ticket", "ticket_unavailable"]


def test_ticket_tool_timeout_uses_the_honest_fallback(monkeypatch) -> None:
    import time

    from support_agent import tickets

    assert tickets.TICKET_TIMEOUT_SECONDS == 5

    def too_slow(_query):
        time.sleep(1)
        return []

    monkeypatch.setattr("support_agent.mcp_client._read_tickets_via_mcp", too_slow)
    monkeypatch.setattr(tickets, "TICKET_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr("data.pipelines.rag.retrieve", _fail_retrieve)
    result = run_support_agent("What is the status of ticket 482?")
    assert result["answer"] == tickets.TICKET_UNAVAILABLE
    assert _names(result["run_id"]) == ["receive_question", "lookup_ticket", "ticket_unavailable"]


def test_ticket_and_policy_question_uses_both_sources(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("INCIDENTS_DB", str(tmp_path / "incidents.sqlite"))
    api_dir = str(ROOT / "services" / "api")
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)
    from incident_store import connect, create_incident

    connection = connect()
    try:
        created = create_incident(
            connection,
            {
                "title": "Billing hold",
                "description": "A claim is waiting on the payer.",
                "category": "billing_error",
                "status": "in_progress",
                "origin": "internal",
                "branch": "central",
            },
        )
        connection.commit()
    finally:
        connection.close()
    assert created is not None
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    chunk = _fee_chunk()
    monkeypatch.setattr("data.pipelines.rag.retrieve", lambda *_args, **_kwargs: [chunk])
    with CompanyMcp(tmp_path / "incidents.sqlite") as server:
        monkeypatch.setenv("MCP_SERVER_URL", f"{server.base}/mcp")
        monkeypatch.setenv("MCP_ACCESS_TOKEN", server.token("incidents:read"))
        result = run_support_agent(
            f"What is the status of ticket {created['id']}, and are Medicare patients charged a no-show fee?"
        )
    assert created["status"] in result["answer"]
    assert FEE_FACT in result["answer"]
    assert _names(result["run_id"]) == [
        "receive_question",
        "lookup_ticket",
        "retrieve_context",
        "generate",
    ]


def test_stock_question_uses_the_inventory_tool_and_skips_the_rag(monkeypatch) -> None:
    from support_agent import inventory

    assert inventory.INVENTORY_TIMEOUT_SECONDS == 5
    monkeypatch.delenv("INVENTORY_ACCESS_TOKEN", raising=False)
    monkeypatch.setattr("data.pipelines.rag.retrieve", _fail_retrieve)
    result = run_support_agent("Do we have stock of nitrile gloves?")
    assert result["answer"] == inventory.INVENTORY_UNAVAILABLE
    assert "55" not in result["answer"]
    assert _names(result["run_id"]) == [
        "receive_question",
        "lookup_inventory",
        "inventory_unavailable",
    ]


def test_ticket_and_inventory_tools_stay_separate() -> None:
    ticket_source = (SERVICES / "support_agent" / "tickets.py").read_text(encoding="utf-8")
    inventory_source = (SERVICES / "support_agent" / "inventory.py").read_text(encoding="utf-8")
    assert "get_one" in ticket_source
    assert "get_incidents" in ticket_source
    for banned in ("create_incident", "update_incident_status", "post_incident", "patch_status"):
        assert banned not in ticket_source
    assert "load_product_rows" in inventory_source
    assert "INVENTORY_ACCESS_TOKEN" in inventory_source
    assert "create_product" not in inventory_source
    assert "session.add" not in inventory_source
    assert "lookup_inventory" not in ticket_source
    assert "get_one" not in inventory_source


def test_graph_reads_tickets_and_stock_through_mcp() -> None:
    source = (SERVICES / "support_agent" / "graph.py").read_text(encoding="utf-8")
    assert "read_tickets_via_mcp" in source
    assert "read_inventory_via_mcp" in source
    for banned in ("read_tickets(", "read_inventory(", "get_one", "get_incidents", "incident_routes", "load_product_rows"):
        assert banned not in source 
