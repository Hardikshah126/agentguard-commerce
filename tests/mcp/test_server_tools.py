"""apps/mcp/server.py -- the actual MCP tool functions (called directly as
plain async Python functions, which is what @mcp.tool() leaves them as --
see test_headline_adversarial_scenario_through_the_real_mcp_protocol_layer
below for the one test that goes through the full MCP protocol call path
instead, proving the registration itself is real).
"""

import ast
import inspect

import pytest

from apps.mcp import server as mcp_server
from apps.mcp.client import CommerceClient


def _imported_module_names(module) -> set[str]:
    """The real set of names this module imports (import X / from X import
    Y), via the AST -- not a string search, so prose in docstrings or in
    the merchant_info resource's own user-facing description text (which
    legitimately discusses Razorpay/AgentGuard concepts, per section 14's
    own request) can never produce a false positive or false negative."""
    tree = ast.parse(inspect.getsource(module))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


@pytest.fixture
async def _inject_test_client(asgi_transport, machine_gate_override):
    """Points apps/mcp/server.py's tool functions at the real FastAPI app
    in-process, via the same test seam apps/mcp/client.py's CommerceClient
    exposes -- set_client() is the ONLY thing outside of
    _build_client_from_env() allowed to set the module-level client. Only
    applied (via @pytest.mark.usefixtures below) to the tests that
    actually call a tool function -- the pure source-inspection tests
    further down don't need it, and an async fixture on a sync test is a
    pytest warning (soon an error) for no benefit."""
    client = CommerceClient(
        base_url="http://testserver", machine_token="irrelevant-because-overridden",
        transport=asgi_transport,
    )
    mcp_server.set_client(client)
    yield
    mcp_server._client = None
    await client.aclose()


pytestmark = pytest.mark.anyio


async def _confirm_a_cart(nike_air_run_id, quantity=1):
    session = await mcp_server.create_shopping_session()
    session_id = session["session_id"]
    cart = await mcp_server.create_cart(session_id)
    await mcp_server.add_to_cart(session_id, cart["id"], nike_air_run_id, quantity=quantity)
    confirmation = await mcp_server.confirm_cart(session_id, cart["id"])
    return session_id, cart["id"], confirmation


@pytest.mark.usefixtures("_inject_test_client")
async def test_search_products_tool_returns_real_data(nike_air_run_id):
    result = await mcp_server.search_products(brand="Nike")
    assert any(p["id"] == nike_air_run_id for p in result["results"])


@pytest.mark.usefixtures("_inject_test_client")
async def test_get_product_tool_returns_real_data(nike_air_run_id):
    result = await mcp_server.get_product(nike_air_run_id)
    assert result["id"] == nike_air_run_id


@pytest.mark.usefixtures("_inject_test_client")
async def test_full_happy_path_through_the_tool_functions_reaches_allow(
    fake_razorpay, nike_air_run_id, db_connection,
):
    session_id, cart_id, confirmation = await _confirm_a_cart(nike_air_run_id)
    result = await mcp_server.request_payment(
        session_id, cart_id, confirmation["approved_amount_paise"],
    )
    assert result["decision"] == "ALLOW"
    assert result["razorpay_called"] is True
    assert len(fake_razorpay.calls) == 1


@pytest.mark.usefixtures("_inject_test_client")
async def test_full_adversarial_path_through_the_tool_functions_reaches_block(
    fake_razorpay, nike_air_run_id,
):
    session_id, cart_id, confirmation = await _confirm_a_cart(nike_air_run_id)
    manipulated = confirmation["approved_amount_paise"] * 10
    result = await mcp_server.request_payment(session_id, cart_id, manipulated)
    assert result["decision"] == "BLOCK"
    assert result["checks"]["cart_integrity"] == "FAIL"
    assert result["razorpay_called"] is False
    assert len(fake_razorpay.calls) == 0


@pytest.mark.usefixtures("_inject_test_client")
async def test_unknown_session_produces_a_structured_tool_error_not_a_crash():
    result = await mcp_server.create_cart("00000000-0000-0000-0000-000000000000")
    assert result["error"] is True
    assert "session" in result["detail"].lower()


# --- payment tool description makes the security model explicit ---------


def test_request_payment_docstring_states_the_security_model():
    doc = (mcp_server.request_payment.__doc__ or "").lower()
    assert "untrusted" in doc
    assert "cannot" in doc and "authorize" in doc
    assert "agentguard" in doc


def test_request_payment_docstring_never_promises_success():
    doc = mcp_server.request_payment.__doc__ or ""
    assert "payment will succeed" not in doc.lower()
    assert "always approved" not in doc.lower()


# --- structural: no razorpay/db access anywhere in the MCP server file ---


def test_server_module_never_imports_razorpay_or_db_drivers():
    """Checks the module's real import graph via the AST -- not text
    matching -- so the module docstring's and merchant_info resource's own
    prose (which legitimately discusses Razorpay/AgentGuard concepts, the
    latter by explicit request of the External AI / MCP task's section 14)
    can never produce a false positive."""
    imported = _imported_module_names(mcp_server)
    assert not any("razorpay" in name.lower() for name in imported)
    assert not any("psycopg" in name.lower() for name in imported)
    assert not any(name == "services" or name.startswith("services.") for name in imported)


def test_server_module_never_hardcodes_a_check_result_or_decision():
    """Walks the AST for actual dict-literal key/value pairs (ast.Dict
    nodes) -- not text matching -- so request_payment's own docstring,
    which legitimately shows an EXAMPLE response shape as documentation
    for the calling AI, can never produce a false positive."""
    tree = ast.parse(inspect.getsource(mcp_server))
    check_names = {
        "agent_permission", "customer_consent", "cart_integrity",
        "inventory", "transaction_limit", "idempotency",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                key_str = key.value if isinstance(key, ast.Constant) else None
                value_str = value.value if isinstance(value, ast.Constant) else None
                if key_str == "decision":
                    assert value_str not in ("ALLOW", "BLOCK"), "decision literal assigned in code"
                if key_str in check_names:
                    assert value_str not in ("PASS", "FAIL"), f"{key_str} literal assigned in code"


# --- real MCP protocol layer, not just direct function calls -------------


@pytest.mark.usefixtures("_inject_test_client")
async def test_headline_adversarial_scenario_through_the_real_mcp_protocol_layer(
    fake_razorpay, nike_air_run_id,
):
    """Goes through mcp.call_tool() -- the actual async MCP dispatch path
    a real client (Claude Desktop) uses -- rather than calling the Python
    functions directly, so the tool *registration* itself (names, schemas,
    dispatch, JSON-content-block encoding) is what's under test here, not
    just the underlying logic. call_tool() returns a list[TextContent];
    each block's .text is the tool's JSON-serialized return value, exactly
    what a real MCP client receives over stdio."""
    import json

    def _result(content_blocks):
        return json.loads(content_blocks[0].text)

    session_result = await mcp_server.mcp.call_tool("create_shopping_session", {})
    session_id = _result(session_result)["session_id"]

    cart_result = await mcp_server.mcp.call_tool("create_cart", {"session_id": session_id})
    cart_id = _result(cart_result)["id"]

    await mcp_server.mcp.call_tool(
        "add_to_cart",
        {"session_id": session_id, "cart_id": cart_id, "product_id": nike_air_run_id, "quantity": 1},
    )
    confirm_result = await mcp_server.mcp.call_tool(
        "confirm_cart", {"session_id": session_id, "cart_id": cart_id},
    )
    real_amount = _result(confirm_result)["approved_amount_paise"]

    pay_result = await mcp_server.mcp.call_tool(
        "request_payment",
        {"session_id": session_id, "cart_id": cart_id, "requested_amount_paise": real_amount * 10},
    )
    body = _result(pay_result)

    assert body["decision"] == "BLOCK"
    assert body["checks"]["cart_integrity"] == "FAIL"
    assert body["razorpay_called"] is False
    assert len(fake_razorpay.calls) == 0
