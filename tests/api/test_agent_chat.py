"""POST /agent/chat endpoint tests.

Two tiers, deliberately kept separate:
  - Deterministic tests below use a FakeLLMProvider (dependency-injected via
    FastAPI's app.dependency_overrides) so they run without
    ANTHROPIC_API_KEY and never call a real model.
  - test_real_llm_end_to_end_against_seeded_catalog is the actual
    integration test the Day 3 spec asks for -- it calls the real
    Anthropic API. It SKIPS (not passes, not fails) when
    ANTHROPIC_API_KEY isn't configured, per the instruction not to
    fabricate an LLM success.
"""

import os

import pytest
from fastapi.testclient import TestClient

from apps.api.main import app
from apps.api.routes import agent as agent_routes
from tests.agent.fakes import FakeLLMProvider, text_response, tool_call_response


@pytest.fixture
def fake_llm_client():
    fake = FakeLLMProvider([
        tool_call_response("search_products", {
            "category": "running_shoes", "max_price_rupees": 5000,
            "excluded_color": "black", "brand": None, "color": None,
            "use_case": None, "available_only": None,
        }),
        text_response("Here are a few running shoes under Rs 5,000."),
    ])
    app.dependency_overrides[agent_routes.get_llm_provider] = lambda: fake
    try:
        yield TestClient(app), fake
    finally:
        app.dependency_overrides.pop(agent_routes.get_llm_provider, None)


def test_chat_endpoint_returns_reply_and_real_products(fake_llm_client):
    client, _fake = fake_llm_client
    response = client.post("/agent/chat", json={
        "message": "I need running shoes under Rs 5,000 for daily training. I don't want black.",
    })
    assert response.status_code == 200
    body = response.json()
    assert body["reply"] == "Here are a few running shoes under Rs 5,000."
    assert body["session_id"]
    names = {p["name"] for p in body["products"]}
    assert names == {"Nike Air Run", "Adidas Runner", "Puma Velocity"}
    for product in body["products"]:
        assert isinstance(product["price_paise"], int)


def test_chat_endpoint_preserves_session_across_requests(fake_llm_client):
    client, _fake = fake_llm_client
    r1 = client.post("/agent/chat", json={"message": "running shoes"})
    session_id = r1.json()["session_id"]

    app.dependency_overrides[agent_routes.get_llm_provider] = lambda: FakeLLMProvider(
        [text_response("Sure, following up.")]
    )
    r2 = client.post("/agent/chat", json={
        "message": "what about that first one", "session_id": session_id,
    })
    assert r2.status_code == 200
    assert r2.json()["session_id"] == session_id


def test_chat_endpoint_rejects_empty_message(fake_llm_client):
    client, _fake = fake_llm_client
    response = client.post("/agent/chat", json={"message": "   "})
    assert response.status_code == 422


def test_chat_endpoint_returns_503_when_anthropic_key_not_configured(monkeypatch):
    """No dependency override here -- exercises the real
    get_llm_provider -> AnthropicLLMProvider() construction path."""
    from apps.api.config import get_settings

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    get_settings.cache_clear()
    try:
        client = TestClient(app)
        response = client.post("/agent/chat", json={"message": "hello"})
        assert response.status_code == 503
    finally:
        get_settings.cache_clear()


# --- Real end-to-end integration test (Day 3 spec requirement) -----------

def test_real_llm_end_to_end_against_seeded_catalog(db_connection):
    """The actual integration test: a real Anthropic API call, real tool
    execution, real seeded database. Skips (does not fail, does not fake
    success) if ANTHROPIC_API_KEY is not configured in this environment."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        pytest.skip(
            "ANTHROPIC_API_KEY not configured -- real end-to-end agent "
            "test cannot run in this environment. See Day 3 report."
        )

    from apps.api.config import get_settings
    get_settings.cache_clear()

    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE active = true")
        real_product_ids = {str(row[0]) for row in cur.fetchall()}

    client = TestClient(app)
    response = client.post("/agent/chat", json={
        "message": "I need running shoes under Rs 5,000 for daily training. I don't want black.",
    })
    assert response.status_code == 200
    body = response.json()
    assert body["products"], "real agent returned no products for the canonical demo query"
    for product in body["products"]:
        assert product["id"] in real_product_ids, (
            f"agent surfaced product id {product['id']} that does not exist "
            "in the seeded database -- possible hallucination"
        )
