"""Fixtures for the adversarial suite -- same pattern as
tests/agentguard/conftest.py (this project's established convention is a
small local conftest per test directory, not one shared global file)."""

import pytest

from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.session.service import create_session


def _make_session_fixture(db_connection):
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
    yield from _make_session_fixture(db_connection)


@pytest.fixture
def other_session_id(db_connection):
    yield from _make_session_fixture(db_connection)


@pytest.fixture
def nike_air_run_id(db_connection) -> str:
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        return str(cur.fetchone()[0])


@pytest.fixture(autouse=True)
def _restore_nike_air_run_stock(db_connection, nike_air_run_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        before = cur.fetchone()[0]
    yield
    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = %s WHERE id = %s", (before, nike_air_run_id))
    db_connection.commit()


@pytest.fixture
def confirmed_cart(db_connection, session_id, nike_air_run_id) -> dict:
    """A real, owned, non-empty, CONFIRMED cart for one Nike Air Run."""
    cart = cart_service.create_cart(db_connection, session_id)
    cart = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=1,
    )
    checkout_service.create_confirmation(db_connection, cart_id=cart["id"], session_id=session_id)
    return cart


class CountingFakeRazorpay:
    """Same shape as tests/api/test_payments.py's FakeRazorpay, but the
    thing every adversarial test actually cares about proving is the
    CALL COUNT -- exactly 0 for every BLOCK scenario, exactly 1 (never 2)
    for every legitimate-then-duplicated ALLOW scenario. A plain int
    attribute, incremented under a lock so concurrent tests (11-13) count
    correctly too."""

    def __init__(self, prefix: str = "order_adversarial"):
        self.call_count = 0
        self._prefix = prefix
        import threading
        self._lock = threading.Lock()

    def create_order(self, *, amount_paise, currency, receipt):
        with self._lock:
            self.call_count += 1
            n = self.call_count
        return {
            "id": f"{self._prefix}_{n}", "amount": amount_paise,
            "currency": currency, "status": "created",
        }
