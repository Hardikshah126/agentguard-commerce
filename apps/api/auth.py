"""Session-resolution dependencies for FastAPI routes.

Two variants, both built on services/session/service.py:
  - `require_session`: mandatory. No/invalid token -> 401. Used by every
    cart endpoint (apps/api/routes/cart.py) -- "All cart endpoints must
    require the session bearer token."
  - `resolve_or_create_session`: optional. A valid token is reused; a
    missing one transparently creates a new guest session (mirroring how
    services/agent/orchestrator.py's SessionStore already auto-creates an
    in-memory conversation key when none is given). Used only by
    POST /agent/chat, so a customer can start chatting with zero setup
    while still getting a real, ownership-capable session from message
    one -- see apps/api/routes/agent.py for where the resulting token is
    returned to the caller.

Neither variant trusts a client-supplied session_id/customer_id for
authorization (AD-09) -- the only input is the bearer token itself.
"""

import hmac

from fastapi import Depends, Header, HTTPException
from psycopg import Connection

from apps.api.config import get_settings
from apps.api.db import get_connection
from services.session.service import SessionContext, create_session, resolve_session


def _get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def _extract_bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return token


def require_session(
    authorization: str | None = Header(default=None),
    conn: Connection = Depends(_get_db),
) -> SessionContext:
    token = _extract_bearer_token(authorization)
    if token is None:
        raise HTTPException(status_code=401, detail="missing session token")
    context = resolve_session(conn, token)
    if context is None:
        raise HTTPException(status_code=401, detail="invalid or expired session token")
    return context


def resolve_or_create_session(
    authorization: str | None = Header(default=None),
    conn: Connection = Depends(_get_db),
) -> tuple[SessionContext, str | None]:
    """Returns (context, new_raw_token). new_raw_token is non-None only when
    a fresh session was created (no valid token was presented) -- the
    caller (apps/api/routes/agent.py) must return it to the client, since
    it's the only chance to do so; it cannot be recovered later."""
    token = _extract_bearer_token(authorization)
    if token is not None:
        context = resolve_session(conn, token)
        if context is not None:
            return context, None
        # An invalid/expired token was presented -- fall through to
        # issuing a fresh session rather than hard-failing the chat
        # request, consistent with chat's "zero setup" auto-create
        # behavior. The stale token is simply replaced.

    raw_token, context = create_session(conn)
    return context, raw_token


def require_merchant(authorization: str | None = Header(default=None)) -> None:
    """Day 11: the merchant dashboard's auth gate (apps/api/routes/
    dashboard.py). NOT a variant of require_session above -- a session
    token authenticates one customer against their own cart/order
    (ownership-checked per-resource); the dashboard shows merchant-wide
    data across every customer, which a customer session has no legitimate
    reason to see. Compares the presented bearer token against
    Settings.dashboard_token with hmac.compare_digest (constant-time, same
    discipline this codebase already applies to Razorpay's own signature
    checks via razorpay.Utility) -- both "no token configured" and "wrong
    token" return the identical 401, so an unauthenticated caller cannot
    distinguish a misconfigured deployment from a bad guess (docs/
    security.md: reject, don't explain)."""
    settings = get_settings()
    token = _extract_bearer_token(authorization)
    if not token or not settings.dashboard_token or not hmac.compare_digest(
        token, settings.dashboard_token
    ):
        raise HTTPException(status_code=401, detail="invalid or missing dashboard token")
