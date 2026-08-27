"""Deterministic tests for the agent's tool layer -- no LLM involved.

Requires the local dev Postgres (migrated + seeded) to be running, same as
tests/api/test_catalog.py.
"""

import uuid

import pytest

from services.agent.tools import (
    TOOL_NAMES,
    TOOLS,
    execute_add_to_cart,
    execute_confirm_purchase,
    execute_get_cart,
    execute_get_product,
    execute_recommend_products,
    execute_remove_from_cart,
    execute_search_products,
    execute_tool,
)
from services.checkout import service as checkout_service
from services.session.service import create_session


@pytest.fixture
def cart_session_id(db_connection):
    """A real session -- cart tools require one; carts.session_id is a
    hard FK. Cleaned up explicitly since services/cart/service.py commits
    internally (see tests/cart/conftest.py for the same pattern)."""
    _, context = create_session(db_connection)
    yield context.id
    with db_connection.cursor() as cur:
        cur.execute(
            "DELETE FROM customer_confirmations WHERE cart_id IN "
            "(SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute(
            "DELETE FROM cart_items WHERE cart_id IN "
            "(SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute("DELETE FROM carts WHERE session_id = %s", (context.id,))
        cur.execute("DELETE FROM sessions WHERE id = %s", (context.id,))
        cur.execute("DELETE FROM customers WHERE id = %s", (context.customer_id,))
    db_connection.commit()

FORBIDDEN_PROPERTY_NAMES = {
    "price", "price_paise", "unit_price", "unit_price_paise", "amount",
    "amount_paise", "total", "total_paise", "stock", "currency", "cost",
    "discount", "payment", "razorpay_key", "razorpay_key_id",
    "razorpay_key_secret", "api_key", "secret", "cart_id", "session_id",
}


# --- Schema safety: what the model is even allowed to send ---------------

def test_exactly_the_expected_seven_tools_are_defined():
    assert TOOL_NAMES == {
        "search_products", "get_product", "recommend_products",
        "add_to_cart", "remove_from_cart", "get_cart", "confirm_purchase",
    }


def test_no_payment_or_agentguard_tool_exists():
    """Day 5 scope rule, checked structurally: request_payment/
    initiate_checkout/AgentGuard/Razorpay tools must not exist -- Day 5
    adds confirm_purchase only. See services/checkout/service.py's
    docstring for why checkout initiation deliberately has no AI tool."""
    forbidden_tool_names = {
        "checkout", "request_payment", "create_checkout", "initiate_checkout",
        "pay", "process_payment", "agentguard_evaluate",
    }
    assert not (TOOL_NAMES & forbidden_tool_names)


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


@pytest.mark.parametrize("service_dir", ["agent", "cart", "checkout"])
def test_module_has_no_code_path_to_razorpay(service_dir):
    """Grep-based: services/agent, services/cart, AND services/checkout
    (Day 5's new financially-adjacent surface -- the AI tools now reach
    real confirmation writes) must have no actual import of the Razorpay
    SDK, the payments module, or a Razorpay credential field -- not just
    "doesn't call it today." This checks concrete code patterns, not
    prose: several docstrings in these packages legitimately explain the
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

    target_dir = pathlib.Path(__file__).resolve().parents[2] / "services" / service_dir
    for path in target_dir.glob("*.py"):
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
        execute_tool("request_payment", {"product_id": "x"}, db_connection)


# --- Cart tools: real, authoritative, session-scoped ----------------------

def test_add_to_cart_tool_resolves_real_price_and_returns_real_cart(db_connection, cart_session_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, price_paise FROM products WHERE name = 'Nike Air Run'")
        product_id, real_price = cur.fetchone()

    result = execute_add_to_cart(
        db_connection, {"product_id": str(product_id), "size": None, "quantity": 2}, cart_session_id,
    )

    assert "error" not in result
    item = result["items"][0]
    assert item["unit_price_paise"] == real_price == 449_900
    assert item["quantity"] == 2
    assert result["total_paise"] == real_price * 2


def test_add_to_cart_tool_surfaces_upsell_matching_prd_example(db_connection, cart_session_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        (product_id,) = cur.fetchone()

    result = execute_add_to_cart(
        db_connection, {"product_id": str(product_id), "size": None, "quantity": 1}, cart_session_id,
    )

    assert any(u["name"] == "Performance Socks" for u in result["upsell"])


def test_get_cart_tool_reflects_add_to_cart_tool(db_connection, cart_session_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        (product_id,) = cur.fetchone()

    execute_add_to_cart(
        db_connection, {"product_id": str(product_id), "size": None, "quantity": 1}, cart_session_id,
    )
    result = execute_get_cart(db_connection, {}, cart_session_id)

    assert len(result["items"]) == 1
    assert result["items"][0]["product_id"] == str(product_id)


def test_remove_from_cart_tool_removes_the_item(db_connection, cart_session_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        (product_id,) = cur.fetchone()

    added = execute_add_to_cart(
        db_connection, {"product_id": str(product_id), "size": None, "quantity": 1}, cart_session_id,
    )
    item_id = added["items"][0]["item_id"]

    result = execute_remove_from_cart(db_connection, {"item_id": item_id}, cart_session_id)
    assert result["items"] == []


def test_add_to_cart_tool_cannot_be_tricked_into_inventing_a_product(db_connection, cart_session_id):
    # Through execute_tool (not the bare execute_add_to_cart), matching the
    # real path the model exercises: individual execute_* functions may
    # raise on validation failures (services/cart/service.py's exception
    # types), and it's execute_tool's outer wrapper that turns those into
    # a graceful {"error": ...} the model actually sees -- see
    # execute_tool's docstring.
    fabricated_id = str(uuid.uuid4())
    result = execute_tool(
        "add_to_cart", {"product_id": fabricated_id, "size": None, "quantity": 1},
        db_connection, cart_session_id,
    )
    assert "error" in result
    assert "items" not in result


def test_add_to_cart_tool_rejects_malformed_product_id_without_crashing(db_connection, cart_session_id):
    result = execute_add_to_cart(
        db_connection, {"product_id": "not-a-uuid", "size": None, "quantity": 1}, cart_session_id,
    )
    assert "error" in result


def test_add_to_cart_tool_rejects_zero_quantity_without_crashing(db_connection, cart_session_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        (product_id,) = cur.fetchone()
    result = execute_tool(
        "add_to_cart", {"product_id": str(product_id), "size": None, "quantity": 0},
        db_connection, cart_session_id,
    )
    assert "error" in result


def test_cart_tools_require_a_session_and_fail_safely_without_one(db_connection):
    # session_id=None (e.g. a caller bug) must come back as a graceful
    # tool error, never a crash and never "pick some cart".
    result = execute_tool("get_cart", {}, db_connection, None)
    assert "error" in result


def test_cart_tool_execution_never_modifies_product_price_or_stock(db_connection, cart_session_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        (product_id,) = cur.fetchone()
        cur.execute("SELECT count(*), sum(price_paise), sum(stock) FROM products")
        before = cur.fetchone()

    added = execute_add_to_cart(
        db_connection, {"product_id": str(product_id), "size": None, "quantity": 1}, cart_session_id,
    )
    execute_get_cart(db_connection, {}, cart_session_id)
    execute_remove_from_cart(db_connection, {"item_id": added["items"][0]["item_id"]}, cart_session_id)

    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*), sum(price_paise), sum(stock) FROM products")
        after = cur.fetchone()
    assert before == after


def test_confirm_purchase_tool_takes_no_arguments():
    """Structural: the model has literally nothing to populate -- no
    cart_id, no amount, nothing. It can only ever confirm the current
    session's current cart."""
    confirm_tool = next(t for t in TOOLS if t["name"] == "confirm_purchase")
    assert confirm_tool["input_schema"]["properties"] == {}
    assert confirm_tool["input_schema"]["required"] == []


def test_confirm_purchase_tool_creates_a_real_confirmation(db_connection, cart_session_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, price_paise FROM products WHERE name = 'Nike Air Run'")
        product_id, price = cur.fetchone()

    execute_add_to_cart(
        db_connection, {"product_id": str(product_id), "size": None, "quantity": 2}, cart_session_id,
    )
    result = execute_confirm_purchase(db_connection, {}, cart_session_id)

    assert "error" not in result
    assert result["status"] == "ACTIVE"
    assert result["approved_amount_paise"] == price * 2 == 899_800
    assert result["approved_amount_rupees"] == 8998.0

    confirmation = checkout_service.get_active_confirmation(db_connection, result["cart_id"])
    assert confirmation is not None
    assert confirmation["id"] == result["confirmation_id"]


def test_confirm_purchase_tool_cannot_confirm_an_empty_cart(db_connection, cart_session_id):
    # No add_to_cart call first -- get_active_cart returns None, and the
    # tool must fail gracefully rather than confirm a cart that doesn't
    # exist or silently create one just to reject it.
    result = execute_confirm_purchase(db_connection, {}, cart_session_id)
    assert "error" in result


def test_confirm_purchase_tool_requires_a_session():
    result = execute_tool("confirm_purchase", {}, None, None)
    assert "error" in result


def test_confirm_purchase_tool_cannot_reach_a_different_sessions_cart(db_connection, cart_session_id):
    _, other_context = create_session(db_connection)
    try:
        with db_connection.cursor() as cur:
            cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
            (product_id,) = cur.fetchone()

        execute_add_to_cart(
            db_connection, {"product_id": str(product_id), "size": None, "quantity": 1},
            cart_session_id,
        )
        # The other session has never touched a cart -- confirm_purchase
        # must see its OWN (nonexistent) cart, never the first session's.
        other_result = execute_confirm_purchase(db_connection, {}, other_context.id)
        assert "error" in other_result
    finally:
        with db_connection.cursor() as cur:
            cur.execute(
                "DELETE FROM customer_confirmations WHERE cart_id IN "
                "(SELECT id FROM carts WHERE session_id = %s)",
                (other_context.id,),
            )
            cur.execute(
                "DELETE FROM cart_items WHERE cart_id IN "
                "(SELECT id FROM carts WHERE session_id = %s)",
                (other_context.id,),
            )
            cur.execute("DELETE FROM carts WHERE session_id = %s", (other_context.id,))
            cur.execute("DELETE FROM sessions WHERE id = %s", (other_context.id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (other_context.customer_id,))
        db_connection.commit()


def test_cart_tools_cannot_reach_a_different_sessions_cart(db_connection, cart_session_id):
    """A model cannot supply a cart_id/session_id (no such field on any
    cart tool schema -- see test_no_tool_schema_accepts_a_price_amount_or_credential_field),
    so the only way this could fail is if execute_tool's session_id
    threading were broken. Simulates a second, unrelated session and
    confirms the two carts never see each other's items."""
    _, other_context = create_session(db_connection)
    try:
        with db_connection.cursor() as cur:
            cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
            (product_id,) = cur.fetchone()

        execute_add_to_cart(
            db_connection, {"product_id": str(product_id), "size": None, "quantity": 1},
            cart_session_id,
        )
        other_cart = execute_get_cart(db_connection, {}, other_context.id)
        assert other_cart["items"] == []
    finally:
        with db_connection.cursor() as cur:
            cur.execute(
                "DELETE FROM cart_items WHERE cart_id IN "
                "(SELECT id FROM carts WHERE session_id = %s)",
                (other_context.id,),
            )
            cur.execute("DELETE FROM carts WHERE session_id = %s", (other_context.id,))
            cur.execute("DELETE FROM sessions WHERE id = %s", (other_context.id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (other_context.customer_id,))
        db_connection.commit()
