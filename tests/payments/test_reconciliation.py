"""services/payments/service.py's reconcile_order() -- UNKNOWN-state
reconciliation (payment-flow.md section 5). Real Postgres, no mocked DB;
Razorpay itself is mocked via monkeypatching
razorpay_client.fetch_order_payments (same "do not burn Razorpay quota on
routine tests" discipline as the rest of tests/payments/).
"""

import pytest

from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.payments import razorpay_client
from services.payments import service as payments_service
from services.session.service import create_session


def _fake_create_order(order_id: str = "order_reconcile_fake"):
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
    result = payments_service.create_payment(
        db_connection, session_id=session_id, requested_amount_paise=cart["total_paise"],
        create_order=_fake_create_order(),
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
    }
    yield order

    # Restored unconditionally so repeated suite runs don't cumulatively
    # deplete shared seed stock across tests/payments/*.py -- see the
    # identical teardown in tests/payments/test_webhooks.py.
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


def _last_audit_row(db_connection, order_id):
    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT actor, action, decision, reason FROM audit_logs "
            "WHERE input->>'order_id' = %s ORDER BY timestamp DESC LIMIT 1",
            (str(order_id),),
        )
        return cur.fetchone()


# --- definitive outcomes -----------------------------------------------

def test_reconcile_order_marks_paid_when_razorpay_reports_captured(db_connection, pending_order, monkeypatch):
    monkeypatch.setattr(
        razorpay_client, "fetch_order_payments",
        lambda razorpay_order_id: [{"id": "pay_fake_captured", "status": "captured"}],
    )
    result = payments_service.reconcile_order(db_connection, pending_order["order_id"])

    assert result["status"] == "PAID"
    assert result["changed"] is True
    assert result["reconciliation"] == "razorpay_confirmed_paid"
    assert _row_status(db_connection, "orders", "id", pending_order["order_id"]) == "PAID"
    assert _stock(db_connection, pending_order["product_id"]) == (
        pending_order["stock_before"] - pending_order["quantity"]
    ), "a definitive reconciliation outcome must go through mark_order_paid's real stock decrement"

    actor, action, decision, reason = _last_audit_row(db_connection, pending_order["order_id"])
    assert (actor, action, decision) == ("SYSTEM", "PAYMENT_RECONCILIATION", "PAID")


def test_reconcile_order_marks_failed_when_razorpay_reports_failed(db_connection, pending_order, monkeypatch):
    monkeypatch.setattr(
        razorpay_client, "fetch_order_payments",
        lambda razorpay_order_id: [{"id": "pay_fake_failed", "status": "failed"}],
    )
    result = payments_service.reconcile_order(db_connection, pending_order["order_id"])

    assert result["status"] == "FAILED"
    assert result["changed"] is True
    assert result["reconciliation"] == "razorpay_confirmed_failed"
    assert _row_status(db_connection, "orders", "id", pending_order["order_id"]) == "FAILED"
    assert _row_status(db_connection, "carts", "id", pending_order["cart_id"]) == "ACTIVE"
    assert _stock(db_connection, pending_order["product_id"]) == pending_order["stock_before"]


# --- ambiguous / not-yet-determinable ------------------------------------

def test_reconcile_order_stays_unknown_when_no_payments_recorded_yet(db_connection, pending_order, monkeypatch):
    monkeypatch.setattr(razorpay_client, "fetch_order_payments", lambda razorpay_order_id: [])
    result = payments_service.reconcile_order(db_connection, pending_order["order_id"])

    assert result["status"] == "UNKNOWN"
    assert result["reconciliation"] == "no_definitive_payment_yet"
    assert _row_status(db_connection, "orders", "id", pending_order["order_id"]) == "UNKNOWN"
    assert _row_status(db_connection, "carts", "id", pending_order["cart_id"]) == "LOCKED", (
        "an UNKNOWN outcome must not release the cart -- it is still reconcilable, not terminal"
    )
    assert _stock(db_connection, pending_order["product_id"]) == pending_order["stock_before"]


def test_reconcile_order_treats_authorized_but_not_captured_as_still_ambiguous(
    db_connection, pending_order, monkeypatch,
):
    """Only `captured` counts as definitively PAID -- matching the one
    webhook event payment-flow.md actually names (payment.captured); an
    authorized-but-not-yet-captured payment must not be treated as a
    success."""
    monkeypatch.setattr(
        razorpay_client, "fetch_order_payments",
        lambda razorpay_order_id: [{"id": "pay_fake_authorized", "status": "authorized"}],
    )
    result = payments_service.reconcile_order(db_connection, pending_order["order_id"])

    assert result["status"] == "UNKNOWN"
    assert _stock(db_connection, pending_order["product_id"]) == pending_order["stock_before"]


def test_reconcile_order_marks_unknown_on_razorpay_connection_error(db_connection, pending_order, monkeypatch):
    def _raise(razorpay_order_id):
        raise ConnectionError("simulated Razorpay outage")

    monkeypatch.setattr(razorpay_client, "fetch_order_payments", _raise)
    result = payments_service.reconcile_order(db_connection, pending_order["order_id"])

    assert result["status"] == "UNKNOWN"
    assert result["reconciliation"] == "razorpay_unreachable"
    assert _row_status(db_connection, "orders", "id", pending_order["order_id"]) == "UNKNOWN"

    actor, action, decision, reason = _last_audit_row(db_connection, pending_order["order_id"])
    assert (actor, action, decision) == ("SYSTEM", "PAYMENT_RECONCILIATION", "UNKNOWN")
    assert "connectionerror" in reason.lower()
    assert "simulated razorpay outage" not in reason.lower(), (
        "the raw exception message must not be persisted verbatim -- only the exception type"
    )


# --- idempotency / already-terminal short-circuit -------------------------

def test_reconcile_order_is_a_noop_when_already_paid_and_never_calls_razorpay(
    db_connection, pending_order, monkeypatch,
):
    payments_service.mark_order_paid(db_connection, pending_order["order_id"])
    stock_after_paid = _stock(db_connection, pending_order["product_id"])

    def _fail_if_called(razorpay_order_id):
        raise AssertionError("reconcile_order must not call Razorpay for an already-terminal order")

    monkeypatch.setattr(razorpay_client, "fetch_order_payments", _fail_if_called)

    result = payments_service.reconcile_order(db_connection, pending_order["order_id"])
    assert result == {"status": "PAID", "changed": False, "reconciliation": "already_terminal"}
    assert _stock(db_connection, pending_order["product_id"]) == stock_after_paid


def test_reconcile_order_is_a_noop_when_already_failed_and_never_calls_razorpay(
    db_connection, pending_order, monkeypatch,
):
    payments_service.mark_order_failed(db_connection, pending_order["order_id"])

    def _fail_if_called(razorpay_order_id):
        raise AssertionError("reconcile_order must not call Razorpay for an already-terminal order")

    monkeypatch.setattr(razorpay_client, "fetch_order_payments", _fail_if_called)

    result = payments_service.reconcile_order(db_connection, pending_order["order_id"])
    assert result == {"status": "FAILED", "changed": False, "reconciliation": "already_terminal"}


def test_reconcile_order_is_safe_to_call_repeatedly_once_captured(db_connection, pending_order, monkeypatch):
    """A second reconciliation attempt after the first already resolved
    the order to PAID must not re-decrement stock -- reconcile_order's
    idempotency comes entirely from mark_order_paid's own idempotency,
    not a separate mechanism."""
    monkeypatch.setattr(
        razorpay_client, "fetch_order_payments",
        lambda razorpay_order_id: [{"id": "pay_fake_captured", "status": "captured"}],
    )
    first = payments_service.reconcile_order(db_connection, pending_order["order_id"])
    stock_after_first = _stock(db_connection, pending_order["product_id"])

    second = payments_service.reconcile_order(db_connection, pending_order["order_id"])
    assert second == {"status": "PAID", "changed": False, "reconciliation": "already_terminal"}
    assert _stock(db_connection, pending_order["product_id"]) == stock_after_first


# --- missing razorpay_order_id (defensive, should not normally happen) ----

def test_reconcile_order_raises_if_order_has_no_razorpay_order_id(db_connection, pending_order):
    with db_connection.cursor() as cur:
        cur.execute(
            "UPDATE orders SET razorpay_order_id = NULL WHERE id = %s", (pending_order["order_id"],)
        )
    db_connection.commit()

    with pytest.raises(payments_service.PaymentVerificationError):
        payments_service.reconcile_order(db_connection, pending_order["order_id"])


def test_reconcile_order_raises_for_a_nonexistent_order(db_connection):
    with pytest.raises(payments_service.OrderNotFoundError):
        payments_service.reconcile_order(db_connection, "00000000-0000-0000-0000-000000000000")
