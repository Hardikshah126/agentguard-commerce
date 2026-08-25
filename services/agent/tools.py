"""The agent's tool surface: schemas, argument validation, and execution.

Three tools only, per docs/implementation-plan.md Day 3: search_products,
get_product, recommend_products. Every schema is deliberately narrow --
none of them accept a price, amount, stock value, currency override, or any
field that could let the model assert a fact instead of look one up. This
is the mechanism behind docs/architecture.md section 4 ("no tool the agent
can call accepts a price, discount, or authoritative amount argument") and
PRD rule #2 ("never invent prices") -- enforced by what the schema will
even accept, not by asking the model nicely in a system prompt.

Two independent layers keep this narrow, on purpose:
  1. `strict: true` + `additionalProperties: false` on every tool schema
     constrains what the MODEL can produce.
  2. The Pydantic models below re-validate the parsed tool-call arguments
     before anything touches the catalog -- independent of trusting the
     API's strict-mode guarantee, and the one place PRD's "requirements
     must be validated before being passed to catalog tools" is enforced
     in code, not by convention.

Every execute_* function only ever calls services/catalog/search.py's
read-only functions. Nothing here writes to `products`, and nothing here
imports anything from services/payments or the Razorpay client.
"""

import uuid

import psycopg
from pydantic import BaseModel

from services.catalog import search as catalog_search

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


def execute_search_products(conn: psycopg.Connection, raw_args: dict) -> dict:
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


def execute_get_product(conn: psycopg.Connection, raw_args: dict) -> dict:
    args = GetProductArgs.model_validate(raw_args)

    try:
        uuid.UUID(args.product_id)
    except ValueError:
        return {"error": f"'{args.product_id}' is not a valid product id"}

    row = catalog_search.get_product(conn, args.product_id)
    if row is None or not row["active"]:
        return {"error": f"No product found with id '{args.product_id}'"}

    return _product_to_tool_result(row)


def execute_recommend_products(conn: psycopg.Connection, raw_args: dict) -> dict:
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


_DISPATCH = {
    "search_products": execute_search_products,
    "get_product": execute_get_product,
    "recommend_products": execute_recommend_products,
}


def execute_tool(name: str, raw_args: dict, conn: psycopg.Connection) -> dict:
    """Single dispatch point. Raises ValueError for any tool name outside
    TOOL_NAMES -- there is no path from here to any tool this module
    doesn't define (no add_to_cart, no checkout, no payment tool exists to
    even accidentally dispatch to)."""
    handler = _DISPATCH.get(name)
    if handler is None:
        raise ValueError(f"Unknown tool: {name}")
    try:
        return handler(conn, raw_args)
    except Exception as exc:  # noqa: BLE001 -- surfaced as a tool error, not a crash
        return {"error": f"{type(exc).__name__}: {exc}"}
