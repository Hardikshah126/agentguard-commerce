"""services/session/service.py tests -- real DB, no mocks, same convention
as the rest of this project's test suite.
"""

from datetime import datetime, timedelta, timezone

from services.session.service import create_session, resolve_session


def test_create_session_creates_customer_and_session_row(db_connection):
    raw_token, context = create_session(db_connection)

    assert context.id
    assert context.customer_id
    assert context.agent_id == "urban-kicks-agent-001"
    assert raw_token  # a real opaque token was returned

    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM customers WHERE id = %s", (context.customer_id,))
        assert cur.fetchone() is not None
        cur.execute("SELECT status FROM sessions WHERE id = %s", (context.id,))
        (status,) = cur.fetchone()
        assert status == "active"


def test_create_session_never_stores_the_raw_token(db_connection):
    raw_token, context = create_session(db_connection)

    with db_connection.cursor() as cur:
        cur.execute("SELECT session_token_hash FROM sessions WHERE id = %s", (context.id,))
        (stored_hash,) = cur.fetchone()
    assert stored_hash != raw_token
    assert len(stored_hash) == 64  # sha256 hex digest


def test_resolve_session_with_valid_token_returns_matching_context(db_connection):
    raw_token, created_context = create_session(db_connection)

    resolved = resolve_session(db_connection, raw_token)

    assert resolved is not None
    assert resolved.id == created_context.id
    assert resolved.customer_id == created_context.customer_id


def test_resolve_session_with_invalid_token_returns_none(db_connection):
    assert resolve_session(db_connection, "this-token-was-never-issued") is None


def test_resolve_session_with_empty_token_returns_none(db_connection):
    assert resolve_session(db_connection, "") is None


def test_resolve_session_rejects_expired_session(db_connection):
    raw_token, context = create_session(db_connection)

    # Force this session into the past, bypassing the normal 24h TTL, to
    # test the expiry check deterministically rather than waiting a day.
    with db_connection.cursor() as cur:
        cur.execute(
            "UPDATE sessions SET expires_at = %s WHERE id = %s",
            (datetime.now(timezone.utc) - timedelta(seconds=1), context.id),
        )
    db_connection.commit()

    assert resolve_session(db_connection, raw_token) is None


def test_resolve_session_rejects_closed_session(db_connection):
    raw_token, context = create_session(db_connection)

    with db_connection.cursor() as cur:
        cur.execute("UPDATE sessions SET status = 'closed' WHERE id = %s", (context.id,))
    db_connection.commit()

    assert resolve_session(db_connection, raw_token) is None


def test_each_session_gets_a_distinct_customer(db_connection):
    _, context_a = create_session(db_connection)
    _, context_b = create_session(db_connection)
    assert context_a.customer_id != context_b.customer_id
    assert context_a.id != context_b.id
