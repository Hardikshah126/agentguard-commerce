"""Catalog search and single-product retrieval.

Deterministic, structured-filter search only, per PRD section 30 and
docs/implementation-plan.md Day 2: "structured filtering + keyword search
... no LLM for catalog filtering, no RAG/vector search/embeddings." Every
query here is plain parameterized SQL against `products` -- the database is
the only source of truth for name, brand, price, stock, color, variants,
and attributes (see docs/architecture.md section 4: the AI's tools call
this, never the other way around, and nothing here accepts a caller-supplied
price).

Single-merchant MVP: there is exactly one seeded merchant (UrbanKicks, see
database/seed/seed_day1.py). Catalog endpoints don't take a merchant_id --
this module resolves the one merchant that exists. If/when multi-merchant
support is ever needed, that's a schema-and-API decision for later, not
something to half-build here (docs/data-model.md's non-goals apply).
"""

import psycopg
from psycopg.rows import dict_row


def _get_default_merchant_id(conn: psycopg.Connection) -> str:
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM merchants ORDER BY created_at LIMIT 1")
        row = cur.fetchone()
    if row is None:
        raise RuntimeError(
            "No merchant found. Has database/seed/seed_day1.py been run?"
        )
    return str(row[0])


def search_products(
    conn: psycopg.Connection,
    *,
    category: str | None = None,
    brand: str | None = None,
    max_price_paise: int | None = None,
    color: str | None = None,
    exclude_color: str | None = None,
    available_only: bool = False,
    use_case: str | None = None,
) -> list[dict]:
    """Structured catalog search.

    Every filter is optional and AND-combined. `color`/`exclude_color` match
    against the `color` field of any element in the product's `variants`
    JSONB array (there is no first-class `products.color` column -- color
    is variant-scoped per docs/data-model.md), using a case-insensitive
    substring match so a variant color like "White/Blue" matches a `color`
    filter of "white" or "blue". `use_case` matches `metadata->>'use_case'`
    (e.g. "daily_training", "road_running") -- added for Day 3's AI agent
    (services/agent/tools.py), which is the first caller that needs it; the
    Day 2 HTTP endpoint doesn't expose it as a query param yet.

    Results are always restricted to `active = true` products for the
    seeded merchant, and ordered deterministically (price ascending, then
    name) -- never AI-ranked; that's a later phase's recommend_products,
    not this function.
    """
    merchant_id = _get_default_merchant_id(conn)

    conditions = ["merchant_id = %(merchant_id)s", "active = true"]
    params: dict[str, object] = {"merchant_id": merchant_id}

    if category:
        conditions.append("category ILIKE %(category)s")
        params["category"] = category

    if brand:
        conditions.append("brand ILIKE %(brand)s")
        params["brand"] = brand

    if max_price_paise is not None:
        conditions.append("price_paise <= %(max_price_paise)s")
        params["max_price_paise"] = max_price_paise

    if color:
        conditions.append(
            "EXISTS (SELECT 1 FROM jsonb_array_elements(variants) AS v "
            "WHERE v->>'color' ILIKE %(color_like)s)"
        )
        params["color_like"] = f"%{color}%"

    if exclude_color:
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM jsonb_array_elements(variants) AS v "
            "WHERE v->>'color' ILIKE %(exclude_color_like)s)"
        )
        params["exclude_color_like"] = f"%{exclude_color}%"

    if use_case:
        conditions.append("metadata->>'use_case' ILIKE %(use_case)s")
        params["use_case"] = use_case

    if available_only:
        conditions.append("stock > 0")

    sql = f"""
        SELECT id, name, brand, description, category, price_paise, currency,
               stock, images, variants, metadata, active
        FROM products
        WHERE {' AND '.join(conditions)}
        ORDER BY price_paise ASC, name ASC
    """

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def get_product(conn: psycopg.Connection, product_id: str) -> dict | None:
    """Fetch one product by id, scoped to the seeded merchant.

    Returns the row regardless of `active` -- whether an inactive product
    should be treated as "not found" is a presentation-layer policy
    decision (see apps/api/routes/catalog.py), not this function's concern.
    Returns None if no such product exists at all.
    """
    merchant_id = _get_default_merchant_id(conn)

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT id, name, brand, description, category, price_paise,
                   currency, stock, images, variants, metadata, active
            FROM products
            WHERE id = %(id)s AND merchant_id = %(merchant_id)s
            """,
            {"id": product_id, "merchant_id": merchant_id},
        )
        return cur.fetchone()
