"""POST /agent/chat endpoint tests.

Two tiers, deliberately kept separate:
  - Deterministic tests below use a FakeLLMProvider (dependency-injected via
    FastAPI's app.dependency_overrides) so they run without
    GEMINI_API_KEY and never call a real model.
  - test_real_llm_end_to_end_against_seeded_catalog is the actual
    integration test the Day 3 spec asks for -- it calls the real
    Gemini API. It SKIPS (not passes, not fails) when
    GEMINI_API_KEY isn't configured, per the instruction not to
    fabricate an LLM success.
"""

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


def test_chat_endpoint_returns_503_when_gemini_key_not_configured(monkeypatch):
    """Exercises the real get_llm_provider -> GeminiLLMProvider() ->
    create_message() path (no FakeLLMProvider override), with the
    underlying Settings forced to have no key -- this environment's real
    .env may itself have a real GEMINI_API_KEY, and pydantic-settings reads
    the .env file directly, so monkeypatch.delenv alone would not reliably
    hide it (see tests/agent/test_llm.py for the same gotcha at the
    provider-unit level)."""
    import services.agent.llm as llm_module
    from apps.api.config import Settings

    monkeypatch.setattr(llm_module, "get_settings", lambda: Settings(_env_file=None))

    client = TestClient(app)
    response = client.post("/agent/chat", json={"message": "hello"})
    assert response.status_code == 503


# --- Real end-to-end integration tests (Day 3 spec requirement) ----------
#
# Both tests below exercise the full real chain: user message -> Gemini ->
# function call -> real catalog tool (services/agent/tools.py, real DB) ->
# tool result -> Gemini final response. Both SKIP (never fail, never fake
# success) if GEMINI_API_KEY is not configured in this environment.

def _require_gemini_key() -> None:
    # Checks the resolved setting, not os.environ directly -- the key may
    # be configured only in .env (pydantic-settings reads that file
    # itself), which a bare os.environ.get would miss entirely.
    from apps.api.config import get_settings

    get_settings.cache_clear()
    if not get_settings().gemini_api_key:
        pytest.skip(
            "GEMINI_API_KEY not configured -- real end-to-end agent "
            "test cannot run in this environment. See the provider-swap report."
        )


def test_real_gemini_end_to_end_against_seeded_catalog(db_connection):
    """The canonical demo query, against the real Gemini API."""
    _require_gemini_key()

    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE active = true")
        real_product_ids = {str(row[0]) for row in cur.fetchall()}

    client = TestClient(app)
    response = client.post("/agent/chat", json={
        "message": "I need running shoes under Rs 5,000 for daily training. I don't want black.",
    })
    assert response.status_code == 200
    body = response.json()
    assert body["reply"], "real agent returned no final text response"
    assert body["products"], "real agent returned no products for the canonical demo query"
    for product in body["products"]:
        assert product["id"] in real_product_ids, (
            f"agent surfaced product id {product['id']} that does not exist "
            "in the seeded database -- possible hallucination"
        )


def test_real_gemini_preference_refinement_across_turns(db_connection):
    """Multi-turn refinement against the real Gemini API: initial query,
    then a follow-up preference change in the same session. Not a strict
    assertion on exact product sets (a real model's phrasing/tool-call
    choices can vary turn to turn) -- asserts on what must always hold
    regardless of exact wording: the session persists, and every product
    surfaced across both turns is real."""
    _require_gemini_key()

    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE active = true")
        real_product_ids = {str(row[0]) for row in cur.fetchall()}

    client = TestClient(app)
    r1 = client.post("/agent/chat", json={
        "message": "I need running shoes under Rs 5,000.",
    })
    assert r1.status_code == 200
    session_id = r1.json()["session_id"]
    assert session_id

    r2 = client.post("/agent/chat", json={
        "message": "I don't want black. Show me Nike if you have it.",
        "session_id": session_id,
    })
    assert r2.status_code == 200
    assert r2.json()["session_id"] == session_id

    for product in r1.json()["products"] + r2.json()["products"]:
        assert product["id"] in real_product_ids
