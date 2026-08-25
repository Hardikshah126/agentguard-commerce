"""Deterministic tests for the agent's tool layer -- no LLM involved.

Requires the local dev Postgres (migrated + seeded) to be running, same as
tests/api/test_catalog.py.
"""

import uuid

import pytest

from services.agent.tools import (
    TOOL_NAMES,
    TOOLS,
    execute_get_product,
    execute_recommend_products,
    execute_search_products,
    execute_tool,
)

FORBIDDEN_PROPERTY_NAMES = {
    "price", "price_paise", "unit_price", "amount", "amount_paise",
    "stock", "currency", "cost", "discount", "payment", "razorpay_key",
    "razorpay_key_id", "razorpay_key_secret", "api_key", "secret",
}


# --- Schema safety: what the model is even allowed to send ---------------

def test_only_three_tools_are_defined():
    assert TOOL_NAMES == {"search_products", "get_product", "recommend_products"}


@pytest.mark.parametrize("tool", TOOLS, ids=lambda t: t["name"])
def test_no_tool_schema_accepts_a_price_amount_or_credential_field(tool):
    properties = set(tool["input_schema"]["properties"].keys())
    forbidden_present = properties & FORBIDDEN_PROPERTY_NAMES
    assert not forbidden_present, (
        f"{tool['name']} accepts forbidden field(s): {forbidden_present}"
    )


@pytest.mark.parametrize("tool", TOOLS, ids=lambda t: t["name"])
def test_every_tool_schema_is_strict_with_no_additional_properties(tool):
    assert tool["strict"] is True
    assert tool["input_schema"]["additionalProperties"] is False


def test_get_product_schema_accepts_only_a_product_id():
    get_product_tool = next(t for t in TOOLS if t["name"] == "get_product")
    assert set(get_product_tool["input_schema"]["properties"].keys()) == {"product_id"}


def test_agent_module_has_no_code_path_to_razorpay():
    """Grep-based: services/agent must have no actual import of the
    Razorpay SDK, the payments module, or a Razorpay credential field --
    not just "doesn't call it today." This checks concrete code patterns,
    not prose: several docstrings in this package legitimately explain the
    boundary by naming "Razorpay", which is fine and expected."""
    import pathlib

    forbidden_code_patterns = [
        "import razorpay",
        "from services.payments",
        "from services import payments",
        "razorpay_key_secret",
        "RAZORPAY_KEY_SECRET",
        "razorpay.Client",
    ]

    agent_dir = pathlib.Path(__file__).resolve().parents[2] / "services" / "agent"
    for path in agent_dir.glob("*.py"):
        content = path.read_text(encoding="utf-8")
        for pattern in forbidden_code_patterns:
            assert pattern not in content, f"{path} contains forbidden pattern: {pattern}"


# --- Tool execution returns real, authoritative catalog data -------------

def test_search_products_tool_returns_real_products_matching_the_database(db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, price_paise FROM products WHERE name = %s", ("Nike Air Run",))
        db_id, db_price_paise = cur.fetchone()

    result = execute_search_products(db_connection, {"brand": "Nike"})
    assert result["count"] == 1
    product = result["products"][0]
    assert product["id"] == str(db_id)
    assert product["price_paise"] == db_price_paise
    assert product["price_rupees"] == db_price_paise / 100


def test_search_products_tool_max_price_rupees_converts_to_paise_correctly(db_connection):
    # Rs 4,499 exactly -- must include Nike Air Run (449900 paise), exclude
    # Puma Velocity (479900 paise).
    result = execute_search_products(db_connection, {"max_price_rupees": 4499})
    names = {p["name"] for p in result["products"]}
    assert "Nike Air Run" in names
    assert "Puma Velocity" not in names
    for product in result["products"]:
        assert product["price_paise"] <= 449_900


def test_search_products_tool_matches_prd_demo_intent(db_connection):
    result = execute_search_products(db_connection, {
        "category": "running_shoes",
        "max_price_rupees": 5000,
        "excluded_color": "black",
    })
    names = {p["name"] for p in result["products"]}
    assert names == {"Nike Air Run", "Adidas Runner", "Puma Velocity"}


def test_get_product_tool_returns_authoritative_data(db_connection):
    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT id, name, brand, price_paise, stock FROM products WHERE name = %s",
            ("Adidas Runner",),
        )
        db_id, db_name, db_brand, db_price_paise, db_stock = cur.fetchone()

    result = execute_get_product(db_connection, {"product_id": str(db_id)})
    assert result["name"] == db_name
    assert result["brand"] == db_brand
    assert result["price_paise"] == db_price_paise
    assert result["stock"] == db_stock


def test_recommend_products_tool_only_ever_references_real_products(db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE active = true")
        real_ids = {str(row[0]) for row in cur.fetchall()}

    result = execute_recommend_products(db_connection, {"category": "running_shoes"})
    assert result["count"] > 0
    for product in result["products"]:
        assert product["id"] in real_ids


def test_recommend_products_respects_limit(db_connection):
    result = execute_recommend_products(db_connection, {"limit": 2})
    assert result["count"] == 2
    assert len(result["products"]) == 2


# --- Cannot invent a product / cannot get a nonexistent one --------------

def test_get_product_tool_cannot_be_tricked_into_inventing_a_product(db_connection):
    fabricated_id = str(uuid.uuid4())
    result = execute_get_product(db_connection, {"product_id": fabricated_id})
    assert "error" in result
    assert "name" not in result
    assert "price_paise" not in result


def test_get_product_tool_rejects_malformed_id_without_crashing(db_connection):
    result = execute_get_product(db_connection, {"product_id": "not-a-real-uuid"})
    assert "error" in result


def test_get_product_tool_never_returns_inactive_products(db_connection):
    with db_connection.cursor() as cur:
        cur.execute(
            """
            INSERT INTO products (merchant_id, name, brand, category,
                                   price_paise, stock, active)
            SELECT merchant_id, 'Temp Inactive Tool Test', 'TestBrand',
                   'test_category', 10000, 5, false
            FROM products LIMIT 1
            RETURNING id
            """
        )
        temp_id = cur.fetchone()[0]
    db_connection.commit()
    try:
        result = execute_get_product(db_connection, {"product_id": str(temp_id)})
        assert "error" in result
    finally:
        with db_connection.cursor() as cur:
            cur.execute("DELETE FROM products WHERE id = %s", (temp_id,))
        db_connection.commit()


# --- Cannot modify catalog data through any tool --------------------------

def test_no_tool_call_modifies_the_products_table(db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*), sum(price_paise), sum(stock) FROM products")
        before = cur.fetchone()

    execute_search_products(db_connection, {"category": "running_shoes"})
    execute_recommend_products(db_connection, {"brand": "Nike"})
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products LIMIT 1")
        (some_id,) = cur.fetchone()
    execute_get_product(db_connection, {"product_id": str(some_id)})

    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*), sum(price_paise), sum(stock) FROM products")
        after = cur.fetchone()

    assert before == after


# --- Garbage input is validated, not silently trusted ----------------------

def test_execute_tool_returns_error_not_crash_on_invalid_argument_types():
    # max_price_rupees should be numeric; this should fail Pydantic
    # validation and come back as a graceful tool error, never a 500.
    result = execute_tool("search_products", {"max_price_rupees": "extremely cheap please"}, None)
    assert "error" in result


def test_execute_tool_rejects_unknown_tool_name(db_connection):
    with pytest.raises(ValueError):
        execute_tool("add_to_cart", {"product_id": "x"}, db_connection)
