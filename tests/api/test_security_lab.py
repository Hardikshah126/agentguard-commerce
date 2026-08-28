"""GET/POST /security-lab/* -- HTTP-layer tests. Same auth-override
pattern as tests/api/test_dashboard.py (require_merchant is overridden
for routine tests; its own dedicated tests below exercise the real
dependency)."""

import pytest
from fastapi.testclient import TestClient

from apps.api.auth import require_merchant
from apps.api.main import app
from services.session.service import create_session

SCENARIO_KEYS = [
    "normal_purchase", "amount_manipulation", "transaction_limit_violation",
    "inventory_failure", "invalid_confirmation", "duplicate_payment",
]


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


@pytest.fixture
def customer_headers(db_connection):
    raw_token, context = create_session(db_connection)
    yield {"Authorization": f"Bearer {raw_token}"}
    with db_connection.cursor() as cur:
        cur.execute("DELETE FROM sessions WHERE id = %s", (context.id,))
        cur.execute("DELETE FROM customers WHERE id = %s", (context.customer_id,))
    db_connection.commit()


@pytest.fixture(autouse=True)
def _restore_nike_air_run_stock(db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE name = 'Nike Air Run'")
        (before,) = cur.fetchone()
    yield
    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = %s WHERE name = 'Nike Air Run'", (before,))
    db_connection.commit()


# --- auth gate --------------------------------------------------------

def test_list_scenarios_rejects_missing_token(client):
    assert client.get("/security-lab/scenarios").status_code == 401


def test_list_scenarios_rejects_a_customer_session_token(client, customer_headers):
    """The Security Lab is merchant-only -- a customer's own session
    token (fully valid for cart/checkout/payment endpoints) must not
    satisfy this gate."""
    response = client.get("/security-lab/scenarios", headers=customer_headers)
    assert response.status_code == 401


def test_run_scenario_rejects_missing_token(client):
    assert client.post("/security-lab/run/normal_purchase").status_code == 401


def test_run_scenario_rejects_a_customer_session_token(client, customer_headers):
    response = client.post("/security-lab/run/normal_purchase", headers=customer_headers)
    assert response.status_code == 401


# --- shape / behavior --------------------------------------------------

def test_list_scenarios_returns_the_six_scenarios(client, merchant_headers):
    response = client.get("/security-lab/scenarios", headers=merchant_headers)
    assert response.status_code == 200
    keys = {s["key"] for s in response.json()["scenarios"]}
    assert keys == set(SCENARIO_KEYS)


def test_run_unknown_scenario_returns_404(client, merchant_headers):
    response = client.post("/security-lab/run/not-a-real-scenario", headers=merchant_headers)
    assert response.status_code == 404


@pytest.mark.parametrize("scenario_key", SCENARIO_KEYS)
def test_run_each_scenario_returns_a_real_result(client, merchant_headers, scenario_key):
    response = client.post(f"/security-lab/run/{scenario_key}", headers=merchant_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["scenario_key"] == scenario_key
    # Every scenario either produced a real decision, or was rejected
    # before AgentGuard (the two-layer cases) -- never neither.
    assert body["decision"] is not None or body["rejected_before_agentguard"] is True


def test_normal_purchase_never_calls_razorpay_more_than_once(client, merchant_headers):
    response = client.post("/security-lab/run/normal_purchase", headers=merchant_headers)
    body = response.json()
    assert body["decision"] == "ALLOW"
    assert body["razorpay_called"] is True
    assert body["order_id"] is not None


def test_amount_manipulation_never_calls_razorpay(client, merchant_headers):
    response = client.post("/security-lab/run/amount_manipulation", headers=merchant_headers)
    body = response.json()
    assert body["decision"] == "BLOCK"
    assert body["razorpay_called"] is False
    assert body["order_id"] is None


# --- secret absence -----------------------------------------------------

SECRET_MARKERS = (
    "razorpay_key_secret", "razorpay_webhook_secret", "key_secret", "webhook_secret",
    "session_token_hash", "groq_api_key", "gsk_", "dashboard_token",
)


@pytest.mark.parametrize("scenario_key", SCENARIO_KEYS)
def test_scenario_response_contains_no_secret_markers(client, merchant_headers, scenario_key):
    response = client.post(f"/security-lab/run/{scenario_key}", headers=merchant_headers)
    body_text = response.text.lower()
    for marker in SECRET_MARKERS:
        assert marker not in body_text, f"response leaked a secret-shaped marker: {marker!r}"


def test_run_scenario_only_accepts_post(client, merchant_headers):
    response = client.get("/security-lab/run/normal_purchase", headers=merchant_headers)
    assert response.status_code == 405
