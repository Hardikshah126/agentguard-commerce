"""Fixtures for the MCP adapter tests.

Every fixture here proves the MCP layer against the REAL FastAPI app --
via httpx.ASGITransport(app=app), the exact in-process mechanism
fastapi.testclient.TestClient itself is built on, not a mock of the app.
require_machine_client is overridden the same way every other /commerce/*
test suite overrides it (tests/api/test_commerce.py); its own dedicated
tests exercise the real dependency.

Async throughout, using anyio's pytest plugin (already installed
transitively via httpx/mcp -- no new test dependency): apps/mcp/client.py
is an async httpx client (httpx.ASGITransport only implements the async
transport interface), so every fixture/test that touches it must run in
an event loop. `anyio_backend` below pins that to asyncio, matching every
other async runtime in this project (FastAPI/uvicorn).
"""

import pytest
from psycopg.rows import dict_row

from apps.api.auth import require_machine_client
from apps.api.db import get_connection
from apps.api.main import app
from apps.api.routes import commerce as commerce_routes
from apps.mcp.client import CommerceClient


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def asgi_transport():
    import httpx

    return httpx.ASGITransport(app=app)


@pytest.fixture
def machine_gate_override():
    app.dependency_overrides[require_machine_client] = lambda: None
    try:
        yield
    finally:
        app.dependency_overrides.pop(require_machine_client, None)


@pytest.fixture
async def commerce_client(asgi_transport, machine_gate_override):
    client = CommerceClient(
        base_url="http://testserver", machine_token="irrelevant-because-overridden",
        transport=asgi_transport,
    )
    yield client
    await client.aclose()


class CountingFakeRazorpay:
    """id includes a uuid4, not just a per-instance counter: orders.
    razorpay_order_id is UNIQUE and rows created by these tests are never
    deleted (this project's db_connection fixture only rolls back
    uncommitted work -- see tests/conftest.py), so a purely sequential id
    starting from 1 in every fresh fixture instance collides with a row
    a previous test already committed."""

    def __init__(self):
        self.call_count = 0
        self.calls: list[dict] = []

    def create_order(self, *, amount_paise, currency, receipt):
        import uuid

        self.call_count += 1
        self.calls.append({"amount_paise": amount_paise, "currency": currency, "receipt": receipt})
        return {
            "id": f"order_mcp_fake_{uuid.uuid4().hex[:12]}", "amount": amount_paise,
            "currency": currency, "status": "created",
        }


@pytest.fixture
def fake_razorpay():
    fake = CountingFakeRazorpay()
    app.dependency_overrides[commerce_routes.get_create_order] = lambda: fake.create_order
    try:
        yield fake
    finally:
        app.dependency_overrides.pop(commerce_routes.get_create_order, None)


@pytest.fixture
def nike_air_run_id(db_connection) -> str:
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        return str(cur.fetchone()[0])


@pytest.fixture(autouse=True)
def _restore_nike_air_run_stock(db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE name = 'Nike Air Run'")
        (before,) = cur.fetchone()
    yield
    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = %s WHERE name = 'Nike Air Run'", (before,))
    db_connection.commit()


def order_count_for_cart(db_connection, cart_id: str) -> int:
    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE cart_id = %s", (cart_id,))
        return cur.fetchone()[0]


def guard_decision_for_cart(db_connection, cart_id: str) -> dict | None:
    with db_connection.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT decision, checks, requested_amount_paise, authoritative_amount_paise "
            "FROM guard_decisions WHERE cart_id = %s ORDER BY created_at DESC LIMIT 1",
            (cart_id,),
        )
        return cur.fetchone()
