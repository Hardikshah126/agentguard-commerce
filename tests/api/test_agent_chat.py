"""POST /agent/chat endpoint tests.

Two tiers, deliberately kept separate:
  - Deterministic tests below use a FakeLLMProvider (dependency-injected via
    FastAPI's app.dependency_overrides) so they run without
    GROQ_API_KEY and never call a real model.
  - test_real_groq_end_to_end_against_seeded_catalog is the actual
    integration test the Day 3 spec asks for -- it calls the real
    Groq API. It SKIPS (not passes, not fails) when
    GROQ_API_KEY isn't configured, per the instruction not to
    fabricate an LLM success.
"""

import httpx
import pytest
from fastapi.testclient import TestClient
from groq import APIStatusError

from apps.api.main import app
from apps.api.routes import agent as agent_routes
from tests.agent.fakes import FailingLLMProvider, FakeLLMProvider, text_response, tool_call_response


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


def test_chat_endpoint_returns_a_new_session_token_on_first_message(fake_llm_client):
    client, _fake = fake_llm_client
    response = client.post("/agent/chat", json={"message": "running shoes"})
    assert response.status_code == 200
    assert response.json()["session_token"]  # a new session was created


def test_chat_endpoint_preserves_session_across_requests_via_bearer_token(fake_llm_client):
    """Day 4: continuity is via the Authorization bearer token, not a
    client-supplied session_id in the body (removed from ChatRequest --
    AD-09, "client-supplied session_id is never trusted for authorization").
    """
    client, _fake = fake_llm_client
    r1 = client.post("/agent/chat", json={"message": "running shoes"})
    session_id = r1.json()["session_id"]
    token = r1.json()["session_token"]
    assert token

    app.dependency_overrides[agent_routes.get_llm_provider] = lambda: FakeLLMProvider(
        [text_response("Sure, following up.")]
    )
    r2 = client.post(
        "/agent/chat",
        json={"message": "what about that first one"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r2.status_code == 200
    assert r2.json()["session_id"] == session_id
    # Reusing a still-valid token must not issue a second one.
    assert r2.json()["session_token"] is None


def test_chat_endpoint_ignores_client_supplied_session_id_in_body(fake_llm_client):
    """The field was removed from ChatRequest entirely -- FastAPI/Pydantic
    silently ignores an unknown extra field rather than erroring, and it
    must have zero effect on which session is used."""
    client, _fake = fake_llm_client
    response = client.post("/agent/chat", json={
        "message": "hello", "session_id": "attacker-supplied-session-id",
    })
    assert response.status_code == 200
    assert response.json()["session_id"] != "attacker-supplied-session-id"


def test_chat_endpoint_rejects_empty_message(fake_llm_client):
    client, _fake = fake_llm_client
    response = client.post("/agent/chat", json={"message": "   "})
    assert response.status_code == 422


def test_chat_endpoint_returns_503_when_groq_key_not_configured(monkeypatch):
    """Exercises the real get_llm_provider -> GroqLLMProvider() ->
    create_message() path (no FakeLLMProvider override), with the
    underlying Settings forced to have no key -- this environment's real
    .env may itself have a real GROQ_API_KEY, and pydantic-settings reads
    the .env file directly, so monkeypatch.delenv alone would not reliably
    hide it (see tests/agent/test_llm.py for the same gotcha at the
    provider-unit level)."""
    import services.agent.llm as llm_module
    from apps.api.config import Settings

    monkeypatch.setattr(llm_module, "get_settings", lambda: Settings(_env_file=None))

    client = TestClient(app)
    response = client.post("/agent/chat", json={"message": "hello"})
    assert response.status_code == 503


# --- Day 4 audit fix B1: graceful handling of a live LLM provider failure -
#
# Originally reproduced live against the real Gemini API (Day 4 audit): a
# deprecated/unavailable model returned google.genai.errors.ClientError,
# which is not a RuntimeError, so it previously reached FastAPI's default
# handler as an unhandled 500 -- exposing a raw traceback instead of a safe
# error. Re-verified against the current provider (GroqCloud's `groq` SDK,
# a Stainless-generated OpenAI-compatible client -- every HTTP error it
# raises derives from groq.APIError / groq.APIStatusError).


def _fake_groq_status_error(status_code: int, message: str) -> APIStatusError:
    """A real groq.APIStatusError, constructed the same way the SDK's own
    error-handling code does (confirmed by reading its source:
    APIStatusError.__init__(message, *, response: httpx.Response, body)),
    with a synthetic httpx.Response standing in for a real HTTP round
    trip -- no network call needed to produce a realistic error shape."""
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(status_code=status_code, request=request)
    return APIStatusError(message, response=response, body={"error": {"message": message}})


def test_chat_endpoint_returns_503_on_llm_provider_auth_error():
    """groq.APIStatusError (401, e.g. an invalid/revoked GROQ_API_KEY)
    must become a clean 503, not an unhandled 500, and must never leak
    the provider's own error text."""
    exc = _fake_groq_status_error(401, "Incorrect API key provided")
    app.dependency_overrides[agent_routes.get_llm_provider] = lambda: FailingLLMProvider(exc)
    try:
        client = TestClient(app)
        response = client.post("/agent/chat", json={"message": "hello"})
    finally:
        app.dependency_overrides.pop(agent_routes.get_llm_provider, None)

    assert response.status_code == 503
    body = response.json()
    # Safe, fixed message only -- never the provider's own error text.
    assert body["detail"] == (
        "The shopping assistant is temporarily unavailable. Please try again shortly."
    )
    body_text = response.text.lower()
    for leaked in ("incorrect api key", "traceback", "apistatuserror", "401"):
        assert leaked not in body_text, f"response leaked internal detail: {leaked!r}"


def test_chat_endpoint_returns_503_on_llm_provider_rate_limit_error():
    """groq.APIStatusError (429, a provider rate limit) must be handled
    the same way -- the exact real failure mode encountered during this
    project's own Gemini migration testing, now re-verified against the
    current provider's own error shape."""
    exc = _fake_groq_status_error(429, "Rate limit reached, please try again later")
    app.dependency_overrides[agent_routes.get_llm_provider] = lambda: FailingLLMProvider(exc)
    try:
        client = TestClient(app)
        response = client.post("/agent/chat", json={"message": "hello"})
    finally:
        app.dependency_overrides.pop(agent_routes.get_llm_provider, None)

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "The shopping assistant is temporarily unavailable. Please try again shortly."
    )
    assert "rate limit reached" not in response.text.lower()


def test_chat_endpoint_returns_503_on_llm_provider_server_error():
    """groq.APIStatusError (500/503, a transient provider outage) must be
    handled the same way."""
    exc = _fake_groq_status_error(503, "The model is currently overloaded")
    app.dependency_overrides[agent_routes.get_llm_provider] = lambda: FailingLLMProvider(exc)
    try:
        client = TestClient(app)
        response = client.post("/agent/chat", json={"message": "hello"})
    finally:
        app.dependency_overrides.pop(agent_routes.get_llm_provider, None)

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "The shopping assistant is temporarily unavailable. Please try again shortly."
    )
    assert "currently overloaded" not in response.text.lower()


# --- Real end-to-end integration tests (Day 3 spec requirement) ----------
#
# Both tests below exercise the full real chain: user message -> Grok ->
# function call -> real catalog tool (services/agent/tools.py, real DB) ->
# tool result -> Grok final response. Both SKIP (never fail, never fake
# success) if GROK_API_KEY is not configured in this environment.

def _require_groq_key() -> None:
    # Checks the resolved setting, not os.environ directly -- the key may
    # be configured only in .env (pydantic-settings reads that file
    # itself), which a bare os.environ.get would miss entirely.
    from apps.api.config import get_settings

    get_settings.cache_clear()
    if not get_settings().groq_api_key:
        pytest.skip(
            "GROQ_API_KEY not configured -- real end-to-end agent "
            "test cannot run in this environment. See the provider-swap report."
        )


def test_real_groq_end_to_end_against_seeded_catalog(db_connection):
    """The canonical demo query, against the real Groq API."""
    _require_groq_key()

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
        assert isinstance(product["price_paise"], int)


def test_real_groq_reply_never_contains_a_raw_markdown_table(db_connection):
    """Customer-facing shopping UX polish: the reported defect was the
    real model dumping a raw Markdown table ("| Shoe | Brand | Price |
    ...") into chat -- apps/web/src/components/ChatPanel.tsx renders
    this text completely unescaped (confirmed by inspection: a plain
    React text child, no markdown parser anywhere in the chain), so
    whatever the model writes is exactly what the customer sees. This is
    the only test that can actually prove the SYSTEM_PROMPT edit fixes
    the real, reported problem -- a structural assertion on the prompt's
    own text (tests/agent/test_system_prompt.py) proves the instruction
    exists, not that a real model obeys it."""
    _require_groq_key()

    client = TestClient(app)
    response = client.post("/agent/chat", json={
        "message": "I need a running shoe under Rs 5,000 but I don't want black.",
    })
    assert response.status_code == 200
    reply = response.json()["reply"]
    assert reply, "real agent returned no final text response"

    # Found for real during manual verification of this exact fix: a
    # single "|" used as an inline field separator ("Price: X | Color: Y")
    # is still database-shaped even though it isn't a full multi-row
    # table -- the prompt now bans any "|" character at all, not just a
    # two-pipe table-row shape.
    assert "|" not in reply, f"reply still contains a pipe character: {reply!r}"
    assert "```" not in reply, "reply contains a raw Markdown code block"
    # ChatPanel.tsx renders the reply as unescaped plain text -- "**bold**"
    # would show up as literal asterisks to the customer. Caught for real
    # during manual verification of this exact fix (a real Groq reply used
    # ** before the prompt explicitly banned it).
    assert "**" not in reply, "reply contains raw Markdown bold syntax that will render as literal asterisks"


def test_real_groq_preference_refinement_across_turns(db_connection):
    """Multi-turn refinement against the real Groq API: initial query,
    then a follow-up preference change in the same session -- confirms
    tool results are replayed correctly on the second turn (the exact
    thing services/agent/llm.py's message translation must get right).
    Not a strict assertion on exact product sets (a real model's
    phrasing/tool-call choices can vary turn to turn) -- asserts on what
    must always hold regardless of exact wording: the session persists,
    and every product surfaced across both turns is real."""
    _require_groq_key()

    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE active = true")
        real_product_ids = {str(row[0]) for row in cur.fetchall()}

    client = TestClient(app)
    r1 = client.post("/agent/chat", json={
        "message": "I need running shoes under Rs 5,000.",
    })
    assert r1.status_code == 200
    session_id = r1.json()["session_id"]
    token = r1.json()["session_token"]
    assert session_id and token

    r2 = client.post(
        "/agent/chat",
        json={"message": "I don't want black. Show me Nike if you have it."},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r2.status_code == 200
    assert r2.json()["session_id"] == session_id

    for product in r1.json()["products"] + r2.json()["products"]:
        assert product["id"] in real_product_ids


# --- Day 4 literal integration flow ----------------------------------
# customer session -> chat -> add_to_cart -> get_cart -> deterministic
# total -> what the frontend receives and renders (ChatResponse.cart).
# FakeLLMProvider, not the real API -- this proves the wiring, same
# distinction as every other FakeLLMProvider test in this file/project.

def test_full_flow_session_chat_add_to_cart_get_cart_deterministic_total(db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, price_paise FROM products WHERE name = 'Nike Air Run'")
        product_id, price_paise = cur.fetchone()

    fake = FakeLLMProvider([
        tool_call_response("add_to_cart", {
            "product_id": str(product_id), "size": None, "quantity": 2,
        }),
        text_response("Added 2 Nike Air Run to your cart."),
    ])
    app.dependency_overrides[agent_routes.get_llm_provider] = lambda: fake
    client = TestClient(app)
    session_id = None
    try:
        # 1. customer session -- implicit, via the first chat call (no
        #    separate POST /session needed; see apps/api/routes/agent.py).
        # 2. chat -> add_to_cart
        response = client.post("/agent/chat", json={"message": "add 2 Nike Air Run to my cart"})
        assert response.status_code == 200
        body = response.json()
        session_id = body["session_id"]
        token = body["session_token"]
        assert token

        # 3. get_cart / deterministic total -- what the frontend receives
        #    to render a cart (apps/web/src/components/CartPanel.tsx).
        cart = body["cart"]
        assert cart is not None, "ChatResponse.cart must reflect the cart the tool just built"
        assert len(cart["items"]) == 1
        item = cart["items"][0]
        assert item["product_id"] == str(product_id)
        assert item["quantity"] == 2
        assert item["unit_price_paise"] == price_paise == 449_900
        assert item["line_total_paise"] == price_paise * 2 == 899_800
        assert cart["total_paise"] == 899_800
        assert isinstance(cart["total_paise"], int)  # integer paise, never a float

        # Continuing the session (same bearer token) and asking about the
        # cart again must show the same, still-correct state.
        app.dependency_overrides[agent_routes.get_llm_provider] = lambda: FakeLLMProvider(
            [tool_call_response("get_cart", {}), text_response("You have 2 Nike Air Run in your cart.")]
        )
        r2 = client.post(
            "/agent/chat",
            json={"message": "what's in my cart?"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r2.status_code == 200
        assert r2.json()["session_id"] == session_id
        assert r2.json()["cart"]["total_paise"] == 899_800
    finally:
        app.dependency_overrides.pop(agent_routes.get_llm_provider, None)
        if session_id:
            with db_connection.cursor() as cur:
                cur.execute(
                    "SELECT customer_id FROM sessions WHERE id = %s", (session_id,)
                )
                row = cur.fetchone()
                customer_id = row[0] if row else None
                cur.execute(
                    "DELETE FROM cart_items WHERE cart_id IN "
                    "(SELECT id FROM carts WHERE session_id = %s)", (session_id,),
                )
                cur.execute("DELETE FROM carts WHERE session_id = %s", (session_id,))
                cur.execute("DELETE FROM sessions WHERE id = %s", (session_id,))
                if customer_id:
                    cur.execute("DELETE FROM customers WHERE id = %s", (customer_id,))
            db_connection.commit()
