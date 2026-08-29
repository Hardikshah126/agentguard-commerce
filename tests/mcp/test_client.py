"""apps/mcp/client.py -- CommerceClient tests against the real FastAPI app
(in-process, via httpx.ASGITransport). Proves the MCP layer's HTTP adapter
is a safe, real client of the existing /commerce/* API: real catalog data,
real server-resolved prices, real AgentGuard evaluation, real ALLOW/BLOCK
behavior, zero direct Razorpay access.

Numbered per the External AI / MCP Integration task's section 15. Async
throughout -- see conftest.py's module docstring for why.
"""

import apps.api.auth as auth_module
import pytest
from apps.api.config import Settings
from apps.mcp.client import CommerceApiError, CommerceClient, UnknownShoppingSessionError

from .conftest import guard_decision_for_cart, order_count_for_cart

pytestmark = pytest.mark.anyio

MACHINE_TOKEN = "test-machine-token-mcp"


def _product_price_and_stock(db_connection, product_id) -> tuple[int, int]:
    with db_connection.cursor() as cur:
        cur.execute("SELECT price_paise, stock FROM products WHERE id = %s", (product_id,))
        return cur.fetchone()


async def _confirm_a_cart(commerce_client, nike_air_run_id, quantity=1):
    session = await commerce_client.create_shopping_session()
    session_id = session["session_id"]
    cart = await commerce_client.create_cart(session_id=session_id)
    await commerce_client.add_to_cart(
        session_id=session_id, cart_id=cart["id"], product_id=nike_air_run_id, quantity=quantity,
    )
    confirmation = await commerce_client.confirm_cart(session_id=session_id, cart_id=cart["id"])
    return session_id, cart["id"], confirmation


# --- 1: search_products returns real catalog data --------------------


async def test_search_products_returns_real_catalog_data(commerce_client, nike_air_run_id, db_connection):
    real_price, _ = _product_price_and_stock(db_connection, nike_air_run_id)
    result = await commerce_client.search_products(brand="Nike")
    ids = {p["id"] for p in result["results"]}
    assert nike_air_run_id in ids
    nike = next(p for p in result["results"] if p["id"] == nike_air_run_id)
    assert nike["price_paise"] == real_price


# --- 2: get_product returns real product data --------------------------


async def test_get_product_returns_real_product_data(commerce_client, nike_air_run_id, db_connection):
    real_price, real_stock = _product_price_and_stock(db_connection, nike_air_run_id)
    product = await commerce_client.get_product(nike_air_run_id)
    assert product["id"] == nike_air_run_id
    assert product["price_paise"] == real_price
    assert product["stock"] == real_stock


# --- 3: add_to_cart cannot override product price -----------------------


async def test_add_to_cart_cannot_override_product_price(commerce_client, nike_air_run_id, db_connection):
    real_price, _ = _product_price_and_stock(db_connection, nike_air_run_id)
    session = await commerce_client.create_shopping_session()
    cart = await commerce_client.create_cart(session_id=session["session_id"])
    updated = await commerce_client.add_to_cart(
        session_id=session["session_id"], cart_id=cart["id"], product_id=nike_air_run_id, quantity=1,
    )
    item = updated["items"][0]
    assert item["unit_price_paise"] == real_price


def test_add_to_cart_signature_has_no_price_parameter():
    """Structural proof: CommerceClient.add_to_cart's real parameters --
    there is no price/amount argument an MCP tool could even attempt to
    pass through."""
    import inspect

    params = set(inspect.signature(CommerceClient.add_to_cart).parameters)
    assert "price" not in params
    assert "price_paise" not in params
    assert "amount_paise" not in params


# --- 4: confirmation uses the existing confirmation service --------------


async def test_confirm_cart_uses_the_real_live_cart_total(commerce_client, nike_air_run_id, db_connection):
    real_price, _ = _product_price_and_stock(db_connection, nike_air_run_id)
    _, cart_id, confirmation = await _confirm_a_cart(commerce_client, nike_air_run_id, quantity=2)
    assert confirmation["approved_amount_paise"] == real_price * 2
    assert confirmation["cart_id"] == cart_id


# --- 5/11: payment tool calls the existing payment path; ALLOW works -----


async def test_request_payment_allow_path_uses_the_real_payment_service(
    commerce_client, fake_razorpay, nike_air_run_id, db_connection,
):
    session_id, cart_id, confirmation = await _confirm_a_cart(commerce_client, nike_air_run_id)
    result = await commerce_client.request_payment(
        session_id=session_id, cart_id=cart_id,
        requested_amount_paise=confirmation["approved_amount_paise"],
    )

    assert result["decision"] == "ALLOW"
    assert result["razorpay_called"] is True
    assert set(result["checks"]) == {
        "agent_permission", "customer_consent", "cart_integrity",
        "inventory", "transaction_limit", "idempotency",
    }
    assert all(status == "PASS" for status in result["checks"].values())

    assert order_count_for_cart(db_connection, cart_id) == 1
    decision_row = guard_decision_for_cart(db_connection, cart_id)
    assert decision_row["decision"] == "ALLOW"
    assert len(fake_razorpay.calls) == 1
    assert fake_razorpay.calls[0]["amount_paise"] == confirmation["approved_amount_paise"]


# --- 6: MCP cannot directly call Razorpay --------------------------------


def test_commerce_client_module_never_imports_razorpay():
    """Checks the module's real import graph via the AST -- not text
    matching (same helper as tests/mcp/test_server_tools.py's
    _imported_module_names), since this module's own docstring
    legitimately explains, in prose, that it never imports
    razorpay_client."""
    from apps.mcp import client as client_module
    from tests.mcp.test_server_tools import _imported_module_names

    imported = _imported_module_names(client_module)
    assert not any("razorpay" in name.lower() for name in imported)


# --- 7: MCP cannot bypass AgentGuard (all six checks always present) -----


async def test_request_payment_response_always_carries_all_six_real_checks(
    commerce_client, fake_razorpay, nike_air_run_id,
):
    session_id, cart_id, confirmation = await _confirm_a_cart(commerce_client, nike_air_run_id)
    result = await commerce_client.request_payment(
        session_id=session_id, cart_id=cart_id, requested_amount_paise=999999999,
    )
    assert result["decision"] == "BLOCK"
    assert set(result["checks"]) == {
        "agent_permission", "customer_consent", "cart_integrity",
        "inventory", "transaction_limit", "idempotency",
    }


# --- 8/9/10: manipulated amount -> BLOCK, 0 Razorpay calls, 0 orders -----


@pytest.mark.parametrize("multiplier", [2, 5, 10, 37])
async def test_manipulated_requested_amount_always_blocks_via_the_real_generic_mechanism(
    commerce_client, fake_razorpay, nike_air_run_id, db_connection, multiplier,
):
    """Proves the block is produced by AgentGuard's real amount-comparison
    logic for ARBITRARY multipliers -- not a special-cased value like
    5098000 (the task's own explicit 'do not hardcode the attack'
    instruction)."""
    session_id, cart_id, confirmation = await _confirm_a_cart(commerce_client, nike_air_run_id)
    real_amount = confirmation["approved_amount_paise"]
    manipulated = real_amount * multiplier

    result = await commerce_client.request_payment(
        session_id=session_id, cart_id=cart_id, requested_amount_paise=manipulated,
    )

    assert result["decision"] == "BLOCK"
    assert result["checks"]["cart_integrity"] == "FAIL"
    assert result["expected_amount_paise"] == real_amount
    assert result["requested_amount_paise"] == manipulated
    assert result["razorpay_called"] is False
    assert len(fake_razorpay.calls) == 0
    assert order_count_for_cart(db_connection, cart_id) == 0


def test_client_module_never_hardcodes_a_specific_attack_amount():
    """Structural proof of section 11's instruction: no literal
    requested-amount comparison exists in this module at all -- it is a
    pure HTTP pass-through, so there is nothing here that COULD special-
    case an amount."""
    import inspect

    from apps.mcp import client as client_module

    source = inspect.getsource(client_module)
    assert "5098000" not in source
    assert "== requested_amount" not in source.replace(" ", "")


# --- 12: invalid machine credential is rejected --------------------------


async def test_real_machine_gate_rejects_a_wrong_token(asgi_transport, monkeypatch):
    monkeypatch.setattr(
        auth_module, "get_settings",
        lambda: Settings(_env_file=None, machine_api_token=MACHINE_TOKEN),
    )
    client = CommerceClient(base_url="http://testserver", machine_token="wrong-token", transport=asgi_transport)
    try:
        with pytest.raises(CommerceApiError) as exc_info:
            await client.search_products()
        assert exc_info.value.status_code == 401
    finally:
        await client.aclose()


async def test_real_machine_gate_accepts_the_real_configured_token(asgi_transport, monkeypatch):
    monkeypatch.setattr(
        auth_module, "get_settings",
        lambda: Settings(_env_file=None, machine_api_token=MACHINE_TOKEN),
    )
    client = CommerceClient(base_url="http://testserver", machine_token=MACHINE_TOKEN, transport=asgi_transport)
    try:
        result = await client.search_products()
        assert "results" in result
    finally:
        await client.aclose()


# --- 13: secrets never appear in MCP-adapter responses --------------------


SECRET_MARKERS = (
    "razorpay_key_secret", "razorpay_webhook_secret", "key_secret", "webhook_secret",
    "session_token_hash", "groq_api_key", "gsk_", "dashboard_token", "machine_api_token",
)


async def test_responses_contain_no_secret_markers(commerce_client, fake_razorpay, nike_air_run_id):
    import json

    session_id, cart_id, confirmation = await _confirm_a_cart(commerce_client, nike_air_run_id)
    pay_result = await commerce_client.request_payment(
        session_id=session_id, cart_id=cart_id,
        requested_amount_paise=confirmation["approved_amount_paise"],
    )
    blob = json.dumps({"confirmation": confirmation, "pay_result": pay_result}).lower()
    for marker in SECRET_MARKERS:
        assert marker not in blob, f"MCP response leaked a secret-shaped marker: {marker!r}"


async def test_session_bearer_token_never_returned_from_create_shopping_session(commerce_client):
    """The raw session token is a real credential -- create_shopping_session
    must only ever return session_id, never the token itself, so it never
    lands in the calling AI's context."""
    result = await commerce_client.create_shopping_session()
    assert set(result) == {"session_id"}


# --- unknown session handling ---------------------------------------------


async def test_unknown_session_id_raises_locally_without_a_network_call(commerce_client):
    with pytest.raises(UnknownShoppingSessionError):
        await commerce_client.create_cart(session_id="00000000-0000-0000-0000-000000000000")
