"""Day 4 schema checks: sessions, carts, cart_items exist with the
constraints docs/data-model.md specifies as database-enforced, same
convention as tests/database/test_day1_schema.py.
"""

import psycopg
import pytest


def test_day4_tables_exist(db_connection):
    rows = db_connection.execute(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'public'
        """
    ).fetchall()
    existing = {row[0] for row in rows}
    for expected in ("sessions", "carts", "cart_items"):
        assert expected in existing, f"missing table: {expected}"


def test_cart_items_quantity_check_constraint_rejects_zero_and_negative(db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM merchants LIMIT 1")
        (merchant_id,) = cur.fetchone()
        cur.execute(
            "INSERT INTO products (merchant_id, name, price_paise, stock) "
            "VALUES (%s, 'Schema Test Product', 100, 5) RETURNING id",
            (merchant_id,),
        )
        (product_id,) = cur.fetchone()
        cur.execute("SELECT id FROM agents WHERE status='active' LIMIT 1")
        (agent_id,) = cur.fetchone()
        cur.execute(
            "INSERT INTO customers (merchant_id) VALUES (%s) RETURNING id", (merchant_id,)
        )
        (customer_id,) = cur.fetchone()
        cur.execute(
            "INSERT INTO sessions (customer_id, agent_id, session_token_hash, "
            "status, expires_at) VALUES (%s, %s, 'schema-test-hash', 'active', "
            "now() + interval '1 day') RETURNING id",
            (customer_id, agent_id),
        )
        (session_id,) = cur.fetchone()
        cur.execute(
            "INSERT INTO carts (session_id, status) VALUES (%s, 'ACTIVE') RETURNING id",
            (session_id,),
        )
        (cart_id,) = cur.fetchone()
    db_connection.commit()

    try:
        with pytest.raises(psycopg.errors.CheckViolation):
            with db_connection.transaction():
                db_connection.execute(
                    "INSERT INTO cart_items (cart_id, product_id, quantity, "
                    "unit_price_paise, line_total_paise) VALUES (%s, %s, 0, 100, 0)",
                    (cart_id, product_id),
                )
        with pytest.raises(psycopg.errors.CheckViolation):
            with db_connection.transaction():
                db_connection.execute(
                    "INSERT INTO cart_items (cart_id, product_id, quantity, "
                    "unit_price_paise, line_total_paise) VALUES (%s, %s, -1, 100, -100)",
                    (cart_id, product_id),
                )
    finally:
        with db_connection.cursor() as cur:
            cur.execute("DELETE FROM carts WHERE id = %s", (cart_id,))
            cur.execute("DELETE FROM sessions WHERE id = %s", (session_id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (customer_id,))
            cur.execute("DELETE FROM products WHERE id = %s", (product_id,))
        db_connection.commit()


def test_carts_session_id_foreign_key_enforced(db_connection):
    fake_session_id = "00000000-0000-0000-0000-000000000000"
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with db_connection.transaction():
            db_connection.execute(
                "INSERT INTO carts (session_id, status) VALUES (%s, 'ACTIVE')",
                (fake_session_id,),
            )


def test_sessions_token_hash_unique_constraint_enforced(db_connection):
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
            "status, expires_at) VALUES (%s, %s, 'duplicate-hash-test', 'active', "
            "now() + interval '1 day')",
            (customer_id, agent_id),
        )
    db_connection.commit()

    try:
        with pytest.raises(psycopg.errors.UniqueViolation):
            with db_connection.transaction():
                db_connection.execute(
                    "INSERT INTO sessions (customer_id, agent_id, session_token_hash, "
                    "status, expires_at) VALUES (%s, %s, 'duplicate-hash-test', 'active', "
                    "now() + interval '1 day')",
                    (customer_id, agent_id),
                )
    finally:
        with db_connection.cursor() as cur:
            cur.execute(
                "DELETE FROM sessions WHERE session_token_hash = 'duplicate-hash-test'"
            )
            cur.execute("DELETE FROM customers WHERE id = %s", (customer_id,))
        db_connection.commit()
