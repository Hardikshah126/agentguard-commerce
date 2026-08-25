import pytest

from apps.api.db import get_connection


@pytest.fixture
def db_connection():
    """A live connection to the local dev Postgres. Any writes a test makes
    directly (not inside a `with conn.transaction():` sub-block) persist —
    tests that need to insert invalid rows to exercise a constraint should
    wrap that insert in its own `with conn.transaction():` block so the
    failure rolls back to a savepoint instead of leaving the seeded data
    modified or the connection's transaction poisoned for later assertions.
    """
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()
