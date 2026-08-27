import pytest

from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.session.service import create_session


def _make_session_fixture(db_connection):
    """Same pattern as tests/checkout/conftest.py -- every service touched
    here commits internally, so anything built on this session is durably
    written and must be cleaned up explicitly, in FK-safe order (orders ->
    guard_decisions -> customer_confirmations -> cart_items -> carts ->
    sessions -> customers)."""
    _, context = create_session(db_connection)
    yield context.id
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
def confirmed_cart(db_connection, session_id, nike_air_run_id) -> dict:
    """A real, owned, non-empty, CONFIRMED cart -- the precondition every
    AgentGuard-happy-path test starts from. Returns the cart dict (not the
    confirmation); tests that need the confirmation call
    checkout_service.get_active_confirmation themselves."""
    cart = cart_service.create_cart(db_connection, session_id)
    cart = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=2,
    )
    checkout_service.create_confirmation(db_connection, cart_id=cart["id"], session_id=session_id)
    return cart
