"""HTTP entry for the support agent. This module only invokes the graph."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, WebSocket
from pydantic import BaseModel, ConfigDict, Field

from support_agent.graph import get_trace, run_support_agent

agent_router = APIRouter(prefix="/agent", tags=["agent"])


class AgentQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(default="", max_length=2000)
    session_id: str = Field(default="", max_length=200)


@agent_router.post("/query")
def agent_query(body: AgentQuery) -> dict[str, str]:
    try:
        result = run_support_agent(body.question, session_id=body.session_id or None)
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="The support agent could not complete this question.",
        ) from None
    if result["error"]:
        raise HTTPException(status_code=400, detail=result["error"])
    return {
        "answer": result["answer"],
        "run_id": result["run_id"],
        "memory_proposal": result.get("memory_proposal") or "",
    }


@agent_router.get("/guardrails/summary")
def guardrail_summary() -> dict:
    from support_agent.harness import summary

    return summary()


@agent_router.websocket("/chat/ws")
async def chat_socket(websocket: WebSocket) -> None:
    from support_agent.chat import handle_chat_socket

    await handle_chat_socket(websocket)


@agent_router.get("/traces/{run_id}")
def read_trace(run_id: str) -> dict:
    trace = get_trace(run_id)
    if trace is None:
        raise HTTPException(status_code=404, detail="No trace exists for that run.")
    return {"run_id": run_id, "nodes": trace}
