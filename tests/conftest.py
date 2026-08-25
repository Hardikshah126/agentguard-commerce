import pytest

from apps.api.db import get_connection


@pytest.fixture
def db_connection():
    """A live connection to the local dev Postgres, shared across the whole
    test suite. Any writes a test makes directly (not inside a
    `with conn.transaction():` sub-block) persist -- tests that need to
    insert invalid/temporary rows should wrap that insert in its own
    `with conn.transaction():` block, or clean up explicitly, so failures
    roll back to a savepoint instead of leaving seeded data modified or the
    connection's transaction poisoned for later assertions.
    """
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()
