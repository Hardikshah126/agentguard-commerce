"""POST /agent/chat -- the conversational shopping endpoint.

Public/unauthenticated for Day 3, same as the catalog endpoints (no cart or
payment action reachable through this route, so there is nothing yet that
needs the ownership checks docs/security.md section 2 describes for cart/
checkout -- see the deferral note in services/agent/orchestrator.py).
"""

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection

from apps.api.db import get_connection
from apps.api.schemas.agent import ChatRequest, ChatResponse
from apps.api.schemas.catalog import ProductOut
from services.agent.llm import AnthropicLLMProvider, LLMProvider
from services.agent.orchestrator import SessionStore, run_turn

router = APIRouter(tags=["agent"])

# One in-memory store for the process's lifetime -- see orchestrator.py's
# module docstring for why this isn't the DB-backed sessions table (yet).
_session_store = SessionStore()


def _get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def get_llm_provider() -> LLMProvider:
    """Overridden in tests via app.dependency_overrides -- see
    tests/agent/fakes.py. Constructing AnthropicLLMProvider() here (not at
    import time) means a missing ANTHROPIC_API_KEY only breaks requests
    that actually reach this endpoint, never app startup or unrelated
    routes -- same principle as apps/api/db.py's lazy connections."""
    return AnthropicLLMProvider()


def get_session_store() -> SessionStore:
    return _session_store


@router.post("/agent/chat", response_model=ChatResponse)
def chat(
    request: ChatRequest,
    conn: Connection = Depends(_get_db),
    llm: LLMProvider = Depends(get_llm_provider),
    session_store: SessionStore = Depends(get_session_store),
) -> ChatResponse:
    if not request.message.strip():
        raise HTTPException(status_code=422, detail="message must not be empty")

    try:
        result = run_turn(
            llm=llm,
            conn=conn,
            session_store=session_store,
            session_id=request.session_id,
            user_message=request.message,
        )
    except RuntimeError as exc:
        # e.g. ANTHROPIC_API_KEY not configured -- a real, expected-in-this-
        # environment failure mode, not a 500-worthy bug.
        raise HTTPException(status_code=503, detail=str(exc))

    return ChatResponse(
        session_id=result.session_id,
        reply=result.reply,
        products=[ProductOut.model_validate(p) for p in result.products],
    )
