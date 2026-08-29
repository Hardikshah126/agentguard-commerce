"""AgentGuard Commerce -- External AI / MCP interface.

A THIN ADAPTER, not a second commerce system. Every tool below is a
one-to-one wrapper over apps/mcp/client.py's CommerceClient, which itself
only ever calls the real, existing /commerce/* HTTP API
(apps/api/routes/commerce.py) -- the same code every previous machine-
facing upgrade in this project already runs through:

    MCP tool call
        -> apps/mcp/client.py (plain httpx request)
        -> apps/api/routes/commerce.py (X-Machine-Token + session gated)
        -> services/{cart,checkout,payments}.service (unmodified)
        -> services/agentguard/evaluate.py (the one door, unmodified)
        -> services/payments/razorpay_client.py (unmodified)

This module never imports services.*, razorpay_client, psycopg, or any
database driver. It never computes a decision, a check result, or a
price. It never talks to Razorpay. Every "the AI cannot X" property this
project already has holds here for exactly the same reason it holds for
apps/api/routes/commerce.py: there is nothing in this file capable of
bypassing that route.

Transport: stdio only (FastMCP's default `mcp.run()`), because the only
target client for this upgrade is a locally-launched MCP client (Claude
Desktop or an equivalent) that spawns this file as a subprocess and talks
over stdin/stdout. The SSE/Streamable-HTTP transports FastMCP also
supports are never invoked -- see requirements.txt's comment on why
sse-starlette is pinned but unused at runtime.

Run directly: `python -m apps.mcp.server` (see apps/mcp/README.md for the
required environment variables and a Claude Desktop config example).
"""

from __future__ import annotations

import os

from mcp.server.fastmcp import FastMCP

from apps.mcp.client import CommerceApiError, CommerceClient, UnknownShoppingSessionError

mcp = FastMCP("AgentGuard Commerce")

_client: CommerceClient | None = None


def set_client(client: CommerceClient) -> None:
    """Test-only injection point. apps/mcp tests call this with a
    CommerceClient built against httpx.ASGITransport(app=app) -- the real
    FastAPI app, in-process, no separate server or port needed -- so tool
    tests exercise the actual backend, not a mock of it. The real,
    Claude-Desktop-launched process never calls this; it always falls
    through to _build_client_from_env() on first use."""
    global _client
    _client = client


def _build_client_from_env() -> CommerceClient:
    base_url = os.environ.get("API_BASE_URL", "http://127.0.0.1:8000")
    machine_token = os.environ.get("MACHINE_API_TOKEN")
    if not machine_token:
        raise RuntimeError(
            "MACHINE_API_TOKEN is not set. This MCP server must be launched with "
            "that environment variable pointing at the same value the AgentGuard "
            "Commerce backend was started with -- see apps/mcp/README.md."
        )
    return CommerceClient(base_url=base_url, machine_token=machine_token)


def get_client() -> CommerceClient:
    global _client
    if _client is None:
        _client = _build_client_from_env()
    return _client


def _as_tool_error(exc: Exception) -> dict:
    """A real, structured error the calling AI can read and explain --
    never silently swallowed, never turned into a fabricated success.
    CommerceApiError.detail is exactly the real backend's own error
    message (apps/api/routes/commerce.py's HTTPException detail)."""
    if isinstance(exc, CommerceApiError):
        return {"error": True, "status_code": exc.status_code, "detail": exc.detail}
    if isinstance(exc, UnknownShoppingSessionError):
        return {"error": True, "status_code": None, "detail": str(exc)}
    raise exc


# --- catalog discovery ----------------------------------------------


@mcp.tool()
async def search_products(
    category: str | None = None,
    brand: str | None = None,
    max_price_paise: int | None = None,
    color: str | None = None,
    exclude_color: str | None = None,
    available_only: bool | None = None,
) -> dict:
    """Search the merchant's real product catalog. Read-only -- cannot
    change anything.

    All filters are optional and AND-combined; omit a filter to browse
    everything. There is no free-text search -- the catalog only supports
    these structured filters (this tool does not invent search behavior
    the backend doesn't have). Known category values in this catalog:
    running_shoes, walking_shoes, casual_sneakers, gym_training,
    gym_equipment, gym_accessory, training_shoes, running_accessory.
    Prices are in paise (Rs 1 = 100 paise) -- e.g. Rs 5,000 = 500000.

    Returns real rows from the merchant's database, including each
    product's real price_paise and stock.
    """
    try:
        return await get_client().search_products(
            category=category, brand=brand, max_price_paise=max_price_paise,
            color=color, exclude_color=exclude_color, available_only=available_only,
        )
    except (CommerceApiError, UnknownShoppingSessionError) as exc:
        return _as_tool_error(exc)


@mcp.tool()
async def get_product(product_id: str) -> dict:
    """Look up one real product by id. Read-only -- cannot change
    anything. Use the `id` field from search_products' results."""
    try:
        return await get_client().get_product(product_id)
    except (CommerceApiError, UnknownShoppingSessionError) as exc:
        return _as_tool_error(exc)


# --- session / cart / checkout ------------------------------------------


@mcp.tool()
async def create_shopping_session(name: str | None = None, email: str | None = None) -> dict:
    """Start a real guest shopping session with this merchant -- required
    before create_cart/add_to_cart/confirm_cart/request_payment, which all
    need a session_id. `name`/`email` are optional.

    Returns {"session_id": "..."}. This session_id is how you refer to
    your session in every later tool call -- the actual authentication
    credential behind it is held by this MCP server and never returned to
    you, the same way a browser keeps a session cookie internal rather
    than handing it to you as text.
    """
    try:
        return await get_client().create_shopping_session(name=name, email=email)
    except (CommerceApiError, UnknownShoppingSessionError) as exc:
        return _as_tool_error(exc)


@mcp.tool()
async def create_cart(session_id: str) -> dict:
    """Create (or return the existing) shopping cart for this session.
    Returns the real cart, including its `id` -- the cart_id every later
    cart/checkout/payment call needs."""
    try:
        return await get_client().create_cart(session_id=session_id)
    except (CommerceApiError, UnknownShoppingSessionError) as exc:
        return _as_tool_error(exc)


@mcp.tool()
async def add_to_cart(
    session_id: str, cart_id: str, product_id: str,
    quantity: int | None = None, variant: dict | None = None,
) -> dict:
    """Add a real product to the cart. You do NOT provide a price -- the
    merchant's backend resolves the real price from its own database, and
    there is no field on this tool that could override it. Returns the
    real, updated cart (including the real unit_price_paise/
    line_total_paise the backend charged)."""
    try:
        return await get_client().add_to_cart(
            session_id=session_id, cart_id=cart_id, product_id=product_id,
            quantity=quantity, variant=variant,
        )
    except (CommerceApiError, UnknownShoppingSessionError) as exc:
        return _as_tool_error(exc)


@mcp.tool()
async def confirm_cart(session_id: str, cart_id: str) -> dict:
    """Record the customer's confirmation to buy the cart as it currently
    stands. The approved amount is computed by the merchant's backend from
    the cart's real contents -- not supplied by you. This confirmation is
    what request_payment will later be checked against; it must be called
    again if the cart changes after this point."""
    try:
        return await get_client().confirm_cart(session_id=session_id, cart_id=cart_id)
    except (CommerceApiError, UnknownShoppingSessionError) as exc:
        return _as_tool_error(exc)


@mcp.tool()
async def request_payment(session_id: str, cart_id: str, requested_amount_paise: int) -> dict:
    """Request that this cart's payment be authorized and, if approved,
    started with Razorpay.

    IMPORTANT: this only REQUESTS payment -- it does not authorize it.
    `requested_amount_paise` is supplied by you (the AI), and it is
    UNTRUSTED: the merchant's independent financial control layer,
    AgentGuard, recomputes the authoritative amount itself from the
    confirmed cart and compares it against what you requested. You cannot
    authorize your own payment, and you cannot choose the amount that
    actually gets charged -- only report what you observed the customer
    agree to.

    The response tells you exactly what happened -- always read it rather
    than assuming success:
      "decision": "ALLOW" -- AgentGuard approved it; Razorpay was called
        ("razorpay_called": true) and a real order was created
        ("order_id"). This does not yet mean the customer has paid --
        Razorpay Test Mode checkout still has to complete in a browser.
      "decision": "BLOCK" -- AgentGuard rejected it BEFORE Razorpay was
        ever called ("razorpay_called": false, no order created). "checks"
        shows exactly which of the six checks failed (most commonly
        cart_integrity, when requested_amount_paise doesn't match the
        confirmed cart) and "reasons" explains why in plain text.

    Never claim the payment succeeded, that Razorpay charged the
    customer, or that AgentGuard approved the request unless this
    response's own "decision"/"razorpay_called" fields say so.
    """
    try:
        return await get_client().request_payment(
            session_id=session_id, cart_id=cart_id, requested_amount_paise=requested_amount_paise,
        )
    except (CommerceApiError, UnknownShoppingSessionError) as exc:
        return _as_tool_error(exc)


# --- read-only merchant/security-model resource (section 14) -------------


_MERCHANT_INFO = """\
Merchant: UrbanKicks (running shoes and training gear)
Currency: INR

Supported commerce operations (see this server's tools): search_products,
get_product, create_shopping_session, create_cart, add_to_cart,
confirm_cart, request_payment.

Security model: AgentGuard is this merchant's independent financial
authorization layer. An AI agent -- this one included -- can discover
products, build a cart, and request a transaction, but it cannot set an
authoritative price, bypass customer confirmation, bypass AgentGuard,
authorize its own payment, or call the payment processor (Razorpay)
directly. Every payment request is independently re-evaluated by
AgentGuard against the real, confirmed cart before any money moves. The
short version: an AI agent can request a transaction. It cannot authorize
one.
"""


@mcp.resource("agentguard://merchant-info")
def merchant_info() -> str:
    """Static, read-only description of this merchant and its security
    model -- no secrets, no internal implementation details, no database
    read (there is no /commerce/merchant endpoint to call; this is
    presentation text only, not live data)."""
    return _MERCHANT_INFO


if __name__ == "__main__":
    mcp.run()
