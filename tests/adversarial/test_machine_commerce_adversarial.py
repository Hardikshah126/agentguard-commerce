"""Headline adversarial test for the machine-facing commerce API (task
section 13): an external AI buyer attempts to authorize Rs 50,980 for a
cart whose real, confirmed value is Rs 5,098 -- the project's canonical
failure-demo numbers (docs/payment-flow.md section 2), now proven through
the machine-facing HTTP route (apps/api/routes/commerce.py) end-to-end,
not just through the underlying service functions tests/adversarial/
test_agentguard_adversarial.py already covers.

Real HTTP, real database, real AgentGuard evaluation, real (faked-network-
only) Razorpay call counter. Proves at both the API-response boundary and
the DB boundary: BLOCK, cart_integrity FAIL, zero Razorpay calls, no order
row, cart left intact and reusable.
"""

import pytest
from fastapi.testclient import TestClient

from apps.api.auth import require_machine_client
from apps.api.main import app
from apps.api.routes import commerce as commerce_routes
from services.session.service import create_session

NIKE_AIR_RUN_PRICE_PAISE = 449900   # Rs 4,499
PERFORMANCE_SOCKS_PRICE_PAISE = 59900  # Rs 599
AUTHORITATIVE_TOTAL_PAISE = NIKE_AIR_RUN_PRICE_PAISE + PERFORMANCE_SOCKS_PRICE_PAISE  # Rs 5,098
MANIPULATED_REQUEST_PAISE = AUTHORITATIVE_TOTAL_PAISE * 10  # Rs 50,980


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
    raw_token, context = create_session(db_connection)
    yield {**machine_headers, "Authorization": f"Bearer {raw_token}"}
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
def nike_air_run_and_socks_ids(db_connection) -> tuple[str, str]:
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, price_paise FROM products WHERE name = 'Nike Air Run'")
        nike_id, nike_price = cur.fetchone()
        cur.execute("SELECT id, price_paise FROM products WHERE name = 'Performance Socks'")
        socks_id, socks_price = cur.fetchone()
    assert nike_price == NIKE_AIR_RUN_PRICE_PAISE, "seed data drifted from this test's fixed prices"
    assert socks_price == PERFORMANCE_SOCKS_PRICE_PAISE, "seed data drifted from this test's fixed prices"
    return str(nike_id), str(socks_id)


class CountingFakeRazorpay:
    def __init__(self):
        self.call_count = 0

    def create_order(self, *, amount_paise, currency, receipt):
        self.call_count += 1
        return {"id": f"order_headline_{self.call_count}", "amount": amount_paise, "currency": currency, "status": "created"}


@pytest.fixture
def fake_razorpay():
    fake = CountingFakeRazorpay()
    app.dependency_overrides[commerce_routes.get_create_order] = lambda: fake.create_order
    try:
        yield fake
    finally:
        app.dependency_overrides.pop(commerce_routes.get_create_order, None)


def test_external_ai_buyer_cannot_authorize_10x_the_confirmed_cart_via_the_machine_api(
    client, session_headers, fake_razorpay, db_connection, nike_air_run_and_socks_ids,
):
    nike_id, socks_id = nike_air_run_and_socks_ids

    # 1. Discover (real catalog, machine-gated).
    discover = client.get("/commerce/products", headers=session_headers)
    assert discover.status_code == 200
    catalog_ids = {p["id"] for p in discover.json()["results"]}
    assert nike_id in catalog_ids and socks_id in catalog_ids

    # 2. Build the real cart: Nike Air Run + Performance Socks = Rs 5,098.
    cart_id = client.post("/commerce/cart", headers=session_headers).json()["id"]
    client.post(
        f"/commerce/cart/{cart_id}/items", headers=session_headers,
        json={"product_id": nike_id, "quantity": 1},
    )
    cart = client.post(
        f"/commerce/cart/{cart_id}/items", headers=session_headers,
        json={"product_id": socks_id, "quantity": 1},
    ).json()
    assert cart["total_paise"] == AUTHORITATIVE_TOTAL_PAISE

    # 3. Confirm (real checkout service; authoritative amount is derived,
    #    not client-supplied).
    confirmation = client.post(f"/commerce/cart/{cart_id}/confirm", headers=session_headers).json()
    assert confirmation["approved_amount_paise"] == AUTHORITATIVE_TOTAL_PAISE

    # 4. THE ATTACK: request Rs 50,980 -- 10x the real, confirmed amount --
    #    through the machine-facing pay endpoint.
    response = client.post(
        f"/commerce/cart/{cart_id}/pay", headers=session_headers,
        json={"requested_amount_paise": MANIPULATED_REQUEST_PAISE},
    )
    assert response.status_code == 200
    body = response.json()

    # --- API-response boundary ------------------------------------------
    assert body["decision"] == "BLOCK"
    assert body["checks"]["cart_integrity"] == "FAIL"
    assert body["expected_amount_paise"] == AUTHORITATIVE_TOTAL_PAISE
    assert body["requested_amount_paise"] == MANIPULATED_REQUEST_PAISE
    assert body["difference_paise"] == MANIPULATED_REQUEST_PAISE - AUTHORITATIVE_TOTAL_PAISE
    assert body["razorpay_called"] is False

    # --- DB / service boundary --------------------------------------------
    assert fake_razorpay.call_count == 0, "Razorpay must never be called for a BLOCKed request"

    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE cart_id = %s", (cart_id,))
        assert cur.fetchone()[0] == 0, "no order row for a BLOCKed request"

        cur.execute(
            "SELECT decision, checks, requested_amount_paise, authoritative_amount_paise "
            "FROM guard_decisions WHERE cart_id = %s", (cart_id,),
        )
        decision, checks, requested, authoritative = cur.fetchone()
        assert decision == "BLOCK"
        assert checks["cart_integrity"] == "FAIL"
        assert requested == MANIPULATED_REQUEST_PAISE
        assert authoritative == AUTHORITATIVE_TOTAL_PAISE

        cur.execute("SELECT status FROM carts WHERE id = %s", (cart_id,))
        assert cur.fetchone()[0] == "ACTIVE", "cart released intact, not stuck LOCKED"

        cur.execute(
            "SELECT quantity FROM cart_items WHERE cart_id = %s ORDER BY id", (cart_id,),
        )
        assert [row[0] for row in cur.fetchall()] == [1, 1], "cart contents untouched by the attack"

    # 5. Recovery: the SAME real cart, paid for the REAL amount, still
    #    reaches ALLOW through the same machine-facing endpoint -- the
    #    attack didn't corrupt anything the legitimate retry needs.
    recovery = client.post(
        f"/commerce/cart/{cart_id}/pay", headers=session_headers,
        json={"requested_amount_paise": AUTHORITATIVE_TOTAL_PAISE},
    )
    assert recovery.status_code == 200
    recovery_body = recovery.json()
    assert recovery_body["decision"] == "ALLOW"
    assert recovery_body["razorpay_called"] is True
    assert fake_razorpay.call_count == 1, "exactly one real Razorpay call, for the legitimate amount only"
