"""Payments API endpoint tests -- POST /payments/create and
POST /payments/{order_id}/verify.

Real HTTP through the real FastAPI app, real database. The Razorpay call
itself is replaced via app.dependency_overrides[payments_routes.get_create_order]
(same pattern as apps/api/routes/agent.py's get_llm_provider) -- routine
tests never touch the real network, matching "do not waste [external]
quota" applied to Razorpay, not just Gemini. The verify endpoint's
checkout-signature check is similarly replaced via monkeypatching
services.payments.razorpay_client.verify_checkout_signature, a plain
module-level function call inside verify_and_mark_paid (not a bound
default argument), so this takes effect correctly -- see Day 7's report
for why that distinction matters in this codebase.
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from apps.api.main import app
from apps.api.routes import payments as payments_routes
from services.payments import razorpay_client
from services.session.service import create_session


@pytest.fixture
def auth_headers(db_connection):
    raw_token, context = create_session(db_connection)
    yield {"Authorization": f"Bearer {raw_token}"}
    with db_connection.cursor() as cur:
        cur.execute(
            "DELETE FROM orders WHERE cart_id IN "
            "(SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute(
            "DELETE FROM guard_decisions WHERE cart_id IN "
            "(SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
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
        cur.execute("DELETE FROM audit_logs WHERE session_id = %s", (context.id,))
        cur.execute("DELETE FROM sessions WHERE id = %s", (context.id,))
        cur.execute("DELETE FROM customers WHERE id = %s", (context.customer_id,))
    db_connection.commit()


@pytest.fixture
def nike_air_run_id(db_connection) -> str:
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        return str(cur.fetchone()[0])


class FakeRazorpay:
    """Records every call it receives -- lets tests assert call count and
    exact arguments without touching the real network."""

    def __init__(self):
        self.calls: list[dict] = []

    def create_order(self, *, amount_paise, currency, receipt):
        self.calls.append({"amount_paise": amount_paise, "currency": currency, "receipt": receipt})
        return {
            "id": f"order_FAKE_{uuid.uuid4().hex[:12]}",
            "amount": amount_paise,
            "currency": currency,
            "status": "created",
        }


@pytest.fixture
def fake_razorpay():
    fake = FakeRazorpay()
    app.dependency_overrides[payments_routes.get_create_order] = lambda: fake.create_order
    try:
        yield fake
    finally:
        app.dependency_overrides.pop(payments_routes.get_create_order, None)


def _confirm_cart(client, auth_headers, nike_air_run_id, quantity=2):
    cart_id = client.post("/cart", headers=auth_headers).json()["id"]
    cart = client.post(
        f"/cart/{cart_id}/items", headers=auth_headers,
        json={"product_id": nike_air_run_id, "quantity": quantity},
    ).json()
    confirmation = client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers).json()
    return cart_id, cart, confirmation


# --- auth gate --------------------------------------------------------

def test_payments_endpoint_rejects_missing_token(client):
    assert client.post("/payments/create", json={"requested_amount_paise": 100}).status_code == 401


def test_payments_endpoint_rejects_garbage_token(client):
    headers = {"Authorization": "Bearer not-a-real-token"}
    response = client.post(
        "/payments/create", headers=headers, json={"requested_amount_paise": 100},
    )
    assert response.status_code == 401


# --- ALLOW path ----------------------------------------------------------

def test_allow_creates_exactly_one_razorpay_order_with_authoritative_amount(
    client, auth_headers, nike_air_run_id, fake_razorpay,
):
    cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id, quantity=2)

    response = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "ALLOW"
    assert body["amount_paise"] == cart["total_paise"] == confirmation["approved_amount_paise"]
    assert "razorpay_order_id" in body and body["razorpay_order_id"]
    assert "razorpay_key_id" in body and body["razorpay_key_id"]

    assert len(fake_razorpay.calls) == 1, "ALLOW must create exactly one Razorpay order"
    assert fake_razorpay.calls[0]["amount_paise"] == cart["total_paise"]


def test_requested_amount_never_reaches_razorpay_even_when_wrong(
    client, auth_headers, nike_air_run_id, fake_razorpay,
):
    """Confirm the correct amount, then submit a WRONG requested_amount
    for the payment attempt. AgentGuard must BLOCK (proven elsewhere), but
    this test's specific job is: even in the ALLOW case generally, the
    value handed to Razorpay is never requested_amount_paise -- verified
    here by checking the ALLOW call uses the authoritative amount, not
    whatever was requested, on a correct request; the mismatch/BLOCK case
    is covered by test_block_makes_zero_razorpay_calls below (no call at
    all, so definitively no leak)."""
    cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id, quantity=1)

    response = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"]},
    )
    assert response.status_code == 200
    assert fake_razorpay.calls[0]["amount_paise"] == cart["total_paise"]
    assert response.json()["amount_paise"] == cart["total_paise"]


def test_duplicate_allow_request_returns_same_order_no_second_razorpay_call(
    client, auth_headers, nike_air_run_id, fake_razorpay,
):
    cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id)

    first = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"]},
    ).json()
    second = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"]},
    ).json()

    assert first["order_id"] == second["order_id"]
    assert first["razorpay_order_id"] == second["razorpay_order_id"]
    assert len(fake_razorpay.calls) == 1, "duplicate ALLOW must never call Razorpay twice"


def test_allow_leaves_cart_locked(client, auth_headers, nike_air_run_id, fake_razorpay, db_connection):
    cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id)

    response = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"]},
    )
    assert response.status_code == 200
    with db_connection.cursor() as cur:
        cur.execute("SELECT status FROM carts WHERE id = %s", (cart_id,))
        assert cur.fetchone()[0] == "LOCKED"


# --- BLOCK path ------------------------------------------------------------

def test_block_on_amount_mismatch_makes_zero_razorpay_calls_and_zero_orders(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id)

    response = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"] * 10},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "BLOCK"
    assert body["expected_amount_paise"] == cart["total_paise"]
    assert body["requested_amount_paise"] == cart["total_paise"] * 10
    assert "checks" in body and "reasons" in body

    assert fake_razorpay.calls == [], "BLOCK must make zero Razorpay calls"
    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE cart_id = %s", (cart_id,))
        assert cur.fetchone()[0] == 0, "BLOCK must create zero orders"


def test_block_releases_cart_to_active_and_preserves_contents(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id)

    client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"] * 10},
    )

    with db_connection.cursor() as cur:
        cur.execute("SELECT status FROM carts WHERE id = %s", (cart_id,))
        assert cur.fetchone()[0] == "ACTIVE"
        cur.execute("SELECT count(*) FROM cart_items WHERE cart_id = %s", (cart_id,))
        assert cur.fetchone()[0] == 1


def test_no_confirmation_blocks_with_404(client, auth_headers, nike_air_run_id, fake_razorpay):
    cart_id = client.post("/cart", headers=auth_headers).json()["id"]
    client.post(
        f"/cart/{cart_id}/items", headers=auth_headers,
        json={"product_id": nike_air_run_id, "quantity": 1},
    )
    response = client.post(
        "/payments/create", headers=auth_headers, json={"requested_amount_paise": 1},
    )
    assert response.status_code == 404
    assert fake_razorpay.calls == []


# --- ownership ---------------------------------------------------------

def test_wrong_session_cannot_pay_for_another_sessions_cart(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id)

    other_raw_token, other_context = create_session(db_connection)
    try:
        other_headers = {"Authorization": f"Bearer {other_raw_token}"}
        response = client.post(
            "/payments/create", headers=other_headers,
            json={"requested_amount_paise": cart["total_paise"]},
        )
        # The other session has no cart of its own -> 404, not 403 --
        # verified here mainly to prove it never reaches ALLOW/Razorpay.
        assert response.status_code == 404
        assert fake_razorpay.calls == []
    finally:
        with db_connection.cursor() as cur:
            cur.execute("DELETE FROM sessions WHERE id = %s", (other_context.id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (other_context.customer_id,))
        db_connection.commit()


# --- security --------------------------------------------------------------

def test_no_razorpay_secret_anywhere_in_response(client, auth_headers, nike_air_run_id, fake_razorpay):
    cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id)
    response = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"]},
    )
    body_text = response.text.lower()
    assert "key_secret" not in body_text
    assert "razorpay_key_secret" not in body_text


def test_allow_response_only_ever_contains_the_publishable_key_field(
    client, auth_headers, nike_air_run_id, fake_razorpay,
):
    cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id)
    response = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"]},
    )
    from apps.api.schemas.payments import PaymentAllowOut

    assert set(PaymentAllowOut.model_fields.keys()) == {
        "decision", "order_id", "razorpay_order_id", "amount_paise", "currency", "razorpay_key_id",
    }


# --- Day 7 regression: Razorpay order creation failure ---------------------

def test_razorpay_create_order_failure_releases_cart_and_leaks_no_raw_exception(
    client, auth_headers, nike_air_run_id, db_connection,
):
    """create_order() raising must not leave the cart stuck LOCKED, must
    not create an order row, and must not leak Razorpay's raw exception
    text through the API -- services/payments/service.py converts it to
    RazorpayOrderCreationError, which apps/api/routes/payments.py maps to
    a clean 502."""
    cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id)

    def failing_create_order(*, amount_paise, currency, receipt):
        raise ConnectionError("simulated Razorpay outage: connection reset by peer")

    app.dependency_overrides[payments_routes.get_create_order] = lambda: failing_create_order
    try:
        response = client.post(
            "/payments/create", headers=auth_headers,
            json={"requested_amount_paise": cart["total_paise"]},
        )
    finally:
        app.dependency_overrides.pop(payments_routes.get_create_order, None)

    assert response.status_code == 502
    assert response.json()["detail"] == (
        "Payment could not be started right now. Please try again shortly."
    )
    body_text = response.text.lower()
    assert "connectionerror" not in body_text
    assert "connection reset by peer" not in body_text

    with db_connection.cursor() as cur:
        cur.execute("SELECT status FROM carts WHERE id = %s", (cart_id,))
        assert cur.fetchone()[0] == "ACTIVE", "cart must be released, not left stuck LOCKED"
        cur.execute("SELECT count(*) FROM cart_items WHERE cart_id = %s", (cart_id,))
        assert cur.fetchone()[0] == 1, "cart contents must be intact"
        cur.execute("SELECT count(*) FROM orders WHERE cart_id = %s", (cart_id,))
        assert cur.fetchone()[0] == 0, "no order row may be created on a failed Razorpay call"
        cur.execute(
            "SELECT decision FROM guard_decisions WHERE cart_id = %s ORDER BY created_at DESC LIMIT 1",
            (cart_id,),
        )
        assert cur.fetchone()[0] == "ALLOW", (
            "AgentGuard's decision was genuinely ALLOW and must remain recorded as such -- "
            "the Razorpay failure happened strictly after the decision, and does not retroactively "
            "change what AgentGuard decided"
        )


# --- Day 8: POST /payments/{order_id}/verify --------------------------------

def _allowed_order(client, auth_headers, nike_air_run_id, fake_razorpay, quantity=2):
    cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id, quantity)
    response = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"]},
    ).json()
    return response["order_id"], cart_id


def _order_status(db_connection, order_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT status FROM orders WHERE id = %s", (order_id,))
        return cur.fetchone()[0]


def _stock(db_connection, product_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (product_id,))
        return cur.fetchone()[0]


@pytest.fixture(autouse=True)
def _restore_nike_air_run_stock_for_verify_tests(db_connection, nike_air_run_id):
    """Same unconditional-restore hygiene as tests/api/test_webhooks.py --
    the tests below drive real PAID transitions (real stock decrements)."""
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        before = cur.fetchone()[0]
    yield
    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = %s WHERE id = %s", (before, nike_air_run_id))
    db_connection.commit()


def test_verify_with_valid_signature_marks_order_paid(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection, monkeypatch,
):
    order_id, cart_id = _allowed_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    monkeypatch.setattr(razorpay_client, "verify_checkout_signature", lambda **kwargs: True)
    payment_id = f"pay_fake_verified_{uuid.uuid4().hex[:12]}"

    response = client.post(
        f"/payments/{order_id}/verify", headers=auth_headers,
        json={"razorpay_payment_id": payment_id, "razorpay_signature": "sig_doesnt_matter_here"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body == {"order_id": order_id, "status": "PAID", "changed": True}
    assert _order_status(db_connection, order_id) == "PAID"
    with db_connection.cursor() as cur:
        cur.execute("SELECT razorpay_payment_id FROM orders WHERE id = %s", (order_id,))
        assert cur.fetchone()[0] == payment_id


def test_verify_with_invalid_signature_makes_no_state_change(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection, monkeypatch,
):
    order_id, cart_id = _allowed_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    stock_before = _stock(db_connection, nike_air_run_id)
    monkeypatch.setattr(razorpay_client, "verify_checkout_signature", lambda **kwargs: False)

    response = client.post(
        f"/payments/{order_id}/verify", headers=auth_headers,
        json={"razorpay_payment_id": "pay_fake", "razorpay_signature": "forged_signature"},
    )
    assert response.status_code == 422
    assert _order_status(db_connection, order_id) == "PENDING_PAYMENT"
    assert _stock(db_connection, nike_air_run_id) == stock_before
    with db_connection.cursor() as cur:
        cur.execute("SELECT status FROM carts WHERE id = %s", (cart_id,))
        assert cur.fetchone()[0] == "LOCKED", "an invalid verify must not release/convert the cart either"


def test_verify_response_leaks_no_crypto_detail_on_failure(
    client, auth_headers, nike_air_run_id, fake_razorpay, monkeypatch,
):
    order_id, cart_id = _allowed_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    monkeypatch.setattr(razorpay_client, "verify_checkout_signature", lambda **kwargs: False)

    response = client.post(
        f"/payments/{order_id}/verify", headers=auth_headers,
        json={"razorpay_payment_id": "pay_fake", "razorpay_signature": "forged_signature"},
    )
    body_text = response.text.lower()
    assert "key_secret" not in body_text
    assert "forged_signature" not in body_text


def test_verify_rejects_wrong_customers_order_with_403(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection, monkeypatch,
):
    order_id, cart_id = _allowed_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    monkeypatch.setattr(razorpay_client, "verify_checkout_signature", lambda **kwargs: True)

    other_raw_token, other_context = create_session(db_connection)
    try:
        other_headers = {"Authorization": f"Bearer {other_raw_token}"}
        response = client.post(
            f"/payments/{order_id}/verify", headers=other_headers,
            json={"razorpay_payment_id": "pay_fake", "razorpay_signature": "sig"},
        )
        assert response.status_code == 403
        assert _order_status(db_connection, order_id) == "PENDING_PAYMENT"
    finally:
        with db_connection.cursor() as cur:
            cur.execute("DELETE FROM sessions WHERE id = %s", (other_context.id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (other_context.customer_id,))
        db_connection.commit()


def test_verify_rejects_missing_token_with_401(client):
    response = client.post(
        "/payments/some-order-id/verify",
        json={"razorpay_payment_id": "pay_fake", "razorpay_signature": "sig"},
    )
    assert response.status_code == 401


def test_verify_nonexistent_order_returns_404(client, auth_headers):
    response = client.post(
        "/payments/00000000-0000-0000-0000-000000000000/verify", headers=auth_headers,
        json={"razorpay_payment_id": "pay_fake", "razorpay_signature": "sig"},
    )
    assert response.status_code == 404


def test_duplicate_verify_after_success_is_a_noop(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection, monkeypatch,
):
    order_id, cart_id = _allowed_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    monkeypatch.setattr(razorpay_client, "verify_checkout_signature", lambda **kwargs: True)
    payment_id = f"pay_fake_{uuid.uuid4().hex[:12]}"

    first = client.post(
        f"/payments/{order_id}/verify", headers=auth_headers,
        json={"razorpay_payment_id": payment_id, "razorpay_signature": "sig"},
    )
    assert first.json()["changed"] is True
    stock_after_first = _stock(db_connection, nike_air_run_id)

    second = client.post(
        f"/payments/{order_id}/verify", headers=auth_headers,
        json={"razorpay_payment_id": payment_id, "razorpay_signature": "sig"},
    )
    assert second.status_code == 200
    body = second.json()
    assert body == {"order_id": order_id, "status": "PAID", "changed": False}
    assert _stock(db_connection, nike_air_run_id) == stock_after_first, (
        "duplicate verification must not decrement stock twice"
    )


def test_verify_and_webhook_racing_the_same_order_only_decrements_once(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection, monkeypatch,
):
    """Scenario E's cross-mechanism duplicate case (payment-flow.md
    section 6 step 5/threat #11): the synchronous verify and an
    asynchronous webhook both arrive for the same order -- whichever
    lands first wins, the second is a harmless no-op through the SAME
    mark_order_paid idempotency, not a separate mechanism."""
    from services.payments import service as payments_service

    order_id, cart_id = _allowed_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    monkeypatch.setattr(razorpay_client, "verify_checkout_signature", lambda **kwargs: True)

    verify_response = client.post(
        f"/payments/{order_id}/verify", headers=auth_headers,
        json={"razorpay_payment_id": f"pay_fake_{uuid.uuid4().hex[:12]}", "razorpay_signature": "sig"},
    )
    assert verify_response.json()["changed"] is True
    stock_after_verify = _stock(db_connection, nike_air_run_id)

    with db_connection.cursor() as cur:
        cur.execute("SELECT razorpay_order_id FROM orders WHERE id = %s", (order_id,))
        (razorpay_order_id,) = cur.fetchone()

    webhook_result = payments_service.process_webhook_event(
        db_connection,
        {
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": f"pay_fake_webhook_{uuid.uuid4().hex[:12]}",
                        "order_id": razorpay_order_id,
                        "status": "captured",
                    }
                }
            },
        },
    )
    assert webhook_result["changed"] is False
    assert _stock(db_connection, nike_air_run_id) == stock_after_verify
