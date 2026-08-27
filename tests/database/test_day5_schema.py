"""Day 5 schema checks: customer_confirmations exists with the constraints
docs/data-model.md specifies as database-enforced, same convention as
tests/database/test_day4_schema.py.
"""

import psycopg
import pytest


def _make_session_and_cart(db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM merchants LIMIT 1")
        (merchant_id,) = cur.fetchone()
        cur.execute("SELECT id FROM agents WHERE status='active' LIMIT 1")
        (agent_id,) = cur.fetchone()
        cur.execute(
            "INSERT INTO customers (merchant_id) VALUES (%s) RETURNING id", (merchant_id,)
        )
        (customer_id,) = cur.fetchone()
        cur.execute(
            "INSERT INTO sessions (customer_id, agent_id, session_token_hash, "
            "status, expires_at) VALUES (%s, %s, %s, 'active', "
            "now() + interval '1 day') RETURNING id",
            (customer_id, agent_id, f"day5-schema-test-{customer_id}"),
        )
        (session_id,) = cur.fetchone()
        cur.execute(
            "INSERT INTO carts (session_id, status) VALUES (%s, 'ACTIVE') RETURNING id",
            (session_id,),
        )
        (cart_id,) = cur.fetchone()
    db_connection.commit()
    return customer_id, session_id, cart_id


def _cleanup(db_connection, customer_id, session_id, cart_id):
    with db_connection.cursor() as cur:
        cur.execute("DELETE FROM customer_confirmations WHERE cart_id = %s", (cart_id,))
        cur.execute("DELETE FROM carts WHERE id = %s", (cart_id,))
        cur.execute("DELETE FROM sessions WHERE id = %s", (session_id,))
        cur.execute("DELETE FROM customers WHERE id = %s", (customer_id,))
    db_connection.commit()


def test_day5_table_exists(db_connection):
    rows = db_connection.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
    ).fetchall()
    existing = {row[0] for row in rows}
    assert "customer_confirmations" in existing


def test_status_check_constraint_rejects_invalid_status(db_connection):
    customer_id, session_id, cart_id = _make_session_and_cart(db_connection)
    try:
        with pytest.raises(psycopg.errors.CheckViolation):
            with db_connection.transaction():
                db_connection.execute(
                    "INSERT INTO customer_confirmations (cart_id, cart_version, "
                    "customer_id, session_id, approved_amount_paise, status, expires_at) "
                    "VALUES (%s, 0, %s, %s, 100, 'BOGUS_STATUS', now() + interval '15 min')",
                    (cart_id, customer_id, session_id),
                )
    finally:
        _cleanup(db_connection, customer_id, session_id, cart_id)


def test_status_check_constraint_accepts_all_four_documented_states(db_connection):
    """ACTIVE, CONSUMED, EXPIRED, SUPERSEDED -- exactly the four states
    docs/data-model.md specifies, no more, no fewer. Each insert uses a
    distinct cart so the partial unique index (one ACTIVE per cart) never
    interferes with this test's own inserts."""
    customer_id, session_id, cart_id = _make_session_and_cart(db_connection)
    cart_ids = [cart_id]
    try:
        for status in ("CONSUMED", "EXPIRED", "SUPERSEDED"):
            with db_connection.cursor() as cur:
                cur.execute(
                    "INSERT INTO carts (session_id, status) VALUES (%s, 'ACTIVE') RETURNING id",
                    (session_id,),
                )
                cart_ids.append(cur.fetchone()[0])
        db_connection.commit()

        for status, cid in zip(("ACTIVE", "CONSUMED", "EXPIRED", "SUPERSEDED"), cart_ids):
            db_connection.execute(
                "INSERT INTO customer_confirmations (cart_id, cart_version, "
                "customer_id, session_id, approved_amount_paise, status, expires_at) "
                "VALUES (%s, 0, %s, %s, 100, %s, now() + interval '15 min')",
                (cid, customer_id, session_id, status),
            )
        db_connection.commit()
    finally:
        with db_connection.cursor() as cur:
            for cid in cart_ids:
                cur.execute("DELETE FROM customer_confirmations WHERE cart_id = %s", (cid,))
                cur.execute("DELETE FROM carts WHERE id = %s", (cid,))
            cur.execute("DELETE FROM sessions WHERE id = %s", (session_id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (customer_id,))
        db_connection.commit()


def test_cart_id_foreign_key_enforced(db_connection):
    customer_id, session_id, _cart_id = _make_session_and_cart(db_connection)
    fake_cart_id = "00000000-0000-0000-0000-000000000000"
    try:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            with db_connection.transaction():
                db_connection.execute(
                    "INSERT INTO customer_confirmations (cart_id, cart_version, "
                    "customer_id, session_id, approved_amount_paise, status, expires_at) "
                    "VALUES (%s, 0, %s, %s, 100, 'ACTIVE', now() + interval '15 min')",
                    (fake_cart_id, customer_id, session_id),
                )
    finally:
        with db_connection.cursor() as cur:
            cur.execute("DELETE FROM carts WHERE session_id = %s", (session_id,))
            cur.execute("DELETE FROM sessions WHERE id = %s", (session_id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (customer_id,))
        db_connection.commit()


def test_one_active_confirmation_per_cart_partial_unique_index_enforced(db_connection):
    customer_id, session_id, cart_id = _make_session_and_cart(db_connection)
    try:
        db_connection.execute(
            "INSERT INTO customer_confirmations (cart_id, cart_version, "
            "customer_id, session_id, approved_amount_paise, status, expires_at) "
            "VALUES (%s, 0, %s, %s, 100, 'ACTIVE', now() + interval '15 min')",
            (cart_id, customer_id, session_id),
        )
        db_connection.commit()

        with pytest.raises(psycopg.errors.UniqueViolation):
            with db_connection.transaction():
                db_connection.execute(
                    "INSERT INTO customer_confirmations (cart_id, cart_version, "
                    "customer_id, session_id, approved_amount_paise, status, expires_at) "
                    "VALUES (%s, 0, %s, %s, 200, 'ACTIVE', now() + interval '15 min')",
                    (cart_id, customer_id, session_id),
                )

        # A second SUPERSEDED row for the same cart is fine -- the unique
        # index is partial (WHERE status = 'ACTIVE'), not a blanket
        # uniqueness rule on cart_id.
        db_connection.execute(
            "INSERT INTO customer_confirmations (cart_id, cart_version, "
            "customer_id, session_id, approved_amount_paise, status, expires_at) "
            "VALUES (%s, 0, %s, %s, 200, 'SUPERSEDED', now() + interval '15 min')",
            (cart_id, customer_id, session_id),
        )
        db_connection.commit()
    finally:
        _cleanup(db_connection, customer_id, session_id, cart_id)
