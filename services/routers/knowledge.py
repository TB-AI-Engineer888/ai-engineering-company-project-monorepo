from __future__ import annotations

import sys
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

_SERVICES_DIR = Path(__file__).resolve().parents[1]
_ROOT = _SERVICES_DIR.parent
_API_DIR = _SERVICES_DIR / "api"
for _path in (str(_ROOT), str(_SERVICES_DIR), str(_API_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from data.pipelines.rag import query as answer_question
from deps import get_current_user
from support_agent.rate_limit import query_limiter

knowledge_router = APIRouter(prefix="/knowledge", tags=["knowledge"])


class KnowledgeQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2000)


@knowledge_router.post("/query")
def knowledge_query(body: KnowledgeQuery, staff: dict = Depends(get_current_user)) -> dict[str, str]:
    if not query_limiter.allow(str(staff.get("uuid") or staff.get("id"))):
        raise HTTPException(status_code=429, detail="Too many knowledge requests. Wait and try again.")
    try:
        answer = answer_question(body.question.strip())
    except Exception as exc:
        raise HTTPException(status_code=503, detail="The knowledge base is unavailable.") from exc
    return {"answer": answer}
