"""Shared helpers for the AgentGuard benchmark scripts.

These scripts exercise the REAL application code paths against the REAL
local Postgres:

    services/agentguard/evaluate.py    -> agentguard.evaluate()
    services/payments/service.py       -> payments_service.create_payment()
    services/security_lab/service.py   -> the 6 named scenarios

The only test double is the Razorpay `create_order` call -- replaced with a
counting fake, exactly as this repo's own test suite and its Security Lab
already do (services/payments/service.py's create_payment() takes
`create_order` as an injectable parameter for this purpose; the Security
Lab is a non-test caller that uses the same seam so a live demo does not
burn Razorpay Test Mode quota). Every ALLOW/BLOCK decision below is
whatever the real code returned -- never fabricated.

Nothing here calls mark_order_paid(), so no benchmark ever decrements
products.stock. Any script that does mutate `products` (price/stock)
restores it in a finally block.

Benchmark sessions are tagged with a customer name starting "BENCH:" so
benchmarks/cleanup.py can find and remove every row they created.
"""

from __future__ import annotations

import statistics
import time
import uuid
from dataclasses import dataclass, field

# Import the real application modules.
from apps.api.db import get_connection
from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.session.service import create_session

BENCH_TAG_PREFIX = "BENCH:"
DEFAULT_PRODUCT = "Adidas Runner"  # Rs 3,999 (399900 paise) -- the demo cart
MERCHANT_LIMIT_PAISE = 1_000_000  # seeded merchants.max_autonomous_amount_paise


class CountingFakeRazorpay:
    """Identical in behaviour to tests/adversarial/conftest.py's
    CountingFakeRazorpay and services/security_lab/service.py's
    _CountingFakeRazorpay: records how many times create_order was called
    and returns a unique fake order id, without touching the network."""

    def __init__(self) -> None:
        self.call_count = 0

    def create_order(self, *, amount_paise: int, currency: str, receipt: str) -> dict:
        self.call_count += 1
        return {
            "id": f"bench_fake_{self.call_count}_{uuid.uuid4().hex[:10]}",
            "amount": amount_paise,
            "currency": currency,
            "status": "created",
        }


def new_connection():
    return get_connection()


def make_confirmed_cart(
    conn,
    *,
    product_name: str = DEFAULT_PRODUCT,
    quantity: int = 1,
    label: str = "generic",
) -> dict:
    """A real session + real cart + real ACTIVE confirmation, built with
    the exact cart_service / checkout_service functions every other code
    path uses. Returns identifiers plus the authoritative total."""
    _, context = create_session(conn, name=f"{BENCH_TAG_PREFIX}{label}")
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = %s", (product_name,))
        row = cur.fetchone()
    if row is None:
        raise RuntimeError(f"seeded product {product_name!r} not found")
    product_id = str(row[0])

    cart = cart_service.create_cart(conn, context.id)
    cart = cart_service.add_item(
        conn, cart_id=cart["id"], session_id=context.id, product_id=product_id, quantity=quantity,
    )
    checkout_service.create_confirmation(conn, cart_id=cart["id"], session_id=context.id)
    return {
        "session_id": context.id,
        "customer_id": context.customer_id,
        "cart_id": cart["id"],
        "product_id": product_id,
        "total_paise": cart["total_paise"],
    }


def percentile(values: list[float], p: float) -> float:
    """Linear-interpolation percentile (p in [0, 100]); matches numpy's
    default. Pure stdlib so the benchmarks need no extra dependency."""
    if not values:
        return float("nan")
    if len(values) == 1:
        return values[0]
    ordered = sorted(values)
    rank = (p / 100) * (len(ordered) - 1)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    frac = rank - low
    return ordered[low] + (ordered[high] - ordered[low]) * frac


@dataclass
class LatencyStats:
    label: str
    unit: str
    samples: list[float] = field(default_factory=list)

    def summary(self) -> dict:
        s = self.samples
        if not s:
            return {"label": self.label, "unit": self.unit, "count": 0}
        return {
            "label": self.label,
            "unit": self.unit,
            "count": len(s),
            "min": min(s),
            "max": max(s),
            "mean": statistics.fmean(s),
            "median_p50": statistics.median(s),
            "p90": percentile(s, 90),
            "p95": percentile(s, 95),
            "p99": percentile(s, 99),
            "stdev": statistics.pstdev(s) if len(s) > 1 else 0.0,
        }


def time_call(fn, *args, **kwargs) -> tuple[float, object]:
    """Returns (elapsed_ms, return_value) using perf_counter."""
    start = time.perf_counter()
    result = fn(*args, **kwargs)
    elapsed_ms = (time.perf_counter() - start) * 1000
    return elapsed_ms, result


def cleanup_bench_rows(conn) -> dict:
    """Delete every row created by a BENCH:-tagged session, in FK-safe
    order. Returns counts deleted. Safe to run repeatedly."""
    counts: dict[str, int] = {}
    with conn.cursor() as cur:
        cur.execute(
            "SELECT s.id FROM sessions s JOIN customers c ON c.id = s.customer_id "
            "WHERE c.name LIKE %s",
            (BENCH_TAG_PREFIX + "%",),
        )
        session_ids = [r[0] for r in cur.fetchall()]

        cur.execute(
            "SELECT c.id FROM customers c WHERE c.name LIKE %s",
            (BENCH_TAG_PREFIX + "%",),
        )
        customer_ids = [r[0] for r in cur.fetchall()]

        if session_ids:
            cur.execute(
                "SELECT id FROM carts WHERE session_id = ANY(%s)", (session_ids,),
            )
            cart_ids = [r[0] for r in cur.fetchall()]
        else:
            cart_ids = []

        def _del(sql, params, key):
            cur.execute(sql, params)
            counts[key] = counts.get(key, 0) + cur.rowcount

        if cart_ids:
            _del("DELETE FROM orders WHERE cart_id = ANY(%s)", (cart_ids,), "orders")
            _del("DELETE FROM guard_decisions WHERE cart_id = ANY(%s)", (cart_ids,), "guard_decisions")
            _del("DELETE FROM customer_confirmations WHERE cart_id = ANY(%s)", (cart_ids,), "customer_confirmations")
            _del("DELETE FROM cart_items WHERE cart_id = ANY(%s)", (cart_ids,), "cart_items")
            _del("DELETE FROM carts WHERE id = ANY(%s)", (cart_ids,), "carts")
        if session_ids:
            _del("DELETE FROM audit_logs WHERE session_id = ANY(%s)", (session_ids,), "audit_logs")
            _del("DELETE FROM sessions WHERE id = ANY(%s)", (session_ids,), "sessions")
        if customer_ids:
            _del("DELETE FROM customers WHERE id = ANY(%s)", (customer_ids,), "customers")
    conn.commit()
    return counts


def snapshot_products(conn) -> dict:
    with conn.cursor() as cur:
        cur.execute("SELECT id, name, price_paise, stock FROM products")
        return {str(r[0]): {"name": r[1], "price_paise": r[2], "stock": r[3]} for r in cur.fetchall()}


def restore_products(conn, snapshot: dict) -> list[str]:
    """Restore price_paise/stock for any product that drifted from the
    snapshot. Returns a list of human-readable changes made."""
    changes = []
    with conn.cursor() as cur:
        for pid, before in snapshot.items():
            cur.execute("SELECT price_paise, stock FROM products WHERE id = %s", (pid,))
            row = cur.fetchone()
            if row is None:
                continue
            price_now, stock_now = row
            if price_now != before["price_paise"] or stock_now != before["stock"]:
                cur.execute(
                    "UPDATE products SET price_paise = %s, stock = %s WHERE id = %s",
                    (before["price_paise"], before["stock"], pid),
                )
                changes.append(
                    f"{before['name']}: price {price_now}->{before['price_paise']}, "
                    f"stock {stock_now}->{before['stock']}"
                )
    conn.commit()
    return changes
