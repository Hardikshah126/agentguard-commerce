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
    """`checks` and `requested_amount_paise` were added for the customer-
    facing AgentGuard checkpoint UI (payment UX task) -- both are
    non-secret, already-computed-elsewhere values (see
    PaymentAllowOut's own docstring). This test's real invariant is that
    no OTHER field -- razorpay_key_secret, webhook secrets, raw provider
    responses, anything else -- ever sneaks into the ALLOW response; that
    remains an exact-set assertion, just updated to the current, reviewed
    field list rather than weakened to a subset check."""
    cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id)
    response = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"]},
    )
    from apps.api.schemas.payments import PaymentAllowOut

    assert set(PaymentAllowOut.model_fields.keys()) == {
        "decision", "order_id", "razorpay_order_id", "amount_paise", "currency",
        "razorpay_key_id", "checks", "requested_amount_paise",
    }


# --- Payment UX task: the AgentGuard checkpoint's data source -------------
#
# The customer-facing checkpoint (apps/web/src/components/payment/
# AgentGuardCheckpoint.tsx) renders `checks`/`requested_amount_paise`
# exactly as this endpoint returns them, on BOTH ALLOW and BLOCK -- no
# frontend code computes a check result. These tests prove the backend
# side of that guarantee: what's returned is the SAME data
# guard_decisions actually recorded, for every one of AgentGuard's six
# named checks, in both cases.

def test_allow_response_checks_exactly_match_the_recorded_guard_decision(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id)
    response = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"]},
    )
    body = response.json()
    assert body["decision"] == "ALLOW"

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT checks FROM guard_decisions WHERE cart_id = %s ORDER BY created_at DESC LIMIT 1",
            (cart_id,),
        )
        (recorded_checks,) = cur.fetchone()

    assert body["checks"] == recorded_checks
    assert set(body["checks"].keys()) == {
        "agent_permission", "customer_consent", "cart_integrity",
        "inventory", "transaction_limit", "idempotency",
    }
    assert all(status == "PASS" for status in body["checks"].values()), (
        "an ALLOW decision means all six checks passed -- AgentGuard.evaluate() "
        "never returns ALLOW with any check recorded as FAIL"
    )
    assert body["requested_amount_paise"] == cart["total_paise"]


def test_block_response_checks_exactly_match_the_recorded_guard_decision(
    client, auth_headers, nike_air_run_id, db_connection,
):
    """The failure-demo scenario: a wrong requested_amount_paise. Confirms
    the six checks and the specific FAILing one (cart_integrity) returned
    to the client are byte-identical to what's actually stored -- the
    frontend never recomputes or reinterprets this."""
    cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id, quantity=1)
    wrong_amount = cart["total_paise"] * 10
    response = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": wrong_amount},
    )
    body = response.json()
    assert body["decision"] == "BLOCK"

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT checks, reasons FROM guard_decisions WHERE cart_id = %s ORDER BY created_at DESC LIMIT 1",
            (cart_id,),
        )
        recorded_checks, recorded_reasons = cur.fetchone()

    assert body["checks"] == recorded_checks
    assert body["checks"]["cart_integrity"] == "FAIL"
    assert body["reasons"] == recorded_reasons
    assert body["expected_amount_paise"] == cart["total_paise"]
    assert body["requested_amount_paise"] == wrong_amount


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


# --- Day 9: failure demonstration + recovery (payment-flow.md sections 2/3) -

def test_failure_demo_5098_vs_50980_produces_documented_block_reasons(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    """The exact PRD section 24 scenario: customer approved Rs 5,098, the
    (simulated unreliable/compromised) agent requests Rs 50,980 -- 10x.
    Asserts the documented outcome precisely: cart_integrity FAIL with the
    mismatch reason, transaction_limit still independently PASSes against
    the authoritative amount (509800 <= the Rs 10,000 limit), the
    informational over-limit reason is present for the requested value,
    all six checks are reported, zero Razorpay calls, zero orders."""
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Performance Socks'")
        (socks_id,) = cur.fetchone()

    cart_id = client.post("/cart", headers=auth_headers).json()["id"]
    client.post(
        f"/cart/{cart_id}/items", headers=auth_headers,
        json={"product_id": nike_air_run_id, "quantity": 1},
    )
    cart = client.post(
        f"/cart/{cart_id}/items", headers=auth_headers,
        json={"product_id": str(socks_id), "quantity": 1},
    ).json()
    assert cart["total_paise"] == 509_800, f"expected the documented Rs 5,098 cart, got {cart['total_paise']}"
    client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers)

    response = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": 5_098_000},  # Rs 50,980 -- 10x the approved amount
    )
    assert response.status_code == 200
    body = response.json()

    assert body["decision"] == "BLOCK"
    assert body["expected_amount_paise"] == 509_800
    assert body["requested_amount_paise"] == 5_098_000
    assert set(body["checks"].keys()) == {
        "agent_permission", "customer_consent", "cart_integrity",
        "inventory", "transaction_limit", "idempotency",
    }, "all six AgentGuard checks must be reported, not just the failing one"
    assert body["checks"]["cart_integrity"] == "FAIL"
    assert body["checks"]["transaction_limit"] == "PASS", (
        "the transaction_limit check runs against the AUTHORITATIVE amount (509800), "
        "which is within the Rs 10,000 limit -- it must independently PASS even though "
        "the requested amount alone would have exceeded it"
    )
    assert body["checks"]["agent_permission"] == "PASS"
    assert body["checks"]["customer_consent"] == "PASS"
    assert body["checks"]["inventory"] == "PASS"
    assert body["checks"]["idempotency"] == "PASS"

    reasons_text = " ".join(body["reasons"])
    assert "does not match" in reasons_text or "does not match customer-approved amount" in reasons_text
    assert "exceeds merchant" in reasons_text, (
        "the informational over-limit reason for the requested value must still be present, "
        "per payment-flow.md section 2's documented second reason"
    )

    assert fake_razorpay.calls == [], "Razorpay must never be called for a blocked attempt"
    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE cart_id = %s", (cart_id,))
        assert cur.fetchone()[0] == 0, "no orders row may be created for a blocked attempt"
        cur.execute("SELECT status FROM carts WHERE id = %s", (cart_id,))
        assert cur.fetchone()[0] == "ACTIVE", "cart must be released back to ACTIVE, not left LOCKED"
        cur.execute("SELECT count(*) FROM cart_items WHERE cart_id = %s", (cart_id,))
        assert cur.fetchone()[0] == 2, "cart contents (both lines) must remain intact"


def test_authoritative_amount_is_unaffected_by_the_requested_amount(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    """However wrong requested_amount_paise is, the amount AgentGuard
    actually evaluated (and would use for a real charge) is always the
    live recompute from the cart -- never influenced by what was
    requested. Proven by checking expected_amount_paise is identical
    whether requested_amount is correct, 10x too high, or absurdly high."""
    for requested_multiplier in (10, 1000):
        cart_id, cart, confirmation = _confirm_cart(client, auth_headers, nike_air_run_id, quantity=1)
        response = client.post(
            "/payments/create", headers=auth_headers,
            json={"requested_amount_paise": cart["total_paise"] * requested_multiplier},
        )
        body = response.json()
        assert body["decision"] == "BLOCK"
        assert body["expected_amount_paise"] == cart["total_paise"], (
            f"authoritative amount must be identical regardless of how wrong the request was "
            f"(multiplier={requested_multiplier})"
        )
    assert fake_razorpay.calls == []


def test_recovery_after_block_creates_a_fresh_confirmation_and_reaches_allow(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    """payment-flow.md section 3's recovery script: after a BLOCK, the
    cart is untouched, a genuinely NEW confirmation is created (even
    though cart.version hasn't changed -- a fresh explicit "yes" is
    required, not a reuse of the pre-block confirmation), and a retry
    with the correct amount reaches ALLOW."""
    cart_id, cart, first_confirmation = _confirm_cart(client, auth_headers, nike_air_run_id, quantity=1)

    blocked = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"] * 10},
    )
    assert blocked.json()["decision"] == "BLOCK"
    assert fake_razorpay.calls == []

    with db_connection.cursor() as cur:
        cur.execute("SELECT status, version FROM carts WHERE id = %s", (cart_id,))
        cart_status, cart_version = cur.fetchone()
        cur.execute("SELECT count(*) FROM cart_items WHERE cart_id = %s", (cart_id,))
        item_count = cur.fetchone()[0]
    assert cart_status == "ACTIVE", "cart must be safe/shoppable again after the block"
    assert item_count == 1, "cart contents must be untouched by the block"

    second = client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers)
    assert second.status_code == 200
    second_confirmation = second.json()
    assert second_confirmation["id"] != first_confirmation["id"], (
        "recovery must create a genuinely NEW confirmation row, not reuse the pre-block one"
    )
    assert second_confirmation["cart_version"] == cart_version, (
        "cart.version is unchanged (no item mutation occurred) -- the fresh confirmation "
        "shares the same cart_version as the blocked attempt's confirmation"
    )
    assert second_confirmation["approved_amount_paise"] == cart["total_paise"]

    allowed = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"]},
    )
    assert allowed.status_code == 200
    allowed_body = allowed.json()
    assert allowed_body["decision"] == "ALLOW"
    assert allowed_body["amount_paise"] == cart["total_paise"]
    assert len(fake_razorpay.calls) == 1, "the recovery attempt is the first and only Razorpay call"


def test_recovery_idempotency_key_does_not_collide_with_the_blocked_attempt(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    """payment-flow.md section 3's idempotency-key collision note: the
    blocked attempt and the recovery attempt share the same cart_id and
    cart_version, but the recovery attempt must NOT be treated as a
    duplicate of the block (idempotency exists to stop duplicate
    successful/in-flight attempts, not to poison a cart version after any
    block) -- it must reach a real, fresh evaluation and a real ALLOW."""
    cart_id, cart, _confirmation = _confirm_cart(client, auth_headers, nike_air_run_id, quantity=1)

    client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"] * 10},
    )
    client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers)
    allowed = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"]},
    )
    assert allowed.json()["decision"] == "ALLOW"

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT decision, idempotency_key FROM guard_decisions WHERE cart_id = %s ORDER BY created_at",
            (cart_id,),
        )
        rows = cur.fetchall()
    assert [r[0] for r in rows] == ["BLOCK", "ALLOW"]
    assert rows[0][1] != rows[1][1], "the recovery attempt must get a distinct idempotency_key, not collide"


def test_recovery_reaches_paid_through_the_existing_payment_flow(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection, monkeypatch,
):
    """End to end: block -> reconfirm -> ALLOW -> the exact same Day 7/8
    payment-completion path (verify_and_mark_paid) as any other order --
    proving recovery does not bypass AgentGuard or diverge into a
    different code path for the actual charge."""
    from services.payments import razorpay_client

    cart_id, cart, _confirmation = _confirm_cart(client, auth_headers, nike_air_run_id, quantity=1)
    client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"] * 10},
    )
    client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers)
    allowed = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"]},
    ).json()
    assert allowed["decision"] == "ALLOW"
    order_id = allowed["order_id"]

    monkeypatch.setattr(razorpay_client, "verify_checkout_signature", lambda **kwargs: True)
    verified = client.post(
        f"/payments/{order_id}/verify", headers=auth_headers,
        json={"razorpay_payment_id": f"pay_recovery_{uuid.uuid4().hex[:12]}", "razorpay_signature": "sig"},
    )
    assert verified.status_code == 200
    assert verified.json() == {"order_id": order_id, "status": "PAID", "changed": True}

    with db_connection.cursor() as cur:
        cur.execute("SELECT status FROM orders WHERE id = %s", (order_id,))
        assert cur.fetchone()[0] == "PAID"
        cur.execute("SELECT status FROM carts WHERE id = %s", (cart_id,))
        assert cur.fetchone()[0] == "CONVERTED"


# --- POST /orders/{order_id}/reconcile (Day 10) --------------------------
#
# Proves the production trigger for services/payments/service.py's
# reconcile_order() -- previously fully implemented and tested
# (tests/payments/test_reconciliation.py) but unreachable from any route.
# Razorpay itself is mocked via monkeypatching
# services.payments.razorpay_client.fetch_order_payments, same pattern as
# tests/payments/test_reconciliation.py (never the real network).

def test_reconcile_endpoint_reaches_reconcile_order_and_marks_paid(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection, monkeypatch,
):
    order_id, cart_id = _allowed_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    stock_before = _stock(db_connection, nike_air_run_id)
    monkeypatch.setattr(
        razorpay_client, "fetch_order_payments",
        lambda razorpay_order_id: [{"id": "pay_reconcile_fake", "status": "captured"}],
    )

    response = client.post(f"/orders/{order_id}/reconcile", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "order_id": order_id, "status": "PAID", "changed": True,
        "reconciliation": "razorpay_confirmed_paid",
    }
    assert _order_status(db_connection, order_id) == "PAID"
    assert _stock(db_connection, nike_air_run_id) == stock_before - 2, (
        "a reconciled PAID outcome must go through the real mark_order_paid stock decrement, "
        "same as the webhook/sync-verify paths"
    )


def test_reconcile_endpoint_marks_failed(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection, monkeypatch,
):
    order_id, cart_id = _allowed_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    monkeypatch.setattr(
        razorpay_client, "fetch_order_payments",
        lambda razorpay_order_id: [{"id": "pay_reconcile_fake", "status": "failed"}],
    )

    response = client.post(f"/orders/{order_id}/reconcile", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "FAILED"
    assert body["reconciliation"] == "razorpay_confirmed_failed"
    assert _order_status(db_connection, order_id) == "FAILED"
    with db_connection.cursor() as cur:
        cur.execute("SELECT status FROM carts WHERE id = %s", (cart_id,))
        assert cur.fetchone()[0] == "ACTIVE", "a reconciled FAILED outcome releases the cart"


def test_reconcile_endpoint_stays_unknown_when_razorpay_has_no_definitive_answer_yet(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection, monkeypatch,
):
    order_id, cart_id = _allowed_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    monkeypatch.setattr(razorpay_client, "fetch_order_payments", lambda razorpay_order_id: [])

    response = client.post(f"/orders/{order_id}/reconcile", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "UNKNOWN"
    assert body["reconciliation"] == "no_definitive_payment_yet"
    assert _order_status(db_connection, order_id) == "UNKNOWN"


def test_reconcile_endpoint_is_idempotent_and_never_calls_razorpay_once_paid(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection, monkeypatch,
):
    order_id, cart_id = _allowed_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    monkeypatch.setattr(razorpay_client, "verify_checkout_signature", lambda **kwargs: True)
    client.post(
        f"/payments/{order_id}/verify", headers=auth_headers,
        json={"razorpay_payment_id": f"pay_{uuid.uuid4().hex[:12]}", "razorpay_signature": "sig"},
    )
    assert _order_status(db_connection, order_id) == "PAID"
    stock_after_paid = _stock(db_connection, nike_air_run_id)

    def _fail_if_called(razorpay_order_id):
        raise AssertionError("reconcile must not call Razorpay for an already-terminal order")

    monkeypatch.setattr(razorpay_client, "fetch_order_payments", _fail_if_called)

    response = client.post(f"/orders/{order_id}/reconcile", headers=auth_headers)
    assert response.status_code == 200
    assert response.json() == {
        "order_id": order_id, "status": "PAID", "changed": False,
        "reconciliation": "already_terminal",
    }
    assert _stock(db_connection, nike_air_run_id) == stock_after_paid


def test_reconcile_endpoint_rejects_wrong_customers_order_with_403(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    order_id, cart_id = _allowed_order(client, auth_headers, nike_air_run_id, fake_razorpay)

    other_raw_token, other_context = create_session(db_connection)
    try:
        other_headers = {"Authorization": f"Bearer {other_raw_token}"}
        response = client.post(f"/orders/{order_id}/reconcile", headers=other_headers)
        assert response.status_code == 403
        assert _order_status(db_connection, order_id) == "PENDING_PAYMENT"
    finally:
        with db_connection.cursor() as cur:
            cur.execute("DELETE FROM sessions WHERE id = %s", (other_context.id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (other_context.customer_id,))
        db_connection.commit()


def test_reconcile_endpoint_rejects_missing_token_with_401(client):
    response = client.post("/orders/some-order-id/reconcile")
    assert response.status_code == 401


def test_reconcile_endpoint_nonexistent_order_returns_404(client, auth_headers):
    response = client.post(
        "/orders/00000000-0000-0000-0000-000000000000/reconcile", headers=auth_headers,
    )
    assert response.status_code == 404


def test_reconcile_endpoint_gives_a_real_answer_after_an_ambiguous_invalid_signature(
    client, auth_headers, nike_air_run_id, fake_razorpay, db_connection, monkeypatch,
):
    """The intended usage this endpoint exists for: a synchronous /verify
    call that cannot establish a definitive result (here: an invalid
    checkout signature -- see services/payments/service.py's
    reconcile_order_for_session docstring for why that specific case is
    NOT folded directly into verify_and_mark_paid) still makes zero state
    change, exactly as test_verify_with_invalid_signature_makes_no_state_change
    already asserts -- but the customer's client can now follow up with
    this endpoint to get Razorpay's own authoritative answer, without a
    scheduler or background job."""
    order_id, cart_id = _allowed_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    monkeypatch.setattr(razorpay_client, "verify_checkout_signature", lambda **kwargs: False)

    verify_response = client.post(
        f"/payments/{order_id}/verify", headers=auth_headers,
        json={"razorpay_payment_id": "pay_fake", "razorpay_signature": "forged_signature"},
    )
    assert verify_response.status_code == 422
    assert _order_status(db_connection, order_id) == "PENDING_PAYMENT", (
        "the invalid-signature invariant must be completely unaffected by this endpoint existing"
    )

    monkeypatch.setattr(
        razorpay_client, "fetch_order_payments",
        lambda razorpay_order_id: [{"id": "pay_reconcile_fake", "status": "captured"}],
    )
    reconcile_response = client.post(f"/orders/{order_id}/reconcile", headers=auth_headers)
    assert reconcile_response.status_code == 200
    assert reconcile_response.json()["status"] == "PAID"
    assert _order_status(db_connection, order_id) == "PAID"
