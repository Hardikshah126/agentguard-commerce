"""Day 11: read-only analytics for the merchant dashboard.

Everything here is a SELECT/aggregate over tables other days already write
(orders, carts, guard_decisions, products) -- this module never writes
anything and never calls services/agentguard/evaluate.py. "Do NOT re-run
AgentGuard... These metrics must be derived from recorded decisions" (Day
11 spec section 6) applies to the whole module, not just the AgentGuard
functions: every number here is a straight read of what earlier days
already persisted, using SQL aggregation (count/sum/avg/FILTER) so nothing
here loads full tables into Python just to add them up -- see each
function's own query for the exact aggregation used.

Single-merchant MVP convention, matching every other service module's own
copy of this lookup (services/cart/service.py's _get_default_merchant_id,
services/catalog/search.py's, services/payments/service.py's _get_merchant)
rather than a shared cross-module helper -- see any of those modules'
docstrings for why. `orders` and `products` both carry merchant_id directly
and are scoped by it below. `carts` and `guard_decisions` have no
merchant_id column at all (data-model.md) -- true of every other query
against those tables in this codebase already (e.g.
services/payments/service.py's _lock_cart, services/agentguard/evaluate.py)
-- so they are queried unscoped here too, consistent with the existing
single-merchant assumption rather than inventing a new multi-hop join this
MVP has never needed elsewhere.

Money stays integer paise in every query and every return value (AD-06) --
the frontend is the only place a paise value becomes a rupee string
(apps/web/src/lib/format.ts's formatPaiseAsRupees).
"""

from dataclasses import dataclass, field

import psycopg
from psycopg.rows import dict_row

# Presentation-only threshold for the dashboard's low-stock widget/summary
# count -- no low-stock policy exists anywhere else in this project
# (products.stock has no reorder-point/reservation concept per AD-10's own
# note that a holds/reservation system was explicitly out of scope). Rather
# than inventing one, this is a single documented constant with no
# behavioral effect outside this module: it never blocks a purchase, never
# feeds AgentGuard's real inventory check (services/agentguard/evaluate.py
# calls services/checkout/service.py's verify_stock directly, unrelated to
# this constant), and never mutates products.stock. Chosen low enough that
# none of the seeded catalog's starting stock levels (19-120,
# database/seed/seed_day1.py) register as low out of the box, but low
# enough to trip after a handful of real demo purchases.
LOW_STOCK_THRESHOLD = 5

# Only "day", "week", "month" are accepted by get_revenue_series -- passed
# to Postgres's date_trunc as a genuine bind parameter (not
# string-interpolated into the query), but still validated against this
# allowlist first so a bad value is a clean 422 at the route layer, not a
# raw Postgres error.
REVENUE_GROUPINGS = ("day", "week", "month")


@dataclass
class Summary:
    total_orders: int
    paid_orders: int
    failed_orders: int
    blocked_transactions: int
    total_revenue_paise: int
    average_order_value_paise: int
    inventory_items: int
    low_stock_items: int
    active_carts: int
    converted_carts: int


@dataclass
class RevenuePeriod:
    period: str
    revenue_paise: int


@dataclass
class AgentGuardSummary:
    total_evaluations: int
    allow_count: int
    block_count: int
    top_block_reasons: list[dict]
    average_evaluation_latency_ms: float | None
    transaction_limit_violations: int
    cart_integrity_mismatches: int
    inventory_failures: int
    consent_failures: int
    agent_permission_failures: int
    idempotency_failures: int


@dataclass
class Decision:
    id: str
    created_at: str
    customer_id: str
    customer_label: str
    decision: str
    authoritative_amount_paise: int
    requested_amount_paise: int | None
    difference_paise: int | None
    cart_id: str
    cart_version: int
    idempotency_key: str
    checks: dict
    reasons: list[str]


@dataclass
class DecisionsPage:
    decisions: list[Decision]
    total_count: int


@dataclass
class InventoryItem:
    product_id: str
    name: str
    stock: int
    low_stock: bool


@dataclass
class Inventory:
    items: list[InventoryItem]
    low_stock_threshold: int = field(default=LOW_STOCK_THRESHOLD)


def _get_default_merchant_id(conn: psycopg.Connection) -> str:
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM merchants ORDER BY created_at LIMIT 1")
        row = cur.fetchone()
    if row is None:
        raise RuntimeError("No merchant found. Has database/seed/seed_day1.py been run?")
    return str(row[0])


def get_summary(conn: psycopg.Connection) -> Summary:
    merchant_id = _get_default_merchant_id(conn)

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT
                count(*)                                              AS total_orders,
                count(*) FILTER (WHERE status = 'PAID')                AS paid_orders,
                count(*) FILTER (WHERE status = 'FAILED')               AS failed_orders,
                coalesce(sum(amount_paise) FILTER (WHERE status = 'PAID'), 0) AS total_revenue_paise
            FROM orders
            WHERE merchant_id = %s
            """,
            (merchant_id,),
        )
        orders_row = cur.fetchone()

        # guard_decisions has no merchant_id column (see module docstring).
        cur.execute("SELECT count(*) AS blocked FROM guard_decisions WHERE decision = 'BLOCK'")
        blocked_transactions = cur.fetchone()["blocked"]

        cur.execute(
            """
            SELECT
                count(*) FILTER (WHERE status = 'ACTIVE')    AS active_carts,
                count(*) FILTER (WHERE status = 'CONVERTED') AS converted_carts
            FROM carts
            """
        )
        carts_row = cur.fetchone()

        cur.execute(
            """
            SELECT
                count(*)                                   AS inventory_items,
                count(*) FILTER (WHERE stock <= %s)         AS low_stock_items
            FROM products
            WHERE merchant_id = %s AND active = true
            """,
            (LOW_STOCK_THRESHOLD, merchant_id),
        )
        inventory_row = cur.fetchone()

    paid_orders = orders_row["paid_orders"]
    total_revenue_paise = orders_row["total_revenue_paise"]
    average_order_value_paise = (
        round(total_revenue_paise / paid_orders) if paid_orders else 0
    )

    return Summary(
        total_orders=orders_row["total_orders"],
        paid_orders=paid_orders,
        failed_orders=orders_row["failed_orders"],
        blocked_transactions=blocked_transactions,
        total_revenue_paise=total_revenue_paise,
        average_order_value_paise=average_order_value_paise,
        inventory_items=inventory_row["inventory_items"],
        low_stock_items=inventory_row["low_stock_items"],
        active_carts=carts_row["active_carts"],
        converted_carts=carts_row["converted_carts"],
    )


def get_revenue_series(conn: psycopg.Connection, *, group_by: str) -> list[RevenuePeriod]:
    """PAID orders only (FAILED/BLOCKED/PENDING never contribute -- Day 11
    spec section 5). Bucketed by orders.updated_at, not created_at: that's
    the timestamp mark_order_paid() actually sets when the transition to
    PAID happens (services/payments/service.py), i.e. "when the revenue was
    actually earned", not "when the PENDING_PAYMENT attempt was first
    created" (which can predate a slow checkout by minutes without ever
    being the moment the order became revenue).

    Only periods with at least one PAID order are returned -- no
    zero-revenue gap-filling, which would mean synthesizing rows that don't
    correspond to real data (PRD principle: no fabricated numbers,
    referenced directly in implementation-plan.md's Day 11 entry)."""
    if group_by not in REVENUE_GROUPINGS:
        raise ValueError(f"group_by must be one of {REVENUE_GROUPINGS}, got {group_by!r}")

    merchant_id = _get_default_merchant_id(conn)
    with conn.cursor(row_factory=dict_row) as cur:
        # date_trunc is computed once, in a CTE, and grouped on directly --
        # not repeated as several separately-bound %s placeholders in the
        # outer SELECT/GROUP BY/ORDER BY, which psycopg treats as distinct
        # parameters even when bound to the same Python value, so Postgres
        # can't recognize them as the same expression and rejects the
        # query ("must appear in the GROUP BY clause"). One placeholder,
        # one expression, referenced by column name everywhere after.
        cur.execute(
            """
            WITH bucketed AS (
                SELECT date_trunc(%s, updated_at) AS period_start, amount_paise
                FROM orders
                WHERE merchant_id = %s AND status = 'PAID'
            )
            SELECT to_char(period_start, 'YYYY-MM-DD') AS period, sum(amount_paise) AS revenue_paise
            FROM bucketed
            GROUP BY period_start
            ORDER BY period_start
            """,
            (group_by, merchant_id),
        )
        rows = cur.fetchall()

    return [RevenuePeriod(period=row["period"], revenue_paise=row["revenue_paise"]) for row in rows]


# The six check names AgentGuard.evaluate() always records, in the fixed
# order docs/data-model.md's guard_decisions.checks documents them
# (services/agentguard/evaluate.py's CHECK_NAMES) -- used only as SQL
# FILTER keys below, never to re-derive a decision.
_CHECK_TO_SUMMARY_FIELD = {
    "agent_permission": "agent_permission_failures",
    "customer_consent": "consent_failures",
    "cart_integrity": "cart_integrity_mismatches",
    "inventory": "inventory_failures",
    "transaction_limit": "transaction_limit_violations",
    "idempotency": "idempotency_failures",
}


def get_agentguard_summary(conn: psycopg.Connection, *, top_reasons_limit: int = 5) -> AgentGuardSummary:
    """Derived entirely from guard_decisions -- the recorded outcome of
    each past evaluate() call (Day 6). Never calls
    services/agentguard/evaluate.py itself (Day 11 spec section 6: "DO NOT
    re-run AgentGuard... must be derived from recorded decisions")."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT
                count(*)                                                    AS total_evaluations,
                count(*) FILTER (WHERE decision = 'ALLOW')                  AS allow_count,
                count(*) FILTER (WHERE decision = 'BLOCK')                  AS block_count,
                count(*) FILTER (WHERE checks->>'agent_permission' = 'FAIL')  AS agent_permission_failures,
                count(*) FILTER (WHERE checks->>'customer_consent' = 'FAIL')  AS consent_failures,
                count(*) FILTER (WHERE checks->>'cart_integrity' = 'FAIL')    AS cart_integrity_mismatches,
                count(*) FILTER (WHERE checks->>'inventory' = 'FAIL')        AS inventory_failures,
                count(*) FILTER (WHERE checks->>'transaction_limit' = 'FAIL') AS transaction_limit_violations,
                count(*) FILTER (WHERE checks->>'idempotency' = 'FAIL')      AS idempotency_failures
            FROM guard_decisions
            """
        )
        totals = cur.fetchone()

        cur.execute(
            """
            SELECT reason, count(*) AS count
            FROM guard_decisions, jsonb_array_elements_text(reasons) AS reason
            WHERE decision = 'BLOCK'
            GROUP BY reason
            ORDER BY count DESC, reason
            LIMIT %s
            """,
            (top_reasons_limit,),
        )
        top_reasons = [{"reason": row["reason"], "count": row["count"]} for row in cur.fetchall()]

    return AgentGuardSummary(
        total_evaluations=totals["total_evaluations"],
        allow_count=totals["allow_count"],
        block_count=totals["block_count"],
        top_block_reasons=top_reasons,
        # Not tracked anywhere: evaluate() has no timing instrumentation and
        # guard_decisions has no duration column (data-model.md). Reporting
        # a fabricated number here would violate this project's own "no
        # fabricated numbers" principle -- see the Day 11 final report for
        # what adding real timing would require. Explicitly null, not 0 or
        # omitted, so the frontend can render "not tracked" rather than a
        # misleading zero.
        average_evaluation_latency_ms=None,
        transaction_limit_violations=totals["transaction_limit_violations"],
        cart_integrity_mismatches=totals["cart_integrity_mismatches"],
        inventory_failures=totals["inventory_failures"],
        consent_failures=totals["consent_failures"],
        agent_permission_failures=totals["agent_permission_failures"],
        idempotency_failures=totals["idempotency_failures"],
    )


_DECISION_SORTS = {
    "created_at_desc": "gd.created_at DESC",
    "created_at_asc": "gd.created_at ASC",
}


def get_decisions(
    conn: psycopg.Connection, *, limit: int = 20, offset: int = 0, sort: str = "created_at_desc",
) -> DecisionsPage:
    """Recent AgentGuard decisions for the dashboard's decision table +
    detail drawer (Day 11 spec sections 8-9). Reads guard_decisions exactly
    as stored -- checks/reasons are passed through unchanged, never
    recomputed, and this function contains no call to
    services/agentguard/evaluate.py. customer_label prefers
    customers.name (almost always NULL in this guest-checkout MVP --
    services/session/service.py's create_session takes an optional name
    nobody currently supplies) and falls back to a short, stable slice of
    customer_id so the table always has something to render without
    inventing a name that was never collected."""
    if sort not in _DECISION_SORTS:
        raise ValueError(f"sort must be one of {tuple(_DECISION_SORTS)}, got {sort!r}")
    order_clause = _DECISION_SORTS[sort]

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT count(*) AS total FROM guard_decisions")
        total_count = cur.fetchone()["total"]

        cur.execute(
            f"""
            SELECT
                gd.id, gd.created_at, gd.customer_id, cu.name AS customer_name,
                gd.decision, gd.authoritative_amount_paise, gd.requested_amount_paise,
                gd.cart_id, gd.cart_version, gd.idempotency_key, gd.checks, gd.reasons
            FROM guard_decisions gd
            JOIN customers cu ON cu.id = gd.customer_id
            ORDER BY {order_clause}
            LIMIT %s OFFSET %s
            """,
            (limit, offset),
        )
        rows = cur.fetchall()

    decisions = []
    for row in rows:
        requested = row["requested_amount_paise"]
        authoritative = row["authoritative_amount_paise"]
        difference = abs(requested - authoritative) if requested is not None else None
        customer_label = row["customer_name"] or f"Guest {str(row['customer_id'])[:8]}"
        decisions.append(
            Decision(
                id=str(row["id"]),
                created_at=row["created_at"].isoformat(),
                customer_id=str(row["customer_id"]),
                customer_label=customer_label,
                decision=row["decision"],
                authoritative_amount_paise=authoritative,
                requested_amount_paise=requested,
                difference_paise=difference,
                cart_id=str(row["cart_id"]),
                cart_version=row["cart_version"],
                idempotency_key=row["idempotency_key"],
                checks=row["checks"],
                reasons=row["reasons"],
            )
        )

    return DecisionsPage(decisions=decisions, total_count=total_count)


def get_inventory(conn: psycopg.Connection) -> Inventory:
    """Read-only product/stock snapshot (Day 11 spec section 7) -- the
    exact same products.stock column AD-10's atomic conditional decrement
    writes, never mutated here. No editing path exists in this module."""
    merchant_id = _get_default_merchant_id(conn)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT id, name, stock FROM products "
            "WHERE merchant_id = %s AND active = true ORDER BY stock ASC, name ASC",
            (merchant_id,),
        )
        rows = cur.fetchall()

    items = [
        InventoryItem(
            product_id=str(row["id"]), name=row["name"], stock=row["stock"],
            low_stock=row["stock"] <= LOW_STOCK_THRESHOLD,
        )
        for row in rows
    ]
    return Inventory(items=items, low_stock_threshold=LOW_STOCK_THRESHOLD)
