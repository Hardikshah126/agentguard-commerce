"""Deterministic cart operations: create_cart, get_cart, add_item,
remove_item, calculate_total.

Every price and stock value here comes from `products`, read live,
server-side -- never from a caller (AI tool argument or HTTP request body).
Ownership is checked in THIS layer, not just at the HTTP route, because the
AI tool execution path (services/agent/tools.py) calls these functions
directly, bypassing the HTTP layer entirely -- see
docs/architecture-decisions.md AD-09's "client-supplied session_id is never
trusted for authorization" applied to carts specifically.
"""

import logging
from dataclasses import dataclass

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

logger = logging.getLogger(__name__)


class CartNotFoundError(Exception):
    pass


class CartOwnershipError(Exception):
    pass


class ProductUnavailableError(Exception):
    pass


class InvalidQuantityError(Exception):
    pass


class InsufficientStockError(Exception):
    pass


class CartItemNotFoundError(Exception):
    pass


class CartNotMutableError(Exception):
    pass


def _get_default_merchant_id(conn: psycopg.Connection) -> str:
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM merchants ORDER BY created_at LIMIT 1")
        row = cur.fetchone()
    if row is None:
        raise RuntimeError("No merchant found. Has database/seed/seed_day1.py been run?")
    return str(row[0])


def _get_owned_cart_or_raise(
    conn: psycopg.Connection, cart_id: str, session_id: str, *, require_active: bool = False,
) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM carts WHERE id = %s", (cart_id,))
        cart = cur.fetchone()
    if cart is None:
        raise CartNotFoundError(f"no such cart: {cart_id}")
    if str(cart["session_id"]) != str(session_id):
        raise CartOwnershipError("this cart does not belong to the current session")
    # require_active=True is only for cart_items MUTATIONS (add_item/
    # remove_item), not reads (get_cart must still work on a LOCKED cart --
    # a customer can view a cart with a payment in flight). Day 6 is what
    # first makes carts.status ever become anything but ACTIVE
    # (apps/api/routes/payments.py locks a cart before evaluating it) --
    # without this check, that lock would be purely cosmetic, since
    # nothing would stop a concurrent add_to_cart from mutating the exact
    # cart AgentGuard is mid-evaluation on (data-model.md's stated purpose
    # for LOCKED: "prevents a concurrent mutation racing an in-progress
    # checkout attempt").
    if require_active and cart["status"] != "ACTIVE":
        raise CartNotMutableError(f"cart is not mutable (status={cart['status']})")
    return cart


def calculate_total(items: list[dict]) -> dict:
    """Pure and deterministic: sums each item's line_total_paise (itself
    always quantity * unit_price_paise, computed server-side -- see
    add_item). No discount/tax modeling exists yet (Day 4 scope); both
    columns exist per docs/data-model.md and are always 0 today."""
    subtotal_paise = sum(item["line_total_paise"] for item in items)
    return {
        "subtotal_paise": subtotal_paise,
        "discount_paise": 0,
        "tax_paise": 0,
        "total_paise": subtotal_paise,
    }


def get_authoritative_cart_total(conn: psycopg.Connection, cart_id: str) -> dict:
    """Recomputes the cart's total from LIVE products.price_paise -- not
    cart_items.unit_price_paise (a snapshot taken at add-to-cart time,
    which can go stale if a merchant changes a price afterward) and not
    the carts.total_paise cache (updated only on cart_items mutation, so
    it can also go stale the same way). This is "the same recompute logic
    AgentGuard will use" (docs/payment-flow.md step 5) -- Day 5's
    confirmation/checkout-initiation flow (services/checkout/service.py)
    and Day 6+'s AgentGuard cart-integrity check are both meant to call
    this one function, so there is exactly one place "authoritative
    amount" logic lives (AD-04)."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT ci.quantity, p.price_paise FROM cart_items ci "
            "JOIN products p ON p.id = ci.product_id WHERE ci.cart_id = %s",
            (cart_id,),
        )
        rows = cur.fetchall()
    subtotal_paise = sum(row["quantity"] * row["price_paise"] for row in rows)
    return {
        "subtotal_paise": subtotal_paise,
        "discount_paise": 0,
        "tax_paise": 0,
        "total_paise": subtotal_paise,
    }


def _bump_version(conn: psycopg.Connection, cart_id: str) -> None:
    """AD-05: unconditional on every cart_items mutation, no "material
    change" exception. Also supersedes any ACTIVE customer_confirmations
    row for this cart in the same breath -- a confirmation snapshotted
    against the pre-mutation cart_version must never remain usable once
    the version it was bound to no longer exists (Day 5:
    services/checkout/service.py reads exactly this table to decide
    whether a confirmation is still good). This is a plain UPDATE, not a
    call into services/checkout -- that module depends on this one
    (services/cart -> services/checkout would be circular), and
    "supersede outstanding confirmations for this cart" is simple enough
    SQL that it doesn't need its own cross-module function call."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE carts SET version = version + 1, updated_at = now() WHERE id = %s",
            (cart_id,),
        )
        cur.execute(
            "UPDATE customer_confirmations SET status = 'SUPERSEDED' "
            "WHERE cart_id = %s AND status = 'ACTIVE'",
            (cart_id,),
        )


def _recompute_and_save_totals(conn: psycopg.Connection, cart_id: str) -> None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT line_total_paise FROM cart_items WHERE cart_id = %s", (cart_id,)
        )
        items = cur.fetchall()
    totals = calculate_total(items)
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE carts
            SET subtotal_paise = %s, discount_paise = %s, tax_paise = %s,
                total_paise = %s, updated_at = now()
            WHERE id = %s
            """,
            (
                totals["subtotal_paise"], totals["discount_paise"],
                totals["tax_paise"], totals["total_paise"], cart_id,
            ),
        )


def _item_row_to_dict(row: dict) -> dict:
    return {
        "item_id": str(row["id"]),
        "product_id": str(row["product_id"]),
        "name": row["name"],
        "brand": row["brand"],
        "images": row["images"],
        "variant": row["variant"] or {},
        "quantity": row["quantity"],
        "unit_price_paise": row["unit_price_paise"],
        "line_total_paise": row["line_total_paise"],
        "attributes": row["metadata"],
    }


def get_upsell_candidates(
    conn: psycopg.Connection, cart_id: str, item_rows: list[dict] | None = None
) -> list[dict]:
    """Deterministic: reads each cart item's product.metadata.complements
    (populated at seed time -- database/seed/seed_day1.py) and resolves
    those ids to real, active products not already in the cart. The
    catalog data decides what complements what; nothing here or in
    services/agent lets the model invent a complement (see
    docs/architecture-decisions.md's tool-schema safety discipline)."""
    if item_rows is None:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT ci.product_id, p.metadata FROM cart_items ci "
                "JOIN products p ON p.id = ci.product_id WHERE ci.cart_id = %s",
                (cart_id,),
            )
            item_rows = cur.fetchall()

    in_cart_ids = {str(row["product_id"]) for row in item_rows}
    complement_ids: list[str] = []
    for row in item_rows:
        metadata = row.get("metadata") or {}
        for complement_id in metadata.get("complements", []):
            if complement_id not in in_cart_ids and complement_id not in complement_ids:
                complement_ids.append(complement_id)

    if not complement_ids:
        return []

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT id, name, brand, price_paise, images FROM products "
            "WHERE id = ANY(%s) AND active = true",
            (complement_ids,),
        )
        rows = cur.fetchall()

    candidates = [
        {
            "product_id": str(row["id"]),
            "name": row["name"],
            "brand": row["brand"],
            "price_paise": row["price_paise"],
            "images": row["images"],
        }
        for row in rows
    ]
    if candidates:
        logger.info(
            "upsell_shown cart_id=%s candidates=%s",
            cart_id, [c["product_id"] for c in candidates],
        )
    return candidates


def get_cart(conn: psycopg.Connection, cart_id: str, session_id: str) -> dict:
    cart = _get_owned_cart_or_raise(conn, cart_id, session_id)

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT ci.id, ci.product_id, ci.variant, ci.quantity,
                   ci.unit_price_paise, ci.line_total_paise,
                   p.name, p.brand, p.images, p.metadata
            FROM cart_items ci
            JOIN products p ON p.id = ci.product_id
            WHERE ci.cart_id = %s
            ORDER BY ci.id
            """,
            (cart_id,),
        )
        item_rows = cur.fetchall()

    return {
        "id": str(cart["id"]),
        "status": cart["status"],
        "version": cart["version"],
        "currency": cart["currency"],
        "subtotal_paise": cart["subtotal_paise"],
        "total_paise": cart["total_paise"],
        "items": [_item_row_to_dict(row) for row in item_rows],
        "upsell": get_upsell_candidates(conn, cart_id, item_rows),
    }


def _find_active_cart_id(conn: psycopg.Connection, session_id: str) -> str | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT id FROM carts WHERE session_id = %s AND status = 'ACTIVE' "
            "ORDER BY created_at DESC LIMIT 1",
            (session_id,),
        )
        existing = cur.fetchone()
    return str(existing["id"]) if existing is not None else None


def get_active_cart(conn: psycopg.Connection, session_id: str) -> dict | None:
    """Read-only: returns the session's active cart if one already exists,
    else None. Never creates one -- used where "show the cart if there is
    one" is wanted without the side effect of silently creating an empty
    cart just because this was called (apps/api/routes/agent.py uses this
    after every chat turn; a plain "hello" must not spawn a cart row)."""
    cart_id = _find_active_cart_id(conn, session_id)
    if cart_id is None:
        return None
    return get_cart(conn, cart_id, session_id)


def get_current_cart(conn: psycopg.Connection, session_id: str) -> dict | None:
    """Like get_active_cart, but also finds a LOCKED cart (a payment
    attempt currently in flight or already decided for it) -- not just
    ACTIVE. Read-only, never creates one. Day 6:
    services/payments/service.py needs this specifically so a duplicate/
    retried POST /payments/create request can still find the SAME cart
    after the original request already locked it; get_active_cart's
    ACTIVE-only filter would otherwise make a locked cart briefly
    invisible to its own duplicate requests."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT id FROM carts WHERE session_id = %s AND status IN ('ACTIVE', 'LOCKED') "
            "ORDER BY created_at DESC LIMIT 1",
            (session_id,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return get_cart(conn, str(row["id"]), session_id)


def create_cart(conn: psycopg.Connection, session_id: str) -> dict:
    """Get-or-create: returns the session's existing ACTIVE cart if one
    exists, else creates a new empty one. A session has at most one active
    cart in this MVP -- avoids orphaned duplicate carts, and lets
    add_to_cart (services/agent/tools.py) call this internally without
    the customer ever having to explicitly "start a cart" first."""
    existing_id = _find_active_cart_id(conn, session_id)
    if existing_id is not None:
        return get_cart(conn, existing_id, session_id)

    try:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "INSERT INTO carts (session_id, status) VALUES (%s, 'ACTIVE') RETURNING id",
                (session_id,),
            )
            new_cart_id = cur.fetchone()["id"]
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return get_cart(conn, new_cart_id, session_id)


def add_item(
    conn: psycopg.Connection,
    *,
    cart_id: str,
    session_id: str,
    product_id: str,
    variant: dict | None = None,
    quantity: int | None = None,
) -> dict:
    quantity = quantity if quantity is not None else 1
    if quantity <= 0:
        raise InvalidQuantityError("quantity must be a positive integer")

    # NULL and {} are NOT interchangeable under this table's
    # UNIQUE(cart_id, product_id, variant) constraint -- Postgres treats
    # every NULL as distinct, so two "no variant" adds of the same product
    # would silently create two rows instead of merging. Normalizing "no
    # variant" to {} here (never NULL) keeps upsert-by-ON-CONFLICT correct.
    variant_json = variant if variant else {}

    try:
        _get_owned_cart_or_raise(conn, cart_id, session_id, require_active=True)

        with conn.cursor() as cur:
            # FOR UPDATE: a consistent stock read for this transaction,
            # in case of a concurrent add against the same product.
            cur.execute(
                "SELECT price_paise, stock, active FROM products "
                "WHERE id = %s AND merchant_id = %s FOR UPDATE",
                (product_id, _get_default_merchant_id(conn)),
            )
            product_row = cur.fetchone()
        if product_row is None or not product_row[2]:
            raise ProductUnavailableError(f"product '{product_id}' is not available")
        price_paise, stock, _active = product_row

        with conn.cursor() as cur:
            cur.execute(
                "SELECT quantity FROM cart_items "
                "WHERE cart_id = %s AND product_id = %s AND variant = %s",
                (cart_id, product_id, Jsonb(variant_json)),
            )
            existing = cur.fetchone()
        existing_quantity = existing[0] if existing else 0
        new_quantity = existing_quantity + quantity

        if new_quantity > stock:
            raise InsufficientStockError(
                f"only {stock} in stock, cart would need {new_quantity}"
            )

        line_total = price_paise * new_quantity

        # Upsell acceptance signal: if the product being added is a listed
        # complement of something already in this cart, this call IS the
        # "accepted" event -- derivable from data already here, no
        # separate tracking table needed for Day 4 (see
        # get_upsell_candidates's docstring; real metrics persistence is
        # implementation-plan.md Day 11, out of scope today).
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT p.name, p.metadata FROM cart_items ci "
                "JOIN products p ON p.id = ci.product_id "
                "WHERE ci.cart_id = %s AND ci.product_id != %s",
                (cart_id, product_id),
            )
            other_items = cur.fetchall()
        for other in other_items:
            complements = (other["metadata"] or {}).get("complements", [])
            if str(product_id) in complements:
                logger.info(
                    "upsell_accepted cart_id=%s parent_product=%s accepted_product=%s "
                    "additional_value_paise=%s",
                    cart_id, other["name"], product_id, line_total,
                )
                break

        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO cart_items (cart_id, product_id, variant, quantity,
                                         unit_price_paise, line_total_paise)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (cart_id, product_id, variant)
                DO UPDATE SET quantity = EXCLUDED.quantity,
                              unit_price_paise = EXCLUDED.unit_price_paise,
                              line_total_paise = EXCLUDED.line_total_paise
                """,
                (cart_id, product_id, Jsonb(variant_json), new_quantity, price_paise, line_total),
            )

        _bump_version(conn, cart_id)
        _recompute_and_save_totals(conn, cart_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return get_cart(conn, cart_id, session_id)


def remove_item(
    conn: psycopg.Connection, *, cart_id: str, session_id: str, item_id: str
) -> dict:
    try:
        _get_owned_cart_or_raise(conn, cart_id, session_id, require_active=True)

        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM cart_items WHERE id = %s AND cart_id = %s",
                (item_id, cart_id),
            )
            deleted = cur.rowcount
        if deleted == 0:
            raise CartItemNotFoundError(f"no such item in this cart: {item_id}")

        _bump_version(conn, cart_id)
        _recompute_and_save_totals(conn, cart_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return get_cart(conn, cart_id, session_id)
