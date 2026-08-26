import pytest

from services.session.service import create_session


def _make_session_fixture(db_connection):
    """services/cart/service.py commits internally (real transactions, not
    just the test's own uncommitted work) -- unlike the rest of this
    project's read-only or rollback-safe tests, a session created here and
    any cart built on it are durably written and must be cleaned up
    explicitly, not left for the shared db_connection fixture's rollback
    to undo (rollback can't undo an already-committed transaction)."""
    _, context = create_session(db_connection)
    yield context.id
    with db_connection.cursor() as cur:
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
    """A real session row -- carts.session_id is a hard FK to sessions(id),
    so cart tests need a genuine session, not an arbitrary string."""
    yield from _make_session_fixture(db_connection)


@pytest.fixture
def other_session_id(db_connection):
    """A second, distinct real session -- for ownership-boundary tests."""
    yield from _make_session_fixture(db_connection)


@pytest.fixture
def nike_air_run_id(db_connection) -> str:
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        return str(cur.fetchone()[0])


@pytest.fixture
def performance_socks_id(db_connection) -> str:
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Performance Socks'")
        return str(cur.fetchone()[0])
