import pytest

from services.cart import service as cart_service
from services.session.service import create_session


def _make_session_fixture(db_connection):
    """Same pattern as tests/cart/conftest.py -- services/cart/service.py
    and services/checkout/service.py both commit internally, so anything
    built on this session is durably written and must be cleaned up
    explicitly. customer_confirmations is deleted BEFORE carts here (it
    has a hard FK to carts.id) -- tests/cart/conftest.py's cleanup doesn't
    need this step since Day 4 predates this table."""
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


@pytest.fixture
def cart_with_item(db_connection, session_id, nike_air_run_id) -> dict:
    """A real, owned, non-empty cart -- the precondition every
    confirmation/checkout-initiation test starts from. Cleanup is handled
    by the session_id fixture's teardown (cart_id is derived from it)."""
    cart = cart_service.create_cart(db_connection, session_id)
    return cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=2,
    )
