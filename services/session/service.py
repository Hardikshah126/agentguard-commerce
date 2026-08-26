"""Session creation and resolution.

Guest-checkout model (docs/security.md section 2, AD-09): no password, no
signup. `create_session` makes a `customers` row and a `sessions` row and
returns a raw bearer token exactly once -- only its SHA-256 hash is ever
stored, matching the documented model precisely ("The raw token is
generated server-side, returned once to the client at session creation,
and never stored raw").

Single-merchant, single-agent MVP (same convention as
services/catalog/search.py's `_get_default_merchant_id`): session creation
resolves the one active seeded agent rather than taking an agent_id
argument from a caller.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import psycopg

SESSION_TTL = timedelta(hours=24)


@dataclass
class SessionContext:
    id: str
    customer_id: str
    agent_id: str


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _get_default_agent_id(conn: psycopg.Connection) -> str:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM agents WHERE status = 'active' ORDER BY created_at LIMIT 1"
        )
        row = cur.fetchone()
    if row is None:
        raise RuntimeError(
            "No active agent found. Has database/seed/seed_day1.py been run?"
        )
    return row[0]


def create_session(
    conn: psycopg.Connection,
    *,
    name: str | None = None,
    email: str | None = None,
) -> tuple[str, SessionContext]:
    """Creates a guest customer + session. Returns (raw_token, context).
    The raw token is only ever available here, at creation time -- callers
    must persist it themselves (it cannot be recovered from the DB)."""
    agent_id = _get_default_agent_id(conn)
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_token(raw_token)
    expires_at = datetime.now(timezone.utc) + SESSION_TTL

    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO customers (merchant_id, name, email) "
                "SELECT id, %s, %s FROM merchants ORDER BY created_at LIMIT 1 "
                "RETURNING id",
                (name, email),
            )
            customer_id = cur.fetchone()[0]

            cur.execute(
                """
                INSERT INTO sessions (customer_id, agent_id, session_token_hash,
                                       status, expires_at)
                VALUES (%s, %s, %s, 'active', %s)
                RETURNING id
                """,
                (customer_id, agent_id, token_hash, expires_at),
            )
            session_id = cur.fetchone()[0]
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return raw_token, SessionContext(
        id=str(session_id), customer_id=str(customer_id), agent_id=agent_id,
    )


def resolve_session(conn: psycopg.Connection, raw_token: str) -> SessionContext | None:
    """Returns the session for a presented bearer token, or None if the
    token is invalid, unknown, closed, or expired -- callers must treat all
    of those identically (an invalid/expired token is not a hint about
    which)."""
    token_hash = _hash_token(raw_token)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, customer_id, agent_id
            FROM sessions
            WHERE session_token_hash = %s
              AND status = 'active'
              AND expires_at > now()
            """,
            (token_hash,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return SessionContext(id=str(row[0]), customer_id=str(row[1]), agent_id=row[2])
