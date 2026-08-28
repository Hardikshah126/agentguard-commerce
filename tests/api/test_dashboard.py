"""GET /dashboard/* -- Day 11 merchant dashboard API tests.

Real HTTP through the real FastAPI app, real database, same convention as
tests/api/test_payments.py. apps.api.auth.require_merchant is exercised
directly (its own dedicated tests below) and overridden via
app.dependency_overrides for every other test (same pattern as
apps/api/routes/payments.py's get_create_order override) -- these routes
are read-only, so there is nothing to fake except the auth gate itself.
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from apps.api.auth import require_merchant
from apps.api.main import app
from apps.api.routes import payments as payments_routes
from apps.api.config import Settings
import apps.api.auth as auth_module
from services.session.service import create_session


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def merchant_headers():
    app.dependency_overrides[require_merchant] = lambda: None
    try:
        yield {"Authorization": "Bearer irrelevant-because-overridden"}
    finally:
        app.dependency_overrides.pop(require_merchant, None)


class FakeRazorpay:
    def __init__(self):
        self.calls: list[dict] = []

    def create_order(self, *, amount_paise, currency, receipt):
        self.calls.append({"amount_paise": amount_paise})
        return {"id": f"order_FAKE_{uuid.uuid4().hex[:12]}", "amount": amount_paise,
                "currency": currency, "status": "created"}


@pytest.fixture
def fake_razorpay():
    fake = FakeRazorpay()
    app.dependency_overrides[payments_routes.get_create_order] = lambda: fake.create_order
    try:
        yield fake
    finally:
        app.dependency_overrides.pop(payments_routes.get_create_order, None)


@pytest.fixture
def customer_headers(db_connection):
    raw_token, context = create_session(db_connection)
    yield {"Authorization": f"Bearer {raw_token}"}
    with db_connection.cursor() as cur:
        cur.execute("DELETE FROM sessions WHERE id = %s", (context.id,))
        cur.execute("DELETE FROM customers WHERE id = %s", (context.customer_id,))
    db_connection.commit()


DASHBOARD_ENDPOINTS = [
    "/dashboard/summary",
    "/dashboard/revenue",
    "/dashboard/agentguard",
    "/dashboard/decisions",
    "/dashboard/inventory",
    "/dashboard/agents",
    "/dashboard/audit-events",
]


# --- auth gate --------------------------------------------------------------

@pytest.mark.parametrize("path", DASHBOARD_ENDPOINTS)
def test_dashboard_rejects_missing_token(client, path):
    assert client.get(path).status_code == 401


@pytest.mark.parametrize("path", DASHBOARD_ENDPOINTS)
def test_dashboard_rejects_garbage_token(client, path):
    response = client.get(path, headers={"Authorization": "Bearer not-the-real-token"})
    assert response.status_code == 401


@pytest.mark.parametrize("path", DASHBOARD_ENDPOINTS)
def test_dashboard_rejects_a_valid_customer_session_token(client, path, customer_headers):
    """The dashboard's whole reason for existing as a separate auth gate:
    a customer session token authenticates one customer against their own
    resources, not the merchant against everyone's. See
    apps/api/auth.py's require_merchant docstring."""
    response = client.get(path, headers=customer_headers)
    assert response.status_code == 401


def test_require_merchant_accepts_the_real_configured_token(client, monkeypatch):
    """Exercises the real dependency (not overridden) against a real
    configured Settings.dashboard_token -- proves the happy path actually
    works, not just that wrong tokens are rejected."""
    monkeypatch.setattr(
        auth_module, "get_settings", lambda: Settings(_env_file=None, dashboard_token="test-secret-token"),
    )
    response = client.get(
        "/dashboard/summary", headers={"Authorization": "Bearer test-secret-token"},
    )
    assert response.status_code == 200


def test_require_merchant_rejects_when_no_token_is_configured_server_side(client, monkeypatch):
    """Even a caller who somehow guesses an empty/None-shaped credential
    must not get in when DASHBOARD_TOKEN was never set -- 'no token
    configured' and 'wrong token' return the identical 401 (see
    require_merchant's docstring: reject, don't explain)."""
    monkeypatch.setattr(
        auth_module, "get_settings", lambda: Settings(_env_file=None, dashboard_token=None),
    )
    response = client.get(
        "/dashboard/summary", headers={"Authorization": "Bearer anything-at-all"},
    )
    assert response.status_code == 401


# --- response shape / correctness -------------------------------------------

def test_summary_endpoint_returns_the_documented_fields(client, merchant_headers):
    response = client.get("/dashboard/summary", headers=merchant_headers)
    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == {
        "total_orders", "paid_orders", "failed_orders", "blocked_transactions",
        "total_revenue_paise", "average_order_value_paise", "inventory_items",
        "low_stock_items", "active_carts", "converted_carts",
    }
    assert all(isinstance(v, int) for v in body.values())


def test_revenue_endpoint_accepts_all_three_group_by_values(client, merchant_headers):
    for group_by in ("day", "week", "month"):
        response = client.get(f"/dashboard/revenue?group_by={group_by}", headers=merchant_headers)
        assert response.status_code == 200
        assert isinstance(response.json(), list)


def test_revenue_endpoint_rejects_an_invalid_group_by(client, merchant_headers):
    response = client.get("/dashboard/revenue?group_by=fortnight", headers=merchant_headers)
    assert response.status_code == 422


def test_agentguard_endpoint_returns_the_documented_fields(client, merchant_headers):
    response = client.get("/dashboard/agentguard", headers=merchant_headers)
    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == {
        "total_evaluations", "allow_count", "block_count", "top_block_reasons",
        "average_evaluation_latency_ms", "transaction_limit_violations",
        "cart_integrity_mismatches", "inventory_failures", "consent_failures",
        "agent_permission_failures", "idempotency_failures",
    }
    assert body["average_evaluation_latency_ms"] is None


def test_decisions_endpoint_returns_paginated_shape(client, merchant_headers):
    response = client.get("/dashboard/decisions?limit=2&offset=0", headers=merchant_headers)
    assert response.status_code == 200
    body = response.json()
    assert "decisions" in body and "total_count" in body
    assert len(body["decisions"]) <= 2
    if body["decisions"]:
        decision = body["decisions"][0]
        assert set(decision.keys()) == {
            "id", "created_at", "customer_id", "customer_label", "decision",
            "authoritative_amount_paise", "requested_amount_paise", "difference_paise",
            "cart_id", "cart_version", "idempotency_key", "checks", "reasons", "order_id",
        }
        assert set(decision["checks"].keys()) == {
            "agent_permission", "customer_consent", "cart_integrity",
            "inventory", "transaction_limit", "idempotency",
        }


def test_decisions_endpoint_rejects_limit_above_the_documented_cap(client, merchant_headers):
    response = client.get("/dashboard/decisions?limit=1000", headers=merchant_headers)
    assert response.status_code == 422


def test_inventory_endpoint_returns_the_documented_shape(client, merchant_headers):
    response = client.get("/dashboard/inventory", headers=merchant_headers)
    assert response.status_code == 200
    body = response.json()
    assert "items" in body and "low_stock_threshold" in body
    assert len(body["items"]) >= 1
    item = body["items"][0]
    assert set(item.keys()) == {"product_id", "name", "stock", "low_stock"}


def test_agents_endpoint_returns_the_documented_shape(client, merchant_headers):
    response = client.get("/dashboard/agents", headers=merchant_headers)
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert len(body) >= 1
    agent = body[0]
    assert set(agent.keys()) == {
        "agent_id", "role", "status", "created_at", "max_autonomous_amount_paise",
    }
    assert agent["status"] in ("active", "disabled")


def test_audit_events_endpoint_returns_paginated_shape_with_source_field(client, merchant_headers):
    response = client.get("/dashboard/audit-events?limit=5&offset=0", headers=merchant_headers)
    assert response.status_code == 200
    body = response.json()
    assert "events" in body and "total_count" in body
    assert len(body["events"]) <= 5
    if body["events"]:
        event = body["events"][0]
        assert set(event.keys()) == {
            "id", "timestamp", "source", "event_type", "decision", "reason",
            "session_id", "customer_id", "customer_label",
        }
        assert event["source"] in ("AGENTGUARD", "PAYMENT")


def test_audit_events_endpoint_rejects_limit_above_the_documented_cap(client, merchant_headers):
    response = client.get("/dashboard/audit-events?limit=1000", headers=merchant_headers)
    assert response.status_code == 422


def test_order_detail_endpoint_rejects_missing_token(client, db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM orders LIMIT 1")
        row = cur.fetchone()
    if row is None:
        pytest.skip("no orders exist yet in this environment")
    response = client.get(f"/dashboard/orders/{row[0]}")
    assert response.status_code == 401


def test_order_detail_endpoint_returns_the_documented_shape(client, merchant_headers, db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM orders LIMIT 1")
        row = cur.fetchone()
    if row is None:
        pytest.skip("no orders exist yet in this environment")

    response = client.get(f"/dashboard/orders/{row[0]}", headers=merchant_headers)
    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == {
        "order_id", "status", "amount_paise", "currency", "razorpay_order_id",
        "razorpay_payment_id", "created_at", "updated_at", "customer_id",
        "customer_label", "cart_id", "items", "guard_decision_id", "decision",
        "checks", "reasons", "requested_amount_paise", "authoritative_amount_paise",
        "idempotency_key", "guard_decision_at", "confirmed_at", "audit_events",
    }
    assert body["decision"] == "ALLOW", "an orders row only ever exists for an ALLOW decision"


def test_order_detail_endpoint_404s_for_an_unknown_order_id(client, merchant_headers):
    response = client.get(f"/dashboard/orders/{uuid.uuid4()}", headers=merchant_headers)
    assert response.status_code == 404


def test_order_detail_endpoint_response_contains_no_secret_markers(client, merchant_headers, db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM orders LIMIT 1")
        row = cur.fetchone()
    if row is None:
        pytest.skip("no orders exist yet in this environment")
    response = client.get(f"/dashboard/orders/{row[0]}", headers=merchant_headers)
    body_text = response.text.lower()
    for marker in SECRET_MARKERS:
        assert marker not in body_text, f"response leaked a secret-shaped marker: {marker!r}"


# --- read-only / no mutation ------------------------------------------------

def test_dashboard_endpoints_only_accept_get(client, merchant_headers):
    for path in DASHBOARD_ENDPOINTS:
        response = client.post(path, headers=merchant_headers)
        assert response.status_code == 405


def test_calling_every_dashboard_endpoint_does_not_change_row_counts(client, merchant_headers, db_connection):
    def _counts():
        with db_connection.cursor() as cur:
            cur.execute(
                "SELECT (SELECT count(*) FROM orders), (SELECT count(*) FROM guard_decisions), "
                "(SELECT count(*) FROM products), (SELECT count(*) FROM carts), "
                "(SELECT count(*) FROM agents)"
            )
            return cur.fetchone()

    before = _counts()
    for path in DASHBOARD_ENDPOINTS:
        client.get(path, headers=merchant_headers)
    client.get("/dashboard/revenue?group_by=week", headers=merchant_headers)
    after = _counts()
    assert after == before


def test_calling_decisions_endpoint_does_not_alter_a_specific_decisions_row(
    client, merchant_headers, db_connection,
):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, decision, checks, reasons FROM guard_decisions ORDER BY created_at DESC LIMIT 1")
        before = cur.fetchone()
    if before is None:
        pytest.skip("no guard_decisions rows exist yet in this environment")

    client.get("/dashboard/decisions?limit=5", headers=merchant_headers)

    with db_connection.cursor() as cur:
        cur.execute("SELECT id, decision, checks, reasons FROM guard_decisions WHERE id = %s", (before[0],))
        after = cur.fetchone()
    assert after == before


def test_calling_inventory_endpoint_does_not_alter_product_stock(client, merchant_headers, db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, stock FROM products ORDER BY id")
        before = cur.fetchall()
    client.get("/dashboard/inventory", headers=merchant_headers)
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, stock FROM products ORDER BY id")
        after = cur.fetchall()
    assert after == before


# --- secret / credential absence --------------------------------------------

SECRET_MARKERS = (
    "razorpay_key_secret", "razorpay_webhook_secret", "key_secret", "webhook_secret",
    "session_token_hash", "groq_api_key", "gsk_", "dashboard_token",
)


@pytest.mark.parametrize("path", DASHBOARD_ENDPOINTS)
def test_dashboard_responses_contain_no_secret_markers(client, merchant_headers, path):
    response = client.get(path, headers=merchant_headers)
    body_text = response.text.lower()
    for marker in SECRET_MARKERS:
        assert marker not in body_text, f"response leaked a secret-shaped marker: {marker!r}"


def test_dashboard_401_response_does_not_echo_the_presented_token(client):
    response = client.get(
        "/dashboard/summary", headers={"Authorization": "Bearer super-secret-guess-value"},
    )
    assert response.status_code == 401
    assert "super-secret-guess-value" not in response.text
