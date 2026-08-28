"""Foundational Day 1 checks: connectivity, migration state, seed data,
paise representation, and the constraints docs/data-model.md calls out as
database-enforced invariants (see data-model.md, "Invariants enforced by the
database, not application code").

Requires the local dev Postgres container to be running (see README.md).
Not a substitute for the AgentGuard/payment test suite — that begins once
those modules exist (Day 6+).
"""

import psycopg
import pytest


def test_database_is_reachable(db_connection):
    result = db_connection.execute("SELECT 1").fetchone()
    assert result == (1,)


def test_migration_0001_recorded_as_applied(db_connection):
    rows = db_connection.execute(
        "SELECT filename FROM schema_migrations ORDER BY filename"
    ).fetchall()
    filenames = [row[0] for row in rows]
    assert "0001_day1_foundation.sql" in filenames


def test_day1_tables_exist(db_connection):
    rows = db_connection.execute(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'public'
        """
    ).fetchall()
    existing = {row[0] for row in rows}
    for expected in ("merchants", "agents", "customers", "products"):
        assert expected in existing, f"missing table: {expected}"


def test_schema_does_not_yet_include_tables_beyond_day8(db_connection):
    """Guards against scope creep. Originally asserted Day 1 stopped at
    exactly its four tables; updated as of Day 4 (sessions/carts/
    cart_items), Day 5 (customer_confirmations), Day 6 (guard_decisions/
    orders), and again as of Day 8 (audit_logs -- explicitly required by
    payment-flow.md/security.md for webhook + reconciliation logging, see
    tests/payments/test_webhooks.py) to assert the boundary now relevant:
    agent_actions/policies (no Day has ever required them) -- and
    idempotency_records, which was never built at all and never will be;
    AD-07 rejects it outright in favor of guard_decisions.idempotency_key
    -- must not exist."""
    rows = db_connection.execute(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'public'
        """
    ).fetchall()
    existing = {row[0] for row in rows}
    not_yet_expected = {"agent_actions", "policies", "idempotency_records"}
    leaked = existing & not_yet_expected
    assert not leaked, f"tables that belong to a later phase already exist: {leaked}"


def test_urbankicks_merchant_seeded(db_connection):
    row = db_connection.execute(
        "SELECT name, currency, max_autonomous_amount_paise FROM merchants"
    ).fetchone()
    assert row is not None, "no merchant seeded"
    name, currency, limit_paise = row
    assert name == "UrbanKicks"
    assert currency == "INR"
    assert limit_paise == 1_000_000  # Rs 10,000, per PRD §17


def test_urbankicks_agent_seeded_active(db_connection):
    row = db_connection.execute(
        "SELECT role, status FROM agents WHERE id = %s",
        ("urban-kicks-agent-001",),
    ).fetchone()
    assert row is not None, "expected agent 'urban-kicks-agent-001' not found"
    role, status = row
    assert role == "commerce_agent"
    assert status == "active"


def test_original_five_products_from_seed_day1_still_present(db_connection):
    """The live products table's total count is no longer exactly 5 as of
    Day 11.5 (database/seed/seed_day11_5_catalog_expansion.py adds 10 more,
    additively, to the same table) -- asserting a bare total count here
    would make this Day-1-scoped test file assert something Day 11.5 owns,
    not Day 1. The invariant this test actually cares about (seed_day1.py's
    own 5 products exist) is both preserved and more precisely checked by
    asserting their names are present, rather than a count that could pass
    even if the wrong 5 rows existed."""
    names = {
        row[0] for row in db_connection.execute("SELECT name FROM products").fetchall()
    }
    assert {
        "Nike Air Run", "Adidas Runner", "Puma Velocity",
        "Performance Socks", "Running Bottle",
    }.issubset(names)


@pytest.mark.parametrize(
    "name,expected_paise",
    [
        ("Nike Air Run", 449_900),
        ("Adidas Runner", 399_900),
        ("Puma Velocity", 479_900),
        ("Performance Socks", 59_900),
        ("Running Bottle", 79_900),
    ],
)
def test_product_prices_are_correct_integer_paise(db_connection, name, expected_paise):
    row = db_connection.execute(
        "SELECT price_paise FROM products WHERE name = %s", (name,)
    ).fetchone()
    assert row is not None, f"product not seeded: {name}"
    (price_paise,) = row
    assert isinstance(price_paise, int), (
        f"{name}.price_paise came back as {type(price_paise)}, not int — "
        "money must never be a float (AD-06)"
    )
    assert price_paise == expected_paise


def test_price_paise_column_is_bigint_not_numeric_or_float(db_connection):
    rows = db_connection.execute(
        """
        SELECT data_type FROM information_schema.columns
        WHERE table_name = 'products' AND column_name = 'price_paise'
        """
    ).fetchall()
    (data_type,) = rows[0]
    assert data_type == "bigint", (
        f"products.price_paise is {data_type}, expected bigint per AD-06"
    )


# --- Database-enforced invariants (data-model.md, "Invariants enforced by
# the database, not application code") -------------------------------------

def test_agents_status_check_constraint_rejects_invalid_value(db_connection):
    (merchant_id,) = db_connection.execute("SELECT id FROM merchants LIMIT 1").fetchone()
    with pytest.raises(psycopg.errors.CheckViolation):
        with db_connection.transaction():
            db_connection.execute(
                """
                INSERT INTO agents (id, merchant_id, status)
                VALUES (%s, %s, %s)
                """,
                ("bad-agent", merchant_id, "not_a_real_status"),
            )


def test_products_negative_price_rejected(db_connection):
    (merchant_id,) = db_connection.execute("SELECT id FROM merchants LIMIT 1").fetchone()
    with pytest.raises(psycopg.errors.CheckViolation):
        with db_connection.transaction():
            db_connection.execute(
                """
                INSERT INTO products (merchant_id, name, price_paise, stock)
                VALUES (%s, %s, %s, %s)
                """,
                (merchant_id, "Invalid Product", -100, 1),
            )


def test_products_negative_stock_rejected(db_connection):
    (merchant_id,) = db_connection.execute("SELECT id FROM merchants LIMIT 1").fetchone()
    with pytest.raises(psycopg.errors.CheckViolation):
        with db_connection.transaction():
            db_connection.execute(
                """
                INSERT INTO products (merchant_id, name, price_paise, stock)
                VALUES (%s, %s, %s, %s)
                """,
                (merchant_id, "Invalid Product", 100, -1),
            )


def test_agents_merchant_id_foreign_key_enforced(db_connection):
    fake_merchant_id = "00000000-0000-0000-0000-000000000000"
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with db_connection.transaction():
            db_connection.execute(
                """
                INSERT INTO agents (id, merchant_id, status)
                VALUES (%s, %s, %s)
                """,
                ("orphan-agent", fake_merchant_id, "active"),
            )


def test_merchants_razorpay_key_id_not_null_enforced(db_connection):
    with pytest.raises(psycopg.errors.NotNullViolation):
        with db_connection.transaction():
            db_connection.execute(
                """
                INSERT INTO merchants (name, razorpay_key_id)
                VALUES (%s, %s)
                """,
                ("Merchant Without Key", None),
            )
