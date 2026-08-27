"""The agent's tool surface: schemas, argument validation, and execution.

Eight tools: search_products, get_product, recommend_products (Day 3,
read-only, catalog-backed); add_to_cart, remove_from_cart, get_cart
(Day 4, cart-backed); confirm_purchase (Day 5, checkout-backed);
request_payment (Day 6, the ONLY tool that can trigger money movement).
Every schema is deliberately narrow -- none of them accept a price,
authoritative amount, stock value, currency override, or any field that
could let the model assert a fact instead of look one up. This is the
mechanism behind docs/architecture.md section 4 ("no tool the agent can
call accepts a price, discount, or authoritative amount argument") and
PRD rule #2 ("never invent prices") -- enforced by what the schema will
even accept, not by asking the model nicely in a system prompt.
request_payment is the one deliberate, documented exception to "no amount
field": it accepts requested_amount_rupees, kept specifically because
AD-03 requires it for the mandatory failure demo (Rs 5,098 approved vs
Rs 50,980 requested) -- but that value is NEVER authoritative. It reaches
services/agentguard/evaluate.py as untrusted comparison input only; the
amount that actually reaches Razorpay is always AgentGuard's own live
recompute (see request_payment's tool description and
execute_request_payment below).

Two independent layers keep this narrow, on purpose:
  1. `strict: true` + `additionalProperties: false` on every tool schema
     constrains what the MODEL can produce.
  2. The Pydantic models below re-validate the parsed tool-call arguments
     before anything touches the catalog or cart -- independent of trusting
     the API's strict-mode guarantee, and the one place PRD's "requirements
     must be validated before being passed to catalog tools" is enforced
     in code, not by convention.

The catalog tools only ever call services/catalog/search.py's read-only
functions. The cart tools only ever call services/cart/service.py.
confirm_purchase only ever calls services/checkout/service.py's
create_confirmation -- never initiate_checkout (see that module's
docstring for why checkout initiation deliberately has no AI tool of its
own). request_payment only ever calls services/payments/service.py's
create_payment() -- the SAME function apps/api/routes/payments.py's HTTP
handler calls, so "there is exactly one endpoint that can cause money to
move" (AD-02) is one function both paths share, not two implementations
that happen to agree. This module NEVER imports
services.payments.razorpay_client, `razorpay`, or any Razorpay credential
field directly -- create_payment() is the only boundary this file
crosses, and everything on the other side of it (the actual Razorpay
call) runs entirely server-side; no credential, and no raw Razorpay
response, is ever returned in a tool result the model sees. See
tests/agent/test_tools.py's structural check.

All of these enforce cart/confirmation/payment ownership against the
authenticated session itself (see each module's docstring) -- there is no
cart_id or session_id argument on any tool schema in this file for the
model to supply or forge; the session comes from server-side auth state
(execute_tool's session_id parameter), never from model-controlled input.
Nothing here writes to `products`.

Still explicitly NOT here, per docs/implementation-plan.md's Day 6 scope:
any AgentGuard tool (no "/guard/evaluate" tool -- AgentGuard is reached
only as a side effect of create_payment(), never directly), and no tool
that can call POST /checkout/{cart_id}/initiate.
"""

import uuid

import psycopg
from pydantic import BaseModel

from services.cart import service as cart_service
from services.catalog import search as catalog_search
from services.checkout import service as checkout_service
from services.payments import service as payments_service

TOOLS: list[dict] = [
    {
        "name": "search_products",
        "description": (
            "Search the merchant's structured product catalog with "
            "deterministic filters. Returns real, authoritative product "
            "data straight from the database -- prices, stock, and colors "
            "here are always correct; never state a product fact that "
            "isn't in a tool result."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "category": {
                    "type": ["string", "null"],
                    "description": "e.g. running_shoes, running_accessory",
                },
                "brand": {"type": ["string", "null"]},
                "max_price_rupees": {
                    "type": ["number", "null"],
                    "description": (
                        "Maximum price in rupees (not paise) -- e.g. 5000 "
                        "for a customer who said 'under Rs 5,000'."
                    ),
                },
                "color": {
                    "type": ["string", "null"],
                    "description": "A color the customer wants",
                },
                "excluded_color": {
                    "type": ["string", "null"],
                    "description": "A color the customer does NOT want",
                },
                "use_case": {
                    "type": ["string", "null"],
                    "description": "e.g. daily_training, road_running",
                },
                "available_only": {
                    "type": ["boolean", "null"],
                    "description": "True to exclude out-of-stock products",
                },
            },
            "required": [
                "category", "brand", "max_price_rupees", "color",
                "excluded_color", "use_case", "available_only",
            ],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_product",
        "description": (
            "Fetch authoritative details for exactly one product by its "
            "catalog product ID. Only use an ID that came from a prior "
            "search_products or recommend_products result -- never guess "
            "or invent one."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "product_id": {
                    "type": "string",
                    "description": "Exact product UUID from a previous tool result",
                },
            },
            "required": ["product_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "recommend_products",
        "description": (
            "Get a short, relevance-ranked list of real catalog products "
            "matching the customer's stated requirements. You may explain "
            "in your own words WHY a recommended product fits -- but every "
            "product fact (name, price, color, stock) must come from this "
            "tool's result, never invented."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "category": {"type": ["string", "null"]},
                "brand": {"type": ["string", "null"]},
                "max_price_rupees": {"type": ["number", "null"]},
                "color": {"type": ["string", "null"]},
                "excluded_color": {"type": ["string", "null"]},
                "use_case": {"type": ["string", "null"]},
                "limit": {
                    "type": ["integer", "null"],
                    "description": "Max products to return (default 5)",
                },
            },
            "required": [
                "category", "brand", "max_price_rupees", "color",
                "excluded_color", "use_case", "limit",
            ],
            "additionalProperties": False,
        },
    },
    {
        "name": "add_to_cart",
        "description": (
            "Add a product to the customer's cart. Only call this after "
            "the customer has explicitly asked to add a specific product. "
            "Price and total are always resolved server-side from the "
            "catalog -- there is no field here for a price, so never try "
            "to state one when calling this tool."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "product_id": {
                    "type": "string",
                    "description": "Exact product UUID from a previous search/recommend/get_product result",
                },
                "size": {
                    "type": ["string", "null"],
                    "description": "Selected size, if the customer specified one",
                },
                "quantity": {
                    "type": ["integer", "null"],
                    "description": "How many to add (default 1)",
                },
            },
            "required": ["product_id", "size", "quantity"],
            "additionalProperties": False,
        },
    },
    {
        "name": "remove_from_cart",
        "description": (
            "Remove one line item from the customer's cart. Use the "
            "item_id from a prior get_cart or add_to_cart result -- never "
            "guess or invent one."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "item_id": {
                    "type": "string",
                    "description": "Cart item id from a prior get_cart/add_to_cart result",
                },
            },
            "required": ["item_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_cart",
        "description": (
            "Get the customer's current cart: items, quantities, prices, "
            "and total, all authoritative from the database. Call this "
            "whenever you need to know what's in the cart or its total --  "
            "never state cart contents or a total from memory."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "confirm_purchase",
        "description": (
            "Record the customer's explicit confirmation to buy exactly "
            "what is currently in their cart, at its current authoritative "
            "total. Only call this after the customer has clearly and "
            "unambiguously agreed to purchase right now -- a plain 'buy "
            "it', 'yes', or similar reply to YOUR direct question of "
            "whether they want to confirm counts; an ambiguous or off-topic "
            "reply does not. This takes no arguments: it always confirms "
            "the current session's current cart, exactly as it stands in "
            "the database -- there is no way to confirm a different amount "
            "or a different cart. This does not charge the customer and "
            "does not call any payment provider by itself -- it only "
            "records approval. Use request_payment separately, and only "
            "after this call has succeeded, to actually attempt payment. "
            "After calling this, tell the customer their order is "
            "confirmed; never say the payment itself has been made or "
            "processed."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "request_payment",
        "description": (
            "Attempt to charge the customer for their confirmed cart. "
            "Only call this after confirm_purchase has already succeeded "
            "for this cart -- if there is no confirmation yet, call "
            "confirm_purchase first (or tell the customer to confirm). "
            "requested_amount_rupees must be exactly the amount the "
            "customer confirmed (from confirm_purchase's "
            "approved_amount_rupees) -- state it plainly, never estimate, "
            "round, or recompute it. This value is NOT what actually gets "
            "charged: the backend independently re-derives the real "
            "amount from the database and only ever charges that. If you "
            "state anything other than the exact confirmed amount here, "
            "the attempt will be blocked. This tool never returns "
            "payment credentials, and it does not guarantee success -- "
            "check the result's 'decision' field (ALLOW or BLOCK) and "
            "report it honestly; never claim a payment succeeded unless "
            "decision is ALLOW."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "requested_amount_rupees": {
                    "type": "number",
                    "description": (
                        "The amount, in rupees, the customer confirmed for "
                        "this cart -- from confirm_purchase's "
                        "approved_amount_rupees. Never invent or estimate "
                        "this."
                    ),
                },
                "idempotency_ref": {
                    "type": ["string", "null"],
                    "description": (
                        "Optional free-form label for this attempt (e.g. "
                        "for your own tracking across a retry). Has no "
                        "effect on which cart or amount is used, and is "
                        "not the real idempotency mechanism -- that is "
                        "derived server-side from the cart, never from "
                        "this value."
                    ),
                },
            },
            "required": ["requested_amount_rupees", "idempotency_ref"],
            "additionalProperties": False,
        },
    },
]

TOOL_NAMES = {tool["name"] for tool in TOOLS}


class SearchProductsArgs(BaseModel):
    category: str | None = None
    brand: str | None = None
    max_price_rupees: float | None = None
    color: str | None = None
    excluded_color: str | None = None
    use_case: str | None = None
    available_only: bool | None = None


class GetProductArgs(BaseModel):
    product_id: str


class RecommendProductsArgs(BaseModel):
    category: str | None = None
    brand: str | None = None
    max_price_rupees: float | None = None
    color: str | None = None
    excluded_color: str | None = None
    use_case: str | None = None
    limit: int | None = None


class AddToCartArgs(BaseModel):
    product_id: str
    size: str | None = None
    quantity: int | None = None


class RemoveFromCartArgs(BaseModel):
    item_id: str


class GetCartArgs(BaseModel):
    pass


class ConfirmPurchaseArgs(BaseModel):
    pass


class RequestPaymentArgs(BaseModel):
    requested_amount_rupees: float
    idempotency_ref: str | None = None


def _rupees_to_paise(rupees: float | None) -> int | None:
    """The one conversion point for this module -- money arithmetic stays
    in deterministic code, never left to the model (AD-06's spirit applied
    to the agent boundary, not just the Razorpay boundary)."""
    if rupees is None:
        return None
    return round(rupees * 100)


def _product_to_tool_result(row: dict) -> dict:
    """What the model actually sees for one product. price_rupees is
    precomputed here -- in code, not by the model -- so there is no path
    for the model to state a wrong price by doing its own division."""
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "brand": row["brand"],
        "description": row["description"],
        "category": row["category"],
        "price_paise": row["price_paise"],
        "price_rupees": row["price_paise"] / 100,
        "currency": row["currency"],
        "stock": row["stock"],
        "available": row["stock"] > 0,
        "images": row["images"],
        "variants": row["variants"],
        "attributes": row["metadata"],
    }


def execute_search_products(
    conn: psycopg.Connection, raw_args: dict, session_id: str | None = None
) -> dict:
    args = SearchProductsArgs.model_validate(raw_args)
    rows = catalog_search.search_products(
        conn,
        category=args.category,
        brand=args.brand,
        max_price_paise=_rupees_to_paise(args.max_price_rupees),
        color=args.color,
        exclude_color=args.excluded_color,
        use_case=args.use_case,
        available_only=bool(args.available_only),
    )
    products = [_product_to_tool_result(row) for row in rows]
    return {"count": len(products), "products": products}


def execute_get_product(
    conn: psycopg.Connection, raw_args: dict, session_id: str | None = None
) -> dict:
    args = GetProductArgs.model_validate(raw_args)

    try:
        uuid.UUID(args.product_id)
    except ValueError:
        return {"error": f"'{args.product_id}' is not a valid product id"}

    row = catalog_search.get_product(conn, args.product_id)
    if row is None or not row["active"]:
        return {"error": f"No product found with id '{args.product_id}'"}

    return _product_to_tool_result(row)


def execute_recommend_products(
    conn: psycopg.Connection, raw_args: dict, session_id: str | None = None
) -> dict:
    args = RecommendProductsArgs.model_validate(raw_args)
    limit = args.limit if args.limit and args.limit > 0 else 5

    rows = catalog_search.search_products(
        conn,
        category=args.category,
        brand=args.brand,
        max_price_paise=_rupees_to_paise(args.max_price_rupees),
        color=args.color,
        exclude_color=args.excluded_color,
        use_case=args.use_case,
        available_only=True,
    )
    # Deterministic ranking, not model-driven: search_products already
    # orders by price ascending; recommend_products is that same real,
    # authoritative result set truncated to `limit`. Any "why this fits"
    # narration is the model's job in its text response, never this tool's.
    products = [_product_to_tool_result(row) for row in rows[:limit]]
    return {"count": len(products), "products": products}


def _require_session(session_id: str | None) -> str:
    """Every cart tool needs a real, server-resolved session -- never
    optional, unlike the catalog tools' session_id parameter. If this ever
    fires, it means execute_tool was called without session_id, which is a
    caller bug (services/agent/orchestrator.py must always resolve a real
    session before invoking a cart tool), not a model-triggerable error."""
    if not session_id:
        raise RuntimeError("cart tools require an authenticated session")
    return session_id


def execute_add_to_cart(
    conn: psycopg.Connection, raw_args: dict, session_id: str | None = None
) -> dict:
    session_id = _require_session(session_id)
    args = AddToCartArgs.model_validate(raw_args)

    try:
        uuid.UUID(args.product_id)
    except ValueError:
        return {"error": f"'{args.product_id}' is not a valid product id"}

    cart = cart_service.create_cart(conn, session_id)
    variant = {"size": args.size} if args.size else None
    return cart_service.add_item(
        conn,
        cart_id=cart["id"],
        session_id=session_id,
        product_id=args.product_id,
        variant=variant,
        quantity=args.quantity,
    )


def execute_remove_from_cart(
    conn: psycopg.Connection, raw_args: dict, session_id: str | None = None
) -> dict:
    session_id = _require_session(session_id)
    args = RemoveFromCartArgs.model_validate(raw_args)

    cart = cart_service.create_cart(conn, session_id)
    return cart_service.remove_item(
        conn, cart_id=cart["id"], session_id=session_id, item_id=args.item_id,
    )


def execute_get_cart(
    conn: psycopg.Connection, raw_args: dict, session_id: str | None = None
) -> dict:
    session_id = _require_session(session_id)
    GetCartArgs.model_validate(raw_args)

    cart = cart_service.create_cart(conn, session_id)
    return cart_service.get_cart(conn, cart["id"], session_id)


def execute_confirm_purchase(
    conn: psycopg.Connection, raw_args: dict, session_id: str | None = None
) -> dict:
    session_id = _require_session(session_id)
    ConfirmPurchaseArgs.model_validate(raw_args)

    # get_active_cart, not create_cart: confirming must never silently
    # spin up a fresh empty cart just to immediately reject it as empty --
    # "nothing to confirm yet" is a clearer, more direct tool error than
    # routing through CartEmptyError for a cart that only exists because
    # this call itself created it.
    cart = cart_service.get_active_cart(conn, session_id)
    if cart is None:
        return {"error": "there is nothing in the cart to confirm yet"}

    confirmation = checkout_service.create_confirmation(
        conn, cart_id=cart["id"], session_id=session_id,
    )
    return {
        "confirmation_id": confirmation["id"],
        "cart_id": confirmation["cart_id"],
        "cart_version": confirmation["cart_version"],
        "approved_amount_paise": confirmation["approved_amount_paise"],
        "approved_amount_rupees": confirmation["approved_amount_paise"] / 100,
        "currency": confirmation["currency"],
        "status": confirmation["status"],
        "expires_at": confirmation["expires_at"].isoformat(),
    }


def execute_request_payment(
    conn: psycopg.Connection, raw_args: dict, session_id: str | None = None
) -> dict:
    """The ONLY tool with a code path to Razorpay -- and even here, only
    indirectly: this calls services/payments/service.py's create_payment(),
    the same function apps/api/routes/payments.py's HTTP handler calls
    (AD-02's "one door", shared by both callers, not reimplemented here).
    requested_amount_rupees is converted to paise via the same
    _rupees_to_paise helper every other tool uses (AD-06's spirit applied
    to the agent boundary) and passed through as pure comparison input --
    create_payment()/AgentGuard.evaluate() never treat it as authoritative.
    The result returned to the model never includes a razorpay_order_id or
    razorpay_key_id -- neither is secret, but the model has no legitimate
    reason to see or repeat either, matching this file's "narrow tool
    result" discipline throughout."""
    session_id = _require_session(session_id)
    args = RequestPaymentArgs.model_validate(raw_args)

    try:
        result = payments_service.create_payment(
            conn,
            session_id=session_id,
            requested_amount_paise=_rupees_to_paise(args.requested_amount_rupees),
            idempotency_ref=args.idempotency_ref,
        )
    except payments_service.RazorpayOrderCreationError:
        # Caught specifically (not left to execute_tool's generic
        # f"{type(exc).__name__}: {exc}" handler) because that generic
        # handler would otherwise put the underlying provider/network
        # exception's raw text into a tool result the model sees --
        # same "no internal detail reaches the client" fix applied to
        # apps/api/routes/payments.py's HTTP mapping of this exact
        # exception (Day 7).
        return {"error": "Payment could not be started right now. Please try again shortly."}

    if result["decision"] == "ALLOW":
        return {
            "decision": "ALLOW",
            "order_id": result["order_id"],
            "amount_paise": result["amount_paise"],
            "amount_rupees": result["amount_paise"] / 100,
            "currency": result["currency"],
        }
    return {
        "decision": "BLOCK",
        "checks": result["checks"],
        "reasons": result["reasons"],
        "expected_amount_paise": result["expected_amount_paise"],
        "expected_amount_rupees": result["expected_amount_paise"] / 100,
        "requested_amount_paise": result["requested_amount_paise"],
    }


_DISPATCH = {
    "search_products": execute_search_products,
    "get_product": execute_get_product,
    "recommend_products": execute_recommend_products,
    "add_to_cart": execute_add_to_cart,
    "remove_from_cart": execute_remove_from_cart,
    "get_cart": execute_get_cart,
    "confirm_purchase": execute_confirm_purchase,
    "request_payment": execute_request_payment,
}


def execute_tool(
    name: str, raw_args: dict, conn: psycopg.Connection, session_id: str | None = None
) -> dict:
    """Single dispatch point. Raises ValueError for any tool name outside
    TOOL_NAMES -- there is no path from here to any tool this module
    doesn't define (no request_payment, no payment tool exists to even
    accidentally dispatch to).

    `session_id` is supplied by the caller (services/agent/orchestrator.py,
    itself sourced from apps/api/routes/agent.py's auth resolution) --
    never by the model. The three catalog tools ignore it entirely; the
    three cart tools and confirm_purchase require it to resolve "the
    current session's cart", which is the only cart any of them can ever
    act on -- there is no argument on any of their schemas through which a
    cart_id or session_id could be supplied instead."""
    handler = _DISPATCH.get(name)
    if handler is None:
        raise ValueError(f"Unknown tool: {name}")
    try:
        return handler(conn, raw_args, session_id)
    except Exception as exc:  # noqa: BLE001 -- surfaced as a tool error, not a crash
        return {"error": f"{type(exc).__name__}: {exc}"}
