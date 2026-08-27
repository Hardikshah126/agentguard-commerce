"""POST /webhooks/razorpay -- HTTP-layer tests for the actual signature
mechanism (security.md section 5, AD-11): raw request body, the
X-Razorpay-Signature header, and constant-time HMAC comparison. Business
logic after a signature verifies (idempotency, unknown-order handling,
event dispatch) is covered at the service layer in
tests/payments/test_webhooks.py -- this file's job is specifically to
prove the HTTP boundary verifies the EXACT raw bytes, rejects every way a
signature can be wrong, and never leaks crypto detail.

The real RAZORPAY_WEBHOOK_SECRET in this environment's .env is present
but empty (see the Day 8 final report) -- razorpay_client.get_settings is
monkeypatched here to a known test secret so this mechanism can be
exercised end-to-end without it.
"""

import hashlib
import hmac
import json
import types
import uuid

import pytest
from fastapi.testclient import TestClient

from apps.api.main import app
from apps.api.routes import payments as payments_routes
from services.payments import razorpay_client
from services.session.service import create_session

TEST_WEBHOOK_SECRET = "day8_test_webhook_secret_do_not_use_in_prod"


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def webhook_secret(monkeypatch):
    fake_settings = types.SimpleNamespace(razorpay_webhook_secret=TEST_WEBHOOK_SECRET)
    monkeypatch.setattr(razorpay_client, "get_settings", lambda: fake_settings)
    return TEST_WEBHOOK_SECRET


@pytest.fixture
def auth_headers(db_connection):
    raw_token, context = create_session(db_connection)
    yield {"Authorization": f"Bearer {raw_token}"}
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
def _restore_nike_air_run_stock(db_connection, nike_air_run_id):
    """Several tests below drive a real order to PAID over HTTP, which
    genuinely decrements stock (AD-10) -- restored unconditionally after
    every test so repeated suite runs don't cumulatively deplete shared
    seed stock across test files. No test in this file asserts an
    absolute stock value, only deltas, so this has no effect on what is
    actually verified."""
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        before = cur.fetchone()[0]
    yield
    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = %s WHERE id = %s", (before, nike_air_run_id))
    db_connection.commit()


class FakeRazorpay:
    def __init__(self):
        self.calls: list[dict] = []

    def create_order(self, *, amount_paise, currency, receipt):
        order_id = f"order_FAKE_{uuid.uuid4().hex[:12]}"
        self.calls.append({"amount_paise": amount_paise, "currency": currency, "receipt": receipt, "id": order_id})
        return {"id": order_id, "amount": amount_paise, "currency": currency, "status": "created"}


@pytest.fixture
def fake_razorpay():
    fake = FakeRazorpay()
    app.dependency_overrides[payments_routes.get_create_order] = lambda: fake.create_order
    try:
        yield fake
    finally:
        app.dependency_overrides.pop(payments_routes.get_create_order, None)


def _pending_order(client, auth_headers, nike_air_run_id, fake_razorpay, quantity=2):
    """Drives a real order through the ALLOW path over real HTTP, using
    the fake Razorpay order-creation override -- the same fixture pattern
    tests/api/test_payments.py already established. Returns
    (order_id, razorpay_order_id, cart_id)."""
    cart_id = client.post("/cart", headers=auth_headers).json()["id"]
    cart = client.post(
        f"/cart/{cart_id}/items", headers=auth_headers,
        json={"product_id": nike_air_run_id, "quantity": quantity},
    ).json()
    client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers)
    response = client.post(
        "/payments/create", headers=auth_headers,
        json={"requested_amount_paise": cart["total_paise"]},
    ).json()
    return response["order_id"], response["razorpay_order_id"], cart_id


def _sign(secret: str, raw_body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def _captured_body(razorpay_order_id: str, razorpay_payment_id: str = "pay_fake_1", **extra) -> bytes:
    event = {
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {"id": razorpay_payment_id, "order_id": razorpay_order_id, "status": "captured"}
            }
        },
        **extra,
    }
    return json.dumps(event).encode("utf-8")


def _stock(db_connection, product_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (product_id,))
        return cur.fetchone()[0]


def _order_status(db_connection, order_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT status FROM orders WHERE id = %s", (order_id,))
        return cur.fetchone()[0]


# --- no customer auth required (it's Razorpay calling, not a session) ---

def test_webhook_endpoint_has_no_bearer_auth_requirement(client, webhook_secret):
    """A request with NO Authorization header at all must still reach
    signature verification (and be rejected there, not by a 401 auth
    gate) -- proves this route genuinely has no require_session
    dependency."""
    body = _captured_body("order_does_not_matter_for_this_test")
    response = client.post(
        "/webhooks/razorpay", content=body,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": "garbage"},
    )
    assert response.status_code == 400, "must fail on signature, never on missing bearer auth (401)"


# --- signature verification: raw body, exact bytes -----------------------

def test_valid_signature_over_exact_raw_body_is_accepted(
    client, webhook_secret, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    order_id, razorpay_order_id, cart_id = _pending_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    body = _captured_body(razorpay_order_id)
    signature = _sign(webhook_secret, body)

    response = client.post(
        "/webhooks/razorpay", content=body,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": signature},
    )
    assert response.status_code == 200
    assert _order_status(db_connection, order_id) == "PAID"


def test_missing_signature_header_is_rejected_with_no_mutation(
    client, webhook_secret, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    order_id, razorpay_order_id, cart_id = _pending_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    body = _captured_body(razorpay_order_id)

    response = client.post("/webhooks/razorpay", content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == 400
    assert _order_status(db_connection, order_id) == "PENDING_PAYMENT"


def test_incorrect_signature_is_rejected_with_no_mutation(
    client, webhook_secret, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    order_id, razorpay_order_id, cart_id = _pending_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    body = _captured_body(razorpay_order_id)

    response = client.post(
        "/webhooks/razorpay", content=body,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": "0" * 64},
    )
    assert response.status_code == 400
    assert _order_status(db_connection, order_id) == "PENDING_PAYMENT"


def test_correct_body_signed_with_wrong_secret_is_rejected(
    client, webhook_secret, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    """The exact scenario a spoofed webhook would look like: a
    well-formed, correctly-shaped body, signed with SOME secret -- just
    not the right one."""
    order_id, razorpay_order_id, cart_id = _pending_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    body = _captured_body(razorpay_order_id)
    wrong_signature = _sign("attacker_controlled_wrong_secret", body)

    response = client.post(
        "/webhooks/razorpay", content=body,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": wrong_signature},
    )
    assert response.status_code == 400
    assert _order_status(db_connection, order_id) == "PENDING_PAYMENT"


def test_tampered_body_after_signing_is_rejected(
    client, webhook_secret, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    """Signature computed over the genuine body, then the body is
    modified before sending (e.g. an attacker changing order_id to point
    at a different order) -- must be rejected even though a signature IS
    present and was valid for something."""
    order_id, razorpay_order_id, cart_id = _pending_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    genuine_body = _captured_body(razorpay_order_id)
    signature = _sign(webhook_secret, genuine_body)

    tampered_body = _captured_body(razorpay_order_id, razorpay_payment_id="pay_attacker_substituted")
    assert tampered_body != genuine_body

    response = client.post(
        "/webhooks/razorpay", content=tampered_body,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": signature},
    )
    assert response.status_code == 400
    assert _order_status(db_connection, order_id) == "PENDING_PAYMENT"


def test_verification_is_over_raw_bytes_not_reparsed_json(
    client, webhook_secret, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    """Proves the mechanism is byte-exact, not "parse then compare
    logical JSON": two byte encodings of the SAME logical event (compact
    vs. pretty-printed with different whitespace) are different raw
    bodies. A signature computed over one must be rejected when the OTHER
    encoding is sent, even though both parse to an identical object."""
    order_id, razorpay_order_id, cart_id = _pending_order(client, auth_headers, nike_air_run_id, fake_razorpay)

    event = {
        "event": "payment.captured",
        "payload": {
            "payment": {"entity": {"id": "pay_fake_1", "order_id": razorpay_order_id, "status": "captured"}}
        },
    }
    compact_body = json.dumps(event, separators=(",", ":")).encode("utf-8")
    pretty_body = json.dumps(event, indent=2).encode("utf-8")
    assert compact_body != pretty_body
    assert json.loads(compact_body) == json.loads(pretty_body), "must be the same logical event"

    signature_for_compact = _sign(webhook_secret, compact_body)

    # Sending the differently-encoded (but logically identical) body with
    # the compact body's signature must be rejected.
    rejected = client.post(
        "/webhooks/razorpay", content=pretty_body,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": signature_for_compact},
    )
    assert rejected.status_code == 400
    assert _order_status(db_connection, order_id) == "PENDING_PAYMENT"

    # The exact same bytes the signature was actually computed over must
    # still be accepted.
    accepted = client.post(
        "/webhooks/razorpay", content=compact_body,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": signature_for_compact},
    )
    assert accepted.status_code == 200
    assert _order_status(db_connection, order_id) == "PAID"


# --- idempotency over real HTTP delivery ----------------------------------

def test_duplicate_valid_webhook_delivery_over_http_decrements_stock_exactly_once(
    client, webhook_secret, auth_headers, nike_air_run_id, fake_razorpay, db_connection,
):
    order_id, razorpay_order_id, cart_id = _pending_order(client, auth_headers, nike_air_run_id, fake_razorpay)
    body = _captured_body(razorpay_order_id)
    signature = _sign(webhook_secret, body)
    headers = {"Content-Type": "application/json", "X-Razorpay-Signature": signature}

    first = client.post("/webhooks/razorpay", content=body, headers=headers)
    assert first.status_code == 200
    stock_after_first = _stock(db_connection, nike_air_run_id)

    second = client.post("/webhooks/razorpay", content=body, headers=headers)
    assert second.status_code == 200, "a duplicate delivery must still return success, not an error"
    assert _stock(db_connection, nike_air_run_id) == stock_after_first, (
        "duplicate webhook delivery must not decrement stock twice"
    )
    assert _order_status(db_connection, order_id) == "PAID"


# --- unknown local order: still 200, not a retry-inducing error ---------

def test_webhook_for_unknown_local_order_returns_200_not_error(client, webhook_secret):
    body = _captured_body("order_never_created_in_this_app")
    signature = _sign(webhook_secret, body)
    response = client.post(
        "/webhooks/razorpay", content=body,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": signature},
    )
    assert response.status_code == 200, (
        "an unrecognized order must not cause Razorpay to retry indefinitely via a non-200"
    )


# --- no secret/crypto detail ever leaks -----------------------------------

def test_signature_failure_response_leaks_no_secret_or_crypto_detail(client, webhook_secret):
    body = _captured_body("order_irrelevant")
    response = client.post(
        "/webhooks/razorpay", content=body,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": "not-a-real-signature"},
    )
    body_text = response.text.lower()
    assert TEST_WEBHOOK_SECRET.lower() not in body_text
    assert "hmac" not in body_text
    assert "secret" not in body_text
