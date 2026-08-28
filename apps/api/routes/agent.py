"""POST /agent/chat -- the conversational shopping endpoint.

Day 4 change: this endpoint now resolves (or transparently creates) a real
DB-backed session via apps/api/auth.py's `resolve_or_create_session` before
running a turn, instead of trusting a client-supplied session_id (removed
from ChatRequest -- see apps/api/schemas/agent.py). This is what lets
add_to_cart/remove_from_cart/get_cart know whose cart to act on. The token
is optional on the request (chat still works with zero setup, exactly like
Day 3 -- a session is silently created on the first message) but the
*response* always carries whatever's needed to continue: `session_token`
when a new session was created, `cart` whenever a cart exists for this
session after the turn.
"""

import logging

from fastapi import APIRouter, Depends, Header, HTTPException
from groq import APIError
from psycopg import Connection

from apps.api.auth import resolve_or_create_session
from apps.api.db import get_connection
from apps.api.schemas.agent import ChatRequest, ChatResponse
from apps.api.schemas.cart import CartOut
from apps.api.schemas.catalog import ProductOut
from services.agent.llm import GroqLLMProvider, LLMProvider
from services.agent.orchestrator import SessionStore, run_turn
from services.cart import service as cart_service
from services.session.service import SessionContext

logger = logging.getLogger(__name__)

router = APIRouter(tags=["agent"])

# One in-memory store for the process's lifetime -- conversation HISTORY
# only. Session IDENTITY/ownership is the real `sessions` DB table as of
# Day 4 -- see orchestrator.py's module docstring.
_session_store = SessionStore()


def _get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def get_llm_provider() -> LLMProvider:
    """Overridden in tests via app.dependency_overrides -- see
    tests/agent/fakes.py. Constructing GroqLLMProvider() here (not at
    import time) means a missing GROQ_API_KEY only breaks requests
    that actually reach this endpoint, never app startup or unrelated
    routes -- same principle as apps/api/db.py's lazy connections."""
    return GroqLLMProvider()


def get_session_store() -> SessionStore:
    return _session_store


@router.post("/agent/chat", response_model=ChatResponse)
def chat(
    request: ChatRequest,
    authorization: str | None = Header(default=None),
    conn: Connection = Depends(_get_db),
    llm: LLMProvider = Depends(get_llm_provider),
    session_store: SessionStore = Depends(get_session_store),
) -> ChatResponse:
    if not request.message.strip():
        raise HTTPException(status_code=422, detail="message must not be empty")

    session: SessionContext
    new_token: str | None
    session, new_token = resolve_or_create_session(authorization, conn)

    try:
        result = run_turn(
            llm=llm,
            conn=conn,
            session_store=session_store,
            session_id=session.id,
            user_message=request.message,
        )
    except RuntimeError as exc:
        # e.g. GROQ_API_KEY not configured -- a real, expected-in-this-
        # environment failure mode, not a 500-worthy bug.
        raise HTTPException(status_code=503, detail=str(exc))
    except APIError as exc:
        # The LLM provider call itself failed (rate limit, deprecated/
        # unavailable model, auth failure, transient outage, timeout,
        # etc.) -- a real, expected-in-production failure of a
        # third-party dependency, not an application bug. groq.APIError
        # is the base class for every error the installed SDK raises
        # (confirmed by reading its source: AuthenticationError,
        # RateLimitError, NotFoundError, PermissionDeniedError,
        # InternalServerError, APIConnectionError/APITimeoutError all
        # derive from it) -- the same pattern the original Gemini
        # provider used (google.genai.errors.APIError), just a different
        # package. Log the real exception server-side for debugging; the
        # client only ever gets a fixed, safe message -- exc.body/
        # exc.message can contain provider-internal detail that has no
        # reason to reach a customer, per docs/security.md's "no internal
        # detail to the client" discipline applied to the LLM boundary,
        # not just Razorpay.
        logger.error("LLM provider call failed: %s", exc, exc_info=True)
        raise HTTPException(
            status_code=503,
            detail="The shopping assistant is temporarily unavailable. Please try again shortly.",
        )

    cart_out = None
    try:
        cart = cart_service.get_active_cart(conn, session.id)
        # get_active_cart (not create_cart): a plain "hello" with no cart
        # tool involved must not silently spawn an empty cart row.
        if cart is not None:
            cart_out = CartOut.model_validate(cart)
    except Exception:
        # Cart display is a convenience on top of chat, not chat's job --
        # a cart-layer failure here must never take down an otherwise-
        # successful chat response.
        cart_out = None

    return ChatResponse(
        session_id=result.session_id,
        session_token=new_token,
        reply=result.reply,
        products=[ProductOut.model_validate(p) for p in result.products],
        cart=cart_out,
    )
