"""services/payments/service.py's mark_order_paid / mark_order_failed --
real Postgres, no mocks, same convention as the rest of tests/payments/.

Every fixture here drives a real cart through the real ALLOW path (a
mocked Razorpay call, per testing discipline) to get a genuine
PENDING_PAYMENT order to transition -- not a hand-crafted orders row, so
these tests exercise the exact state create_payment() actually produces.
"""

import pytest

from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.payments import service as payments_service
from services.session.service import create_session


def _fake_create_order(order_id: str = "order_transitions_fake"):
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
    """A real PENDING_PAYMENT order, cart LOCKED, confirmation ACTIVE --
    produced by the real create_payment() ALLOW path (mocked Razorpay
    call only), not hand-inserted."""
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

    return {
        "order_id": result["order_id"],
        "cart_id": cart["id"],
        "confirmation_id": str(confirmation_id),
        "product_id": nike_air_run_id,
        "quantity": 2,
        "stock_before": stock_before,
    }


def _row_status(db_connection, table, id_col, id_val, status_col="status"):
    with db_connection.cursor() as cur:
        cur.execute(f"SELECT {status_col} FROM {table} WHERE id = %s", (id_val,))
        return cur.fetchone()[0]


def _stock(db_connection, product_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (product_id,))
        return cur.fetchone()[0]


# --- mark_order_paid: happy path ------------------------------------------

def test_mark_order_paid_decrements_stock_by_exactly_the_ordered_quantity(db_connection, pending_order):
    result = payments_service.mark_order_paid(db_connection, pending_order["order_id"])
    assert result == {"status": "PAID", "changed": True}

    stock_after = _stock(db_connection, pending_order["product_id"])
    assert stock_after == pending_order["stock_before"] - pending_order["quantity"]


def test_mark_order_paid_transitions_order_cart_and_confirmation_together(db_connection, pending_order):
    payments_service.mark_order_paid(db_connection, pending_order["order_id"])

    assert _row_status(db_connection, "orders", "id", pending_order["order_id"]) == "PAID"
    assert _row_status(db_connection, "carts", "id", pending_order["cart_id"]) == "CONVERTED"
    assert _row_status(
        db_connection, "customer_confirmations", "id", pending_order["confirmation_id"]
    ) == "CONSUMED"


# --- mark_order_paid: idempotency -----------------------------------------

def test_mark_order_paid_is_a_noop_when_already_paid(db_connection, pending_order):
    payments_service.mark_order_paid(db_connection, pending_order["order_id"])
    stock_after_first = _stock(db_connection, pending_order["product_id"])

    result = payments_service.mark_order_paid(db_connection, pending_order["order_id"])
    assert result == {"status": "PAID", "changed": False}

    stock_after_second = _stock(db_connection, pending_order["product_id"])
    assert stock_after_second == stock_after_first, "a repeat PAID call must never re-decrement stock"


def test_mark_order_paid_does_not_reverse_an_already_failed_order(db_connection, pending_order):
    payments_service.mark_order_failed(db_connection, pending_order["order_id"])
    result = payments_service.mark_order_paid(db_connection, pending_order["order_id"])
    assert result == {"status": "FAILED", "changed": False}
    assert _row_status(db_connection, "orders", "id", pending_order["order_id"]) == "FAILED"


def test_mark_order_paid_raises_for_a_nonexistent_order(db_connection):
    with pytest.raises(payments_service.OrderNotFoundError):
        payments_service.mark_order_paid(db_connection, "00000000-0000-0000-0000-000000000000")


# --- mark_order_paid: insufficient stock at pay-time -----------------------

def test_mark_order_paid_rolls_back_completely_on_insufficient_stock(db_connection, pending_order):
    """Simulates stock having dropped below what's needed between confirm
    time and pay time (AgentGuard's own inventory check at request_payment
    time already passed -- this is the payment-time re-check)."""
    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = 1 WHERE id = %s", (pending_order["product_id"],))
    db_connection.commit()

    with pytest.raises(payments_service.StockDecrementFailedError):
        payments_service.mark_order_paid(db_connection, pending_order["order_id"])

    assert _stock(db_connection, pending_order["product_id"]) == 1, "stock must be untouched on rollback"
    assert _row_status(db_connection, "orders", "id", pending_order["order_id"]) == "PENDING_PAYMENT"
    assert _row_status(db_connection, "carts", "id", pending_order["cart_id"]) == "LOCKED"
    assert _row_status(
        db_connection, "customer_confirmations", "id", pending_order["confirmation_id"]
    ) == "ACTIVE"

    with db_connection.cursor() as cur:
        cur.execute(
            "UPDATE products SET stock = %s WHERE id = %s",
            (pending_order["stock_before"], pending_order["product_id"]),
        )
    db_connection.commit()


def test_mark_order_paid_never_partially_decrements_multiple_lines(db_connection, session_id, nike_air_run_id):
    """A cart with two DIFFERENT products, one of which is short on stock
    at pay-time -- the line that COULD have decremented successfully must
    not be left decremented when a later line fails."""
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, stock FROM products WHERE name = 'Performance Socks'")
        socks_id, socks_stock_before = cur.fetchone()
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        (shoes_stock_before,) = cur.fetchone()

    cart = cart_service.create_cart(db_connection, session_id)
    cart = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=1,
    )
    cart = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=str(socks_id), quantity=1,
    )
    checkout_service.create_confirmation(db_connection, cart_id=cart["id"], session_id=session_id)
    result = payments_service.create_payment(
        db_connection, session_id=session_id, requested_amount_paise=cart["total_paise"],
        create_order=_fake_create_order("order_multi_line_fake"),
    )
    assert result["decision"] == "ALLOW"

    # Starve the SECOND line's product to force a mid-loop failure. Shoes
    # (the first line added) still has stock -- it must NOT end up
    # decremented once the transaction rolls back.
    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = 0 WHERE id = %s", (socks_id,))
    db_connection.commit()

    with pytest.raises(payments_service.StockDecrementFailedError):
        payments_service.mark_order_paid(db_connection, result["order_id"])

    assert _stock(db_connection, nike_air_run_id) == shoes_stock_before, (
        "the shoes line must not have been decremented -- the whole transaction rolled back"
    )
    assert _stock(db_connection, str(socks_id)) == 0

    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = %s WHERE id = %s", (socks_stock_before, socks_id))
    db_connection.commit()


# --- mark_order_failed -----------------------------------------------------

def test_mark_order_failed_releases_cart_and_leaves_everything_else_intact(db_connection, pending_order):
    result = payments_service.mark_order_failed(db_connection, pending_order["order_id"])
    assert result == {"status": "FAILED", "changed": True}

    assert _row_status(db_connection, "orders", "id", pending_order["order_id"]) == "FAILED"
    assert _row_status(db_connection, "carts", "id", pending_order["cart_id"]) == "ACTIVE"
    assert _row_status(
        db_connection, "customer_confirmations", "id", pending_order["confirmation_id"]
    ) == "ACTIVE", "confirmation must NOT be consumed on a failed payment"
    assert _stock(db_connection, pending_order["product_id"]) == pending_order["stock_before"], (
        "stock must never be decremented for a failed payment"
    )

    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM cart_items WHERE cart_id = %s", (pending_order["cart_id"],))
        assert cur.fetchone()[0] == 1, "cart contents must remain intact"


def test_mark_order_failed_is_a_noop_when_already_failed(db_connection, pending_order):
    payments_service.mark_order_failed(db_connection, pending_order["order_id"])
    result = payments_service.mark_order_failed(db_connection, pending_order["order_id"])
    assert result == {"status": "FAILED", "changed": False}


def test_mark_order_failed_does_not_reverse_an_already_paid_order(db_connection, pending_order):
    payments_service.mark_order_paid(db_connection, pending_order["order_id"])
    stock_after_paid = _stock(db_connection, pending_order["product_id"])

    result = payments_service.mark_order_failed(db_connection, pending_order["order_id"])
    assert result == {"status": "PAID", "changed": False}
    assert _row_status(db_connection, "orders", "id", pending_order["order_id"]) == "PAID"
    assert _row_status(db_connection, "carts", "id", pending_order["cart_id"]) == "CONVERTED"
    assert _stock(db_connection, pending_order["product_id"]) == stock_after_paid, (
        "stock must not change when mark_order_failed is called on an already-PAID order"
    )


def test_mark_order_failed_raises_for_a_nonexistent_order(db_connection):
    with pytest.raises(payments_service.OrderNotFoundError):
        payments_service.mark_order_failed(db_connection, "00000000-0000-0000-0000-000000000000")


# --- security/architecture invariants --------------------------------------

def test_only_mark_order_paid_writes_products_stock_anywhere_in_the_codebase():
    import pathlib
    import re

    repo_root = pathlib.Path(__file__).resolve().parents[2]
    stock_write_pattern = re.compile(r"UPDATE\s+products\s+SET\s+stock", re.IGNORECASE)
    # services/payments/service.py: the REAL atomic conditional decrement
    # (AD-10), `stock = stock - %s WHERE stock >= %s`, tied to an actual
    # PAID transition -- the property this test exists to protect.
    #
    # services/security_lab/service.py: a DIFFERENT kind of write --
    # run_inventory_failure() temporarily sets one product's stock to 0
    # (a plain overwrite, not the conditional decrement pattern above),
    # inside a try/finally that restores the original value before the
    # function returns, to simulate "this item sold out between
    # confirmation and payment" for the Security Lab's Inventory Failure
    # scenario (upgrade task section 1) -- not tied to any real PAID
    # transition. services/cart/service.py's add_item() itself enforces
    # available stock at add-time, so there is no way to build an
    # already-oversold cart; the only way to reach a genuine inventory
    # FAIL is for stock to actually change between confirm-time and
    # payment-time. tests/security_lab/test_service.py's own
    # test_inventory_failure_is_rejected_before_agentguard_and_restores_stock
    # proves the restoration; this allowlist entry is the one place that
    # invariant is spent.
    allowed_files = {
        repo_root / "services" / "payments" / "service.py",
        repo_root / "services" / "security_lab" / "service.py",
    }

    for base in (repo_root / "apps", repo_root / "services"):
        for path in base.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            content = path.read_text(encoding="utf-8")
            if stock_write_pattern.search(content):
                assert path in allowed_files, (
                    f"{path} writes products.stock -- only services/payments/service.py "
                    "(inside mark_order_paid) and services/security_lab/service.py "
                    "(a restored, demo-only override -- see the comment above) may do this"
                )
