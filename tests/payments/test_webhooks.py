"""services/payments/service.py's process_webhook_event() -- the verified-
webhook business logic (payment-flow.md section 6). Real Postgres, no
mocks. Signature verification itself (the HTTP-layer concern: raw body,
X-Razorpay-Signature header, HMAC comparison) is exercised end-to-end in
tests/api/test_webhooks.py -- this file assumes a signature has ALREADY
been verified (as apps/api/routes/webhooks.py guarantees before ever
calling this function) and tests only the business logic that runs after
that point: idempotent duplicate delivery, unknown-order handling,
malformed/unrecognized events, and reuse of Day 7's mark_order_paid/
mark_order_failed.
"""

import pytest

from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.payments import service as payments_service
from services.session.service import create_session


def _fake_create_order(order_id: str = "order_webhook_fake"):
    def _create(*, amount_paise, currency, receipt):
        return {"id": order_id, "amount": amount_paise, "currency": currency, "status": "created"}
    return _create


def _make_session(db_connection):
    _, context = create_session(db_connection)
    yield context.id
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
def session_id(db_connection):
    yield from _make_session(db_connection)


@pytest.fixture
def nike_air_run_id(db_connection) -> str:
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        return str(cur.fetchone()[0])


@pytest.fixture
def pending_order(db_connection, session_id, nike_air_run_id) -> dict:
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        stock_before = cur.fetchone()[0]

    cart = cart_service.create_cart(db_connection, session_id)
    cart = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=2,
    )
    checkout_service.create_confirmation(db_connection, cart_id=cart["id"], session_id=session_id)
    razorpay_order_id = f"order_webhook_fake_{cart['id']}"
    result = payments_service.create_payment(
        db_connection, session_id=session_id, requested_amount_paise=cart["total_paise"],
        create_order=_fake_create_order(razorpay_order_id),
    )
    assert result["decision"] == "ALLOW"

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT confirmation_id FROM orders WHERE id = %s", (result["order_id"],)
        )
        (confirmation_id,) = cur.fetchone()

    order = {
        "order_id": result["order_id"],
        "cart_id": cart["id"],
        "confirmation_id": str(confirmation_id),
        "product_id": nike_air_run_id,
        "quantity": 2,
        "stock_before": stock_before,
        "razorpay_order_id": razorpay_order_id,
    }
    yield order

    # Restored unconditionally (regardless of whether this test paid,
    # failed, or left the order UNKNOWN) so repeated suite runs don't
    # cumulatively deplete shared seed stock across tests/payments/*.py --
    # every test here computes its own expected delta from stock_before,
    # never a hardcoded absolute, so this has no effect on what each test
    # actually verifies.
    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = %s WHERE id = %s", (stock_before, nike_air_run_id))
    db_connection.commit()


def _row_status(db_connection, table, id_col, id_val, status_col="status"):
    with db_connection.cursor() as cur:
        cur.execute(f"SELECT {status_col} FROM {table} WHERE id = %s", (id_val,))
        return cur.fetchone()[0]


def _stock(db_connection, product_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (product_id,))
        return cur.fetchone()[0]


def _captured_event(razorpay_order_id: str, razorpay_payment_id: str = "pay_fake_captured") -> dict:
    return {
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {"id": razorpay_payment_id, "order_id": razorpay_order_id, "status": "captured"}
            }
        },
    }


def _failed_event(razorpay_order_id: str, razorpay_payment_id: str = "pay_fake_failed") -> dict:
    return {
        "event": "payment.failed",
        "payload": {
            "payment": {
                "entity": {"id": razorpay_payment_id, "order_id": razorpay_order_id, "status": "failed"}
            }
        },
    }


# --- happy path: single successful event ------------------------------

def test_captured_event_marks_order_paid_and_decrements_stock(db_connection, pending_order):
    event = _captured_event(pending_order["razorpay_order_id"])
    result = payments_service.process_webhook_event(db_connection, event)

    assert result["handled"] is True
    assert result["status"] == "PAID"
    assert result["changed"] is True
    assert _row_status(db_connection, "orders", "id", pending_order["order_id"]) == "PAID"
    assert _stock(db_connection, pending_order["product_id"]) == (
        pending_order["stock_before"] - pending_order["quantity"]
    )


def test_captured_event_populates_razorpay_payment_id_on_order(db_connection, pending_order):
    payments_service.process_webhook_event(
        db_connection, _captured_event(pending_order["razorpay_order_id"], "pay_specific_id"),
    )
    with db_connection.cursor() as cur:
        cur.execute("SELECT razorpay_payment_id FROM orders WHERE id = %s", (pending_order["order_id"],))
        assert cur.fetchone()[0] == "pay_specific_id"


def test_captured_event_writes_audit_log_with_actor_razorpay_webhook(db_connection, pending_order):
    payments_service.process_webhook_event(db_connection, _captured_event(pending_order["razorpay_order_id"]))
    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT actor, action, decision FROM audit_logs "
            "WHERE input->>'order_id' = %s ORDER BY timestamp DESC LIMIT 1",
            (pending_order["order_id"],),
        )
        actor, action, decision = cur.fetchone()
    assert (actor, action, decision) == ("RAZORPAY_WEBHOOK", "PAYMENT_SUCCESS", "PAID")


def test_failed_event_marks_order_failed_and_releases_cart(db_connection, pending_order):
    event = _failed_event(pending_order["razorpay_order_id"])
    result = payments_service.process_webhook_event(db_connection, event)

    assert result["handled"] is True
    assert result["status"] == "FAILED"
    assert _row_status(db_connection, "orders", "id", pending_order["order_id"]) == "FAILED"
    assert _row_status(db_connection, "carts", "id", pending_order["cart_id"]) == "ACTIVE"
    assert _stock(db_connection, pending_order["product_id"]) == pending_order["stock_before"], (
        "a failed payment must never decrement stock"
    )
    assert _row_status(
        db_connection, "customer_confirmations", "id", pending_order["confirmation_id"]
    ) == "ACTIVE", "confirmation must not be consumed on a failed payment"


# --- idempotency: at-least-once delivery (A, B) -----------------------

def test_duplicate_captured_event_is_a_noop_second_time(db_connection, pending_order):
    """Scenario A: same valid webhook delivered twice. First processes,
    stock decrements exactly once; second is a safe no-op -- no second
    decrement, no second order, no additional confirmation consumption.
    This idempotency comes entirely from mark_order_paid's own no-op-on-
    terminal-order behavior (Day 7); process_webhook_event adds nothing
    of its own here."""
    event = _captured_event(pending_order["razorpay_order_id"])

    first = payments_service.process_webhook_event(db_connection, event)
    stock_after_first = _stock(db_connection, pending_order["product_id"])
    assert first["changed"] is True

    second = payments_service.process_webhook_event(db_connection, event)
    assert second["handled"] is True
    assert second["status"] == "PAID"
    assert second["changed"] is False, "duplicate delivery must be a no-op"

    assert _stock(db_connection, pending_order["product_id"]) == stock_after_first, (
        "stock must not be decremented twice for a duplicate webhook"
    )
    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE cart_id = %s", (pending_order["cart_id"],))
        assert cur.fetchone()[0] == 1, "duplicate delivery must not create another order"


def test_duplicate_failed_event_is_a_noop_second_time(db_connection, pending_order):
    """Scenario B: same failure event delivered twice -- FAILED/ACTIVE
    cart/unchanged stock/confirmation-not-consumed, and the second
    delivery causes zero additional side effects."""
    event = _failed_event(pending_order["razorpay_order_id"])

    first = payments_service.process_webhook_event(db_connection, event)
    assert first["changed"] is True

    second = payments_service.process_webhook_event(db_connection, event)
    assert second["status"] == "FAILED"
    assert second["changed"] is False

    assert _row_status(db_connection, "orders", "id", pending_order["order_id"]) == "FAILED"
    assert _row_status(db_connection, "carts", "id", pending_order["cart_id"]) == "ACTIVE"
    assert _stock(db_connection, pending_order["product_id"]) == pending_order["stock_before"]
    assert _row_status(
        db_connection, "customer_confirmations", "id", pending_order["confirmation_id"]
    ) == "ACTIVE"


def test_failed_event_after_captured_does_not_reverse_paid_order(db_connection, pending_order):
    """A synchronous verify and a webhook racing for the same order --
    once PAID, a later payment.failed for the same order must not
    reverse it (mark_order_failed's own already-terminal guard, Day 7)."""
    payments_service.process_webhook_event(db_connection, _captured_event(pending_order["razorpay_order_id"]))
    stock_after_paid = _stock(db_connection, pending_order["product_id"])

    result = payments_service.process_webhook_event(db_connection, _failed_event(pending_order["razorpay_order_id"]))
    assert result["status"] == "PAID"
    assert result["changed"] is False
    assert _row_status(db_connection, "orders", "id", pending_order["order_id"]) == "PAID"
    assert _stock(db_connection, pending_order["product_id"]) == stock_after_paid


# --- unknown local order (payment-flow.md step 4) -----------------------

def test_event_for_unknown_razorpay_order_id_is_ignored_without_mutation(db_connection):
    event = _captured_event("order_this_id_was_never_created_locally")
    result = payments_service.process_webhook_event(db_connection, event)

    assert result == {"handled": False, "reason": "order_not_found"}


def test_event_for_unknown_order_creates_no_order_row(db_connection, session_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders")
        before = cur.fetchone()[0]

    payments_service.process_webhook_event(db_connection, _captured_event("order_totally_unknown"))

    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders")
        after = cur.fetchone()[0]
    assert after == before, "a webhook for an unrecognized order must never create a local order"


# --- malformed / unrecognized events -------------------------------------

def test_malformed_payload_missing_payment_entity_is_handled_without_raising(db_connection):
    result = payments_service.process_webhook_event(db_connection, {"event": "payment.captured", "payload": {}})
    assert result == {"handled": False, "reason": "malformed_payload"}


def test_completely_empty_event_is_handled_without_raising(db_connection):
    result = payments_service.process_webhook_event(db_connection, {})
    assert result == {"handled": False, "reason": "malformed_payload"}


def test_unrecognized_event_type_is_a_noop(db_connection, pending_order):
    event = {
        "event": "order.paid",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_fake", "order_id": pending_order["razorpay_order_id"], "status": "captured",
                }
            }
        },
    }
    result = payments_service.process_webhook_event(db_connection, event)
    assert result == {"handled": False, "reason": "unhandled_event_type", "event_type": "order.paid"}
    assert _row_status(db_connection, "orders", "id", pending_order["order_id"]) == "PENDING_PAYMENT"
