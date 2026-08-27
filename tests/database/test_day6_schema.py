"""Day 6 schema checks: guard_decisions and orders exist with the
constraints docs/data-model.md specifies as database-enforced, same
convention as tests/database/test_day4_schema.py / test_day5_schema.py.
"""

import psycopg
import pytest


def _make_session_cart_and_confirmation(db_connection):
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
            (customer_id, agent_id, f"day6-schema-test-{customer_id}"),
        )
        (session_id,) = cur.fetchone()
        cur.execute(
            "INSERT INTO carts (session_id, status) VALUES (%s, 'ACTIVE') RETURNING id",
            (session_id,),
        )
        (cart_id,) = cur.fetchone()
        cur.execute(
            "INSERT INTO customer_confirmations (cart_id, cart_version, customer_id, "
            "session_id, approved_amount_paise, status, expires_at) "
            "VALUES (%s, 0, %s, %s, 100, 'ACTIVE', now() + interval '15 min') RETURNING id",
            (cart_id, customer_id, session_id),
        )
        (confirmation_id,) = cur.fetchone()
    db_connection.commit()
    return merchant_id, agent_id, customer_id, session_id, cart_id, confirmation_id


def _cleanup(db_connection, customer_id, session_id, cart_id):
    with db_connection.cursor() as cur:
        cur.execute("DELETE FROM orders WHERE cart_id = %s", (cart_id,))
        cur.execute("DELETE FROM guard_decisions WHERE cart_id = %s", (cart_id,))
        cur.execute("DELETE FROM customer_confirmations WHERE cart_id = %s", (cart_id,))
        cur.execute("DELETE FROM carts WHERE id = %s", (cart_id,))
        cur.execute("DELETE FROM sessions WHERE id = %s", (session_id,))
        cur.execute("DELETE FROM customers WHERE id = %s", (customer_id,))
    db_connection.commit()


def test_day6_tables_exist(db_connection):
    rows = db_connection.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
    ).fetchall()
    existing = {row[0] for row in rows}
    for expected in ("guard_decisions", "orders"):
        assert expected in existing, f"missing table: {expected}"


def test_guard_decisions_decision_check_constraint_rejects_invalid_value(db_connection):
    merchant_id, agent_id, customer_id, session_id, cart_id, _confirmation_id = (
        _make_session_cart_and_confirmation(db_connection)
    )
    try:
        with pytest.raises(psycopg.errors.CheckViolation):
            with db_connection.transaction():
                db_connection.execute(
                    "INSERT INTO guard_decisions (session_id, cart_id, cart_version, "
                    "agent_id, customer_id, authoritative_amount_paise, decision, "
                    "checks, idempotency_key) VALUES (%s, %s, 0, %s, %s, 100, "
                    "'MAYBE', '{}', 'schema-test-key-1')",
                    (session_id, cart_id, agent_id, customer_id),
                )
    finally:
        _cleanup(db_connection, customer_id, session_id, cart_id)


def test_guard_decisions_idempotency_key_unique_constraint_enforced(db_connection):
    merchant_id, agent_id, customer_id, session_id, cart_id, _confirmation_id = (
        _make_session_cart_and_confirmation(db_connection)
    )
    try:
        db_connection.execute(
            "INSERT INTO guard_decisions (session_id, cart_id, cart_version, "
            "agent_id, customer_id, authoritative_amount_paise, decision, "
            "checks, idempotency_key) VALUES (%s, %s, 0, %s, %s, 100, "
            "'ALLOW', '{}', 'schema-test-duplicate-key')",
            (session_id, cart_id, agent_id, customer_id),
        )
        db_connection.commit()

        with pytest.raises(psycopg.errors.UniqueViolation):
            with db_connection.transaction():
                db_connection.execute(
                    "INSERT INTO guard_decisions (session_id, cart_id, cart_version, "
                    "agent_id, customer_id, authoritative_amount_paise, decision, "
                    "checks, idempotency_key) VALUES (%s, %s, 0, %s, %s, 200, "
                    "'BLOCK', '{}', 'schema-test-duplicate-key')",
                    (session_id, cart_id, agent_id, customer_id),
                )
    finally:
        _cleanup(db_connection, customer_id, session_id, cart_id)


def test_guard_decisions_cart_id_foreign_key_enforced(db_connection):
    merchant_id, agent_id, customer_id, session_id, cart_id, _confirmation_id = (
        _make_session_cart_and_confirmation(db_connection)
    )
    fake_cart_id = "00000000-0000-0000-0000-000000000000"
    try:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            with db_connection.transaction():
                db_connection.execute(
                    "INSERT INTO guard_decisions (session_id, cart_id, cart_version, "
                    "agent_id, customer_id, authoritative_amount_paise, decision, "
                    "checks, idempotency_key) VALUES (%s, %s, 0, %s, %s, 100, "
                    "'ALLOW', '{}', 'schema-test-fk-key')",
                    (session_id, fake_cart_id, agent_id, customer_id),
                )
    finally:
        _cleanup(db_connection, customer_id, session_id, cart_id)


def test_orders_status_check_constraint_rejects_invalid_value(db_connection):
    merchant_id, agent_id, customer_id, session_id, cart_id, confirmation_id = (
        _make_session_cart_and_confirmation(db_connection)
    )
    with db_connection.cursor() as cur:
        cur.execute(
            "INSERT INTO guard_decisions (session_id, cart_id, cart_version, "
            "agent_id, customer_id, authoritative_amount_paise, decision, "
            "checks, idempotency_key) VALUES (%s, %s, 0, %s, %s, 100, "
            "'ALLOW', '{}', 'schema-test-orders-status-key') RETURNING id",
            (session_id, cart_id, agent_id, customer_id),
        )
        (guard_decision_id,) = cur.fetchone()
    db_connection.commit()

    try:
        with pytest.raises(psycopg.errors.CheckViolation):
            with db_connection.transaction():
                db_connection.execute(
                    "INSERT INTO orders (merchant_id, customer_id, cart_id, "
                    "confirmation_id, guard_decision_id, amount_paise, status) "
                    "VALUES (%s, %s, %s, %s, %s, 100, 'SHIPPED')",
                    (merchant_id, customer_id, cart_id, confirmation_id, guard_decision_id),
                )
    finally:
        _cleanup(db_connection, customer_id, session_id, cart_id)


def test_orders_razorpay_order_id_unique_constraint_enforced(db_connection):
    merchant_id, agent_id, customer_id, session_id, cart_id, confirmation_id = (
        _make_session_cart_and_confirmation(db_connection)
    )
    with db_connection.cursor() as cur:
        cur.execute(
            "INSERT INTO guard_decisions (session_id, cart_id, cart_version, "
            "agent_id, customer_id, authoritative_amount_paise, decision, "
            "checks, idempotency_key) VALUES (%s, %s, 0, %s, %s, 100, "
            "'ALLOW', '{}', 'schema-test-orders-unique-key-1') RETURNING id",
            (session_id, cart_id, agent_id, customer_id),
        )
        (guard_decision_id_1,) = cur.fetchone()
        cur.execute(
            "INSERT INTO guard_decisions (session_id, cart_id, cart_version, "
            "agent_id, customer_id, authoritative_amount_paise, decision, "
            "checks, idempotency_key) VALUES (%s, %s, 0, %s, %s, 100, "
            "'ALLOW', '{}', 'schema-test-orders-unique-key-2') RETURNING id",
            (session_id, cart_id, agent_id, customer_id),
        )
        (guard_decision_id_2,) = cur.fetchone()
    db_connection.commit()

    try:
        db_connection.execute(
            "INSERT INTO orders (merchant_id, customer_id, cart_id, confirmation_id, "
            "guard_decision_id, amount_paise, status, razorpay_order_id) "
            "VALUES (%s, %s, %s, %s, %s, 100, 'PENDING_PAYMENT', 'order_dup_test')",
            (merchant_id, customer_id, cart_id, confirmation_id, guard_decision_id_1),
        )
        db_connection.commit()

        with pytest.raises(psycopg.errors.UniqueViolation):
            with db_connection.transaction():
                db_connection.execute(
                    "INSERT INTO orders (merchant_id, customer_id, cart_id, confirmation_id, "
                    "guard_decision_id, amount_paise, status, razorpay_order_id) "
                    "VALUES (%s, %s, %s, %s, %s, 100, 'PENDING_PAYMENT', 'order_dup_test')",
                    (merchant_id, customer_id, cart_id, confirmation_id, guard_decision_id_2),
                )
    finally:
        _cleanup(db_connection, customer_id, session_id, cart_id)


def test_orders_guard_decision_id_foreign_key_enforced(db_connection):
    merchant_id, agent_id, customer_id, session_id, cart_id, confirmation_id = (
        _make_session_cart_and_confirmation(db_connection)
    )
    fake_guard_decision_id = "00000000-0000-0000-0000-000000000000"
    try:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            with db_connection.transaction():
                db_connection.execute(
                    "INSERT INTO orders (merchant_id, customer_id, cart_id, "
                    "confirmation_id, guard_decision_id, amount_paise, status) "
                    "VALUES (%s, %s, %s, %s, %s, 100, 'PENDING_PAYMENT')",
                    (merchant_id, customer_id, cart_id, confirmation_id, fake_guard_decision_id),
                )
    finally:
        _cleanup(db_connection, customer_id, session_id, cart_id)
