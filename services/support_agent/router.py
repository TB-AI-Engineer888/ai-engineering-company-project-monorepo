"""HTTP entry for the support agent. This module only invokes the graph."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, WebSocket
from pydantic import BaseModel, ConfigDict, Field

_API_DIR = Path(__file__).resolve().parents[1] / "api"
if str(_API_DIR) not in sys.path:
    sys.path.append(str(_API_DIR))

from deps import get_current_user
from support_agent.graph import get_trace, run_support_agent
from support_agent.rate_limit import query_limiter

logger = logging.getLogger("healthcore.agent")
agent_router = APIRouter(prefix="/agent", tags=["agent"])


class AgentQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(default="", max_length=2000)
    session_id: str = Field(default="", max_length=200)


@agent_router.post("/query")
def agent_query(body: AgentQuery, staff: dict = Depends(get_current_user)) -> dict[str, str]:
    logger.info("agent query accepted staff_id=%s", staff.get("uuid"))
    if not query_limiter.allow(str(staff.get("uuid") or staff.get("id"))):
        raise HTTPException(status_code=429, detail="Too many agent requests. Wait and try again.")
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
def guardrail_summary(_staff: dict = Depends(get_current_user)) -> dict:
    from support_agent.harness import summary

    return summary()


@agent_router.websocket("/chat/ws")
async def chat_socket(websocket: WebSocket) -> None:
    from support_agent.chat import handle_chat_socket

    await handle_chat_socket(websocket)


@agent_router.get("/traces/{run_id}")
def read_trace(run_id: str, _staff: dict = Depends(get_current_user)) -> dict:
    trace = get_trace(run_id)
    if trace is None:
        raise HTTPException(status_code=404, detail="No trace exists for that run.")
    return {"run_id": run_id, "nodes": trace}
