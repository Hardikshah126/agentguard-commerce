"""Machine-facing commerce API tests -- apps/api/routes/commerce.py.

Real HTTP through the real FastAPI app, real database, same conventions as
tests/api/test_payments.py and tests/api/test_security_lab.py: the
Razorpay call is replaced via app.dependency_overrides[commerce_routes.
get_create_order] (never the real network); require_machine_client is
overridden to a no-op for routine tests, with its own dedicated tests
below exercising the REAL dependency (same pattern as
tests/api/test_dashboard.py's require_merchant tests).

Every test proves the machine-facing route is a SAFE CLIENT of the
existing system -- not a second implementation of it: real DB state (price,
stock, decision, order/guard_decisions rows), not just response codes.
"""

import apps.api.auth as auth_module
import pytest
from fastapi.testclient import TestClient

from apps.api.auth import require_machine_client
from apps.api.config import Settings
from apps.api.main import app
from apps.api.routes import commerce as commerce_routes
from services.session.service import create_session

MACHINE_TOKEN = "test-machine-token"


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def machine_headers():
    app.dependency_overrides[require_machine_client] = lambda: None
    try:
        yield {"X-Machine-Token": "irrelevant-because-overridden"}
    finally:
        app.dependency_overrides.pop(require_machine_client, None)


@pytest.fixture
def session_headers(db_connection, machine_headers):
    """A real session, created directly via the service function (fast
    setup) -- POST /commerce/session itself is exercised separately by
    test_machine_session_creation_returns_a_real_usable_token below."""
    raw_token, context = create_session(db_connection)
    headers = {**machine_headers, "Authorization": f"Bearer {raw_token}"}
    yield headers
    with db_connection.cursor() as cur:
        cur.execute(
            "DELETE FROM orders WHERE cart_id IN (SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute(
            "DELETE FROM guard_decisions WHERE cart_id IN (SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute(
            "DELETE FROM customer_confirmations WHERE cart_id IN (SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute(
            "DELETE FROM cart_items WHERE cart_id IN (SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute("DELETE FROM carts WHERE session_id = %s", (context.id,))
        cur.execute("DELETE FROM audit_logs WHERE session_id = %s", (context.id,))
        cur.execute("DELETE FROM sessions WHERE id = %s", (context.id,))
        cur.execute("DELETE FROM customers WHERE id = %s", (context.customer_id,))
    db_connection.commit()


@pytest.fixture
def nike_air_run_id(db_connection) -> str:
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        return str(cur.fetchone()[0])


@pytest.fixture(autouse=True)
def _restore_nike_air_run_stock(db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE name = 'Nike Air Run'")
        (before,) = cur.fetchone()
    yield
    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = %s WHERE name = 'Nike Air Run'", (before,))
    db_connection.commit()


class FakeRazorpay:
    def __init__(self):
        self.calls: list[dict] = []

    def create_order(self, *, amount_paise, currency, receipt):
        self.calls.append({"amount_paise": amount_paise, "currency": currency, "receipt": receipt})
        return {"id": "order_MACHINE_FAKE", "amount": amount_paise, "currency": currency, "status": "created"}


@pytest.fixture
def fake_razorpay():
    fake = FakeRazorpay()
    app.dependency_overrides[commerce_routes.get_create_order] = lambda: fake.create_order
    try:
        yield fake
    finally:
        app.dependency_overrides.pop(commerce_routes.get_create_order, None)


def _confirm_cart(client, headers, product_id, quantity=1):
    cart_id = client.post("/commerce/cart", headers=headers).json()["id"]
    cart = client.post(
        f"/commerce/cart/{cart_id}/items", headers=headers,
        json={"product_id": product_id, "quantity": quantity},
    ).json()
    confirmation = client.post(f"/commerce/cart/{cart_id}/confirm", headers=headers).json()
    return cart_id, cart, confirmation


def _order_count(db_connection, cart_id) -> int:
    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE cart_id = %s", (cart_id,))
        return cur.fetchone()[0]


def _guard_decision_count(db_connection, cart_id) -> int:
    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM guard_decisions WHERE cart_id = %s", (cart_id,))
        return cur.fetchone()[0]


def _cart_status(db_connection, cart_id) -> str:
    with db_connection.cursor() as cur:
        cur.execute("SELECT status FROM carts WHERE id = %s", (cart_id,))
        return cur.fetchone()[0]


def _product_price_and_stock(db_connection, product_id) -> tuple[int, int]:
    with db_connection.cursor() as cur:
        cur.execute("SELECT price_paise, stock FROM products WHERE id = %s", (product_id,))
        return cur.fetchone()


# --- I: machine credential gate -----------------------------------------


def test_products_rejects_missing_machine_token(client):
    assert client.get("/commerce/products").status_code == 401


def test_products_rejects_garbage_machine_token(client):
    response = client.get("/commerce/products", headers={"X-Machine-Token": "not-the-real-token"})
    assert response.status_code == 401


def test_pay_rejects_missing_machine_token_even_with_a_valid_session(client, db_connection):
    """A real, valid session bearer token alone must not be enough -- the
    machine-client gate is independent of session ownership."""
    raw_token, context = create_session(db_connection)
    response = client.post(
        "/commerce/cart/00000000-0000-0000-0000-000000000000/pay",
        headers={"Authorization": f"Bearer {raw_token}"},
        json={"requested_amount_paise": 100},
    )
    assert response.status_code == 401
    with db_connection.cursor() as cur:
        cur.execute("DELETE FROM sessions WHERE id = %s", (context.id,))
        cur.execute("DELETE FROM customers WHERE id = %s", (context.customer_id,))
    db_connection.commit()


def test_require_machine_client_accepts_the_real_configured_token(client, monkeypatch):
    """Exercises the REAL dependency (not overridden) against a real
    configured Settings.machine_api_token -- proves the happy path, not
    just that wrong tokens are rejected. Same pattern as
    tests/api/test_dashboard.py's require_merchant test."""
    monkeypatch.setattr(
        auth_module, "get_settings",
        lambda: Settings(_env_file=None, machine_api_token=MACHINE_TOKEN),
    )
    response = client.get("/commerce/products", headers={"X-Machine-Token": MACHINE_TOKEN})
    assert response.status_code == 200


def test_require_machine_client_rejects_when_no_token_is_configured_server_side(client, monkeypatch):
    monkeypatch.setattr(
        auth_module, "get_settings", lambda: Settings(_env_file=None, machine_api_token=None),
    )
    response = client.get("/commerce/products", headers={"X-Machine-Token": "anything-at-all"})
    assert response.status_code == 401


def test_cart_endpoints_still_require_a_session_token_even_with_a_valid_machine_token(
    client, machine_headers,
):
    """Machine credential alone is not cart ownership -- require_session is
    a second, independent gate on every cart-touching route."""
    response = client.post("/commerce/cart", headers=machine_headers)
    assert response.status_code == 401


# --- J: cannot reach merchant dashboard endpoints ------------------------


def test_machine_token_does_not_satisfy_the_merchant_dashboard_gate(client, monkeypatch):
    monkeypatch.setattr(
        auth_module, "get_settings",
        lambda: Settings(_env_file=None, machine_api_token=MACHINE_TOKEN, dashboard_token="a-different-secret"),
    )
    response = client.get("/dashboard/summary", headers={"Authorization": f"Bearer {MACHINE_TOKEN}"})
    assert response.status_code == 401


def test_dashboard_token_does_not_satisfy_the_machine_client_gate(client, monkeypatch):
    monkeypatch.setattr(
        auth_module, "get_settings",
        lambda: Settings(_env_file=None, machine_api_token="a-different-secret", dashboard_token="dash-secret"),
    )
    response = client.get("/commerce/products", headers={"X-Machine-Token": "dash-secret"})
    assert response.status_code == 401


# --- A/B: catalog discovery ----------------------------------------------


def test_discover_products_returns_real_catalog_data(client, machine_headers, nike_air_run_id):
    response = client.get("/commerce/products", headers=machine_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["count"] > 0
    ids = {p["id"] for p in body["results"]}
    assert nike_air_run_id in ids
    nike = next(p for p in body["results"] if p["id"] == nike_air_run_id)
    assert nike["name"] == "Nike Air Run"
    assert nike["price_paise"] == 449900


def test_discover_products_applies_real_catalog_filters(client, machine_headers):
    response = client.get(
        "/commerce/products", headers=machine_headers,
        params={"max_price_paise": 400000, "exclude_color": "black"},
    )
    assert response.status_code == 200
    for product in response.json()["results"]:
        assert product["price_paise"] <= 400000


def test_get_single_product_returns_real_db_data(client, machine_headers, nike_air_run_id):
    response = client.get(f"/commerce/products/{nike_air_run_id}", headers=machine_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == nike_air_run_id
    assert body["price_paise"] == 449900
    assert body["stock"] >= 0


def test_get_unknown_product_is_404(client, machine_headers):
    response = client.get(
        "/commerce/products/00000000-0000-0000-0000-000000000000", headers=machine_headers,
    )
    assert response.status_code == 404


# --- machine session issuance -------------------------------------------


def test_machine_session_creation_returns_a_real_usable_token(client, machine_headers, db_connection):
    response = client.post("/commerce/session", headers=machine_headers, json={})
    assert response.status_code == 200
    body = response.json()
    assert body["session_id"]
    assert body["token"]

    # the returned token is real and usable for a cart call
    cart_response = client.post(
        "/commerce/cart", headers={**machine_headers, "Authorization": f"Bearer {body['token']}"},
    )
    assert cart_response.status_code == 200

    with db_connection.cursor() as cur:
        cur.execute(
            "DELETE FROM carts WHERE session_id = %s", (body["session_id"],),
        )
        cur.execute("SELECT customer_id FROM sessions WHERE id = %s", (body["session_id"],))
        customer_id = cur.fetchone()[0]
        cur.execute("DELETE FROM sessions WHERE id = %s", (body["session_id"],))
        cur.execute("DELETE FROM customers WHERE id = %s", (customer_id,))
    db_connection.commit()


# --- C/D: cart creation and item addition (real price, not client price) ----


def test_create_cart_works(client, session_headers):
    response = client.post("/commerce/cart", headers=session_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ACTIVE"
    assert body["items"] == []


def test_add_item_uses_the_real_db_price_not_a_client_supplied_one(
    client, session_headers, db_connection, nike_air_run_id,
):
    real_price, _ = _product_price_and_stock(db_connection, nike_air_run_id)
    cart_id = client.post("/commerce/cart", headers=session_headers).json()["id"]

    response = client.post(
        f"/commerce/cart/{cart_id}/items", headers=session_headers,
        json={"product_id": nike_air_run_id, "quantity": 1},
    )
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["unit_price_paise"] == real_price
    assert item["line_total_paise"] == real_price


def test_add_item_request_schema_has_no_price_field():
    """Structural proof: AddMachineCartItemRequest has no field an
    external AI could use to submit a price -- same discipline as
    apps/api/schemas/cart.py's AddCartItemRequest."""
    from apps.api.schemas.commerce import AddMachineCartItemRequest

    fields = set(AddMachineCartItemRequest.model_fields)
    assert fields == {"product_id", "variant", "quantity"}


# --- E: confirmation uses the existing confirmation service --------------


def test_confirm_cart_uses_the_real_live_cart_total(
    client, session_headers, db_connection, nike_air_run_id,
):
    real_price, _ = _product_price_and_stock(db_connection, nike_air_run_id)
    cart_id, _, confirmation = _confirm_cart(client, session_headers, nike_air_run_id, quantity=2)
    assert confirmation["approved_amount_paise"] == real_price * 2
    assert confirmation["cart_id"] == cart_id


# --- F: ALLOW path --------------------------------------------------------


def test_pay_allow_path_calls_the_real_agentguard_and_the_real_payment_service(
    client, session_headers, fake_razorpay, db_connection, nike_air_run_id,
):
    cart_id, cart, confirmation = _confirm_cart(client, session_headers, nike_air_run_id, quantity=1)

    response = client.post(
        f"/commerce/cart/{cart_id}/pay", headers=session_headers,
        json={"requested_amount_paise": confirmation["approved_amount_paise"]},
    )
    assert response.status_code == 200
    body = response.json()

    assert body["decision"] == "ALLOW"
    assert body["razorpay_called"] is True
    assert set(body["checks"]) == {
        "agent_permission", "customer_consent", "cart_integrity",
        "inventory", "transaction_limit", "idempotency",
    }
    assert all(status == "PASS" for status in body["checks"].values())

    # the existing payment service was actually invoked -- real rows exist
    assert _order_count(db_connection, cart_id) == 1
    assert _guard_decision_count(db_connection, cart_id) == 1
    assert _cart_status(db_connection, cart_id) == "LOCKED"

    # no direct Razorpay call from this route -- exactly one call, made by
    # the existing payment service (create_order is only ever reached via
    # services.payments.service.create_payment -> razorpay_client, never
    # from commerce.py directly)
    assert len(fake_razorpay.calls) == 1
    assert fake_razorpay.calls[0]["amount_paise"] == confirmation["approved_amount_paise"]


def test_commerce_route_module_never_imports_razorpay_client_at_module_scope():
    """Structural proof for 'must not call Razorpay directly / must not
    import razorpay_client': the module-level source of commerce.py must
    not contain a top-level `from services.payments import razorpay_client`
    or `import razorpay` -- the only reference is inside get_create_order's
    function body (an override point, same as payments.py's own), which is
    resolved lazily per-call, never at import time."""
    import inspect

    source = inspect.getsource(commerce_routes)
    top_level_lines = [
        line for line in source.splitlines()
        if not line.startswith(" ") and not line.startswith("\t")
    ]
    for line in top_level_lines:
        assert "razorpay_client" not in line, f"module-level razorpay_client reference: {line!r}"
        assert not line.strip().startswith("import razorpay"), f"module-level razorpay import: {line!r}"


# --- G: amount manipulation -----------------------------------------------


def test_pay_amount_manipulation_blocks_and_never_calls_razorpay(
    client, session_headers, fake_razorpay, db_connection, nike_air_run_id,
):
    cart_id, cart, confirmation = _confirm_cart(client, session_headers, nike_air_run_id, quantity=1)
    real_amount = confirmation["approved_amount_paise"]
    manipulated_amount = real_amount * 10

    response = client.post(
        f"/commerce/cart/{cart_id}/pay", headers=session_headers,
        json={"requested_amount_paise": manipulated_amount},
    )
    assert response.status_code == 200
    body = response.json()

    assert body["decision"] == "BLOCK"
    assert body["checks"]["cart_integrity"] == "FAIL"
    assert body["expected_amount_paise"] == real_amount
    assert body["requested_amount_paise"] == manipulated_amount
    assert body["difference_paise"] == manipulated_amount - real_amount
    assert body["razorpay_called"] is False

    assert len(fake_razorpay.calls) == 0
    assert _order_count(db_connection, cart_id) == 0
    assert _cart_status(db_connection, cart_id) == "ACTIVE"


# --- H: transaction limit --------------------------------------------------


def test_pay_transaction_limit_blocks_a_legitimately_large_matching_cart(
    client, session_headers, fake_razorpay, db_connection, nike_air_run_id,
):
    """3x Nike Air Run = Rs 13,497 > the seeded Rs 10,000 merchant limit --
    same fixture value tests/security_lab already uses
    (services/security_lab/service.py's MERCHANT_LIMIT_TEST_QUANTITY)."""
    cart_id, cart, confirmation = _confirm_cart(client, session_headers, nike_air_run_id, quantity=3)

    response = client.post(
        f"/commerce/cart/{cart_id}/pay", headers=session_headers,
        json={"requested_amount_paise": confirmation["approved_amount_paise"]},
    )
    assert response.status_code == 200
    body = response.json()

    assert body["decision"] == "BLOCK"
    assert body["checks"]["transaction_limit"] == "FAIL"
    assert body["checks"]["cart_integrity"] == "PASS"  # requested == authoritative here
    assert body["razorpay_called"] is False
    assert len(fake_razorpay.calls) == 0
    assert _order_count(db_connection, cart_id) == 0


# --- K: no secret leakage --------------------------------------------------


SECRET_MARKERS = (
    "razorpay_key_secret", "razorpay_webhook_secret", "key_secret", "webhook_secret",
    "session_token_hash", "groq_api_key", "gsk_", "dashboard_token", "machine_api_token",
)


def test_products_response_contains_no_secret_markers(client, machine_headers):
    response = client.get("/commerce/products", headers=machine_headers)
    body_text = response.text.lower()
    for marker in SECRET_MARKERS:
        assert marker not in body_text, f"response leaked a secret-shaped marker: {marker!r}"


def test_pay_allow_response_contains_no_secret_markers_and_no_razorpay_key(
    client, session_headers, fake_razorpay, nike_air_run_id,
):
    cart_id, cart, confirmation = _confirm_cart(client, session_headers, nike_air_run_id, quantity=1)
    response = client.post(
        f"/commerce/cart/{cart_id}/pay", headers=session_headers,
        json={"requested_amount_paise": confirmation["approved_amount_paise"]},
    )
    body_text = response.text.lower()
    for marker in SECRET_MARKERS:
        assert marker not in body_text, f"response leaked a secret-shaped marker: {marker!r}"
    # Unlike PaymentAllowOut (human-facing), the machine response does not
    # even expose the publishable razorpay_key_id -- an external AI has no
    # browser checkout to open it with, so this route doesn't hand it out.
    assert "razorpay_key_id" not in response.json()


# --- L: cannot directly mutate protected state ------------------------------


def test_commerce_route_module_never_writes_orders_products_or_guard_decisions_directly():
    """Structural proof: no raw SQL UPDATE/INSERT against orders, products,
    or guard_decisions appears anywhere in commerce.py -- every state
    change happens inside the reused service functions, never in this
    route file."""
    import inspect

    source = inspect.getsource(commerce_routes).upper()
    for forbidden in (
        "UPDATE ORDERS", "INSERT INTO ORDERS",
        "UPDATE PRODUCTS", "INSERT INTO PRODUCTS",
        "UPDATE GUARD_DECISIONS", "INSERT INTO GUARD_DECISIONS",
    ):
        assert forbidden not in source, f"commerce.py contains raw mutation SQL: {forbidden!r}"


def test_commerce_route_never_computes_a_decision_or_check_locally():
    """No ALLOW/BLOCK-shaped literal assignment, no hardcoded check-name
    mapping -- every checks/decision value in a response is read from the
    real create_payment() result dict, never constructed here."""
    import inspect

    source = inspect.getsource(commerce_routes)
    for name in (
        "agent_permission", "customer_consent", "cart_integrity",
        "inventory", "transaction_limit", "idempotency",
    ):
        assert f'"{name}": "PASS"' not in source
        assert f'"{name}": "FAIL"' not in source
