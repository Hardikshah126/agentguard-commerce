"""BENCHMARK 4 -- Concurrency / race condition.

Mechanism under test (from services/payments/service.py + evaluate.py):
  1. _lock_cart(): atomic conditional UPDATE
       UPDATE carts SET status='LOCKED' WHERE id=%s AND status='ACTIVE'
     rowcount==0 -> CartLockConflictError. Only ONE concurrent request can
     flip ACTIVE->LOCKED.
  2. guard_decisions.idempotency_key UNIQUE constraint (AD-07): evaluate()
     INSERTs key "checkout:{cart_id}:{cart_version}"; a racing loser hits
     UniqueViolation, rolls back, and returns the winner's stored row.
  3. On ALLOW, the winner creates exactly one orders row (looked up by
     guard_decision_id for true duplicates so no second Razorpay call).

Test: fire N genuinely concurrent create_payment() calls (N threads, N
separate psycopg connections, released together off a threading.Barrier)
against the SAME freshly-confirmed cart. Repeat at N = 2, 5, 10, 25, 50,
several iterations each with a brand-new cart.

Invariant checked after every iteration:
    exactly 1 orders row for the cart
    exactly 1 guard_decisions row, decision = ALLOW
    exactly 1 Razorpay create_order call (shared counting fake)
    cart status = LOCKED
    every thread returned either ALLOW-for-the-one-order or a clean
      CartLockConflictError -- never a second order, never a BLOCK,
      never an unhandled DB error

Usage:  python -m benchmarks.bench_concurrency [iterations_per_level]
Default iterations_per_level = 10.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from benchmarks._bench_lib import (
    CountingFakeRazorpay,
    cleanup_bench_rows,
    make_confirmed_cart,
    new_connection,
    restore_products,
    snapshot_products,
)
from apps.api.db import get_connection
from services.payments import service as payments_service

RESULTS_DIR = Path(__file__).resolve().parent / "results"
LEVELS = [2, 5, 10, 25, 50]


def _run_one_iteration(cart: dict, n: int) -> dict:
    """n concurrent create_payment() calls against `cart`. Returns a dict
    of raw counts for this single iteration."""
    razorpay = CountingFakeRazorpay()
    barrier = threading.Barrier(n)
    results: list[tuple[str, object]] = []
    lock = threading.Lock()
    conns = [get_connection() for _ in range(n)]

    def worker(i: int) -> None:
        conn = conns[i]
        try:
            barrier.wait()
            r = payments_service.create_payment(
                conn,
                session_id=cart["session_id"],
                requested_amount_paise=cart["total_paise"],
                create_order=razorpay.create_order,
            )
            with lock:
                results.append(("OK", r))
        except Exception as exc:  # noqa: BLE001 -- captured for analysis, not swallowed
            with lock:
                results.append((type(exc).__name__, str(exc)))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for c in conns:
        c.close()

    # --- post-state, read on a fresh connection ---
    verify = get_connection()
    try:
        with verify.cursor() as cur:
            cur.execute("SELECT id FROM orders WHERE cart_id = %s", (cart["cart_id"],))
            order_ids = [str(r[0]) for r in cur.fetchall()]
            cur.execute(
                "SELECT decision, count(*) FROM guard_decisions WHERE cart_id = %s GROUP BY decision",
                (cart["cart_id"],),
            )
            gd = {row[0]: row[1] for row in cur.fetchall()}
            cur.execute("SELECT status FROM carts WHERE id = %s", (cart["cart_id"],))
            cart_status = cur.fetchone()[0]
    finally:
        verify.close()

    ok_results = [r for status, r in results if status == "OK"]
    allow_results = [r for r in ok_results if r["decision"] == "ALLOW"]
    block_results = [r for r in ok_results if r["decision"] == "BLOCK"]

    # Loser outcomes that are SAFE by design -- the cart genuinely was not
    # available to this thread. CartLockConflictError is the direct
    # ACTIVE->LOCKED race loss; CartNotReadyError is the same loss observed
    # one step earlier, at checkout_service.initiate_checkout()'s own
    # require_active gate (the create_payment() worker read the cart as
    # ACTIVE, another thread locked it before this worker's
    # initiate_checkout re-read it); RazorpayOrderCreationError with the
    # "already being created" text is the documented narrow-window guard
    # (services/payments/service.py). None of these create state.
    SAFE_LOSER = {"CartLockConflictError", "CartNotReadyError"}
    safe_losers = [s for s, _ in results if s in SAFE_LOSER]
    safe_loser_razorpay_retry = [
        (s, msg) for s, msg in results
        if s == "RazorpayOrderCreationError" and "already being created" in msg
    ]
    unexpected_errors = [
        (s, msg) for s, msg in results
        if s not in ("OK",) and s not in SAFE_LOSER
        and not (s == "RazorpayOrderCreationError" and "already being created" in msg)
    ]

    winner_order_ids = {r["order_id"] for r in allow_results}
    distinct_orders = set(order_ids)

    return {
        "n_requests": n,
        "returned_ALLOW": len(allow_results),
        "returned_BLOCK": len(block_results),
        "safe_loser_rejections": len(safe_losers) + len(safe_loser_razorpay_retry),
        "safe_loser_breakdown": {
            "CartLockConflictError": sum(1 for s, _ in results if s == "CartLockConflictError"),
            "CartNotReadyError": sum(1 for s, _ in results if s == "CartNotReadyError"),
            "RazorpayOrderCreationError(already being created)": len(safe_loser_razorpay_retry),
        },
        "unexpected_exceptions": unexpected_errors,
        "razorpay_create_order_calls": razorpay.call_count,
        "orders_rows_for_cart": len(order_ids),
        "distinct_order_ids": len(distinct_orders),
        "distinct_order_ids_returned_by_ALLOW_threads": len(winner_order_ids),
        "guard_decisions_by_decision": gd,
        "cart_status_after": cart_status,
        # --- the safety invariant ---
        "duplicate_orders": max(0, len(order_ids) - 1),
        "unsafe_or_invalid": bool(
            len(order_ids) != 1
            or gd.get("ALLOW", 0) != 1
            or gd.get("BLOCK", 0) not in (0, None)
            or razorpay.call_count != 1
            or len(block_results) != 0
            or len(unexpected_errors) != 0
            or cart_status != "LOCKED"
            or (winner_order_ids and winner_order_ids != distinct_orders)
            # every thread must have either won ALLOW or lost safely
            or (len(allow_results) + len(safe_losers) + len(safe_loser_razorpay_retry) + len(block_results)) != n
        ),
    }


def main() -> None:
    iters = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    started_at = datetime.now(timezone.utc).isoformat()
    wall_start = time.perf_counter()

    setup_conn = new_connection()
    products_before = snapshot_products(setup_conn)

    per_iteration: list[dict] = []
    try:
        for level in LEVELS:
            for _ in range(iters):
                cart = make_confirmed_cart(setup_conn, label=f"concurrency-n{level}")
                row = _run_one_iteration(cart, level)
                per_iteration.append(row)
    finally:
        restored = restore_products(setup_conn, products_before)
        deleted = cleanup_bench_rows(setup_conn)
        setup_conn.close()

    wall_elapsed_s = time.perf_counter() - wall_start

    by_level = {}
    for level in LEVELS:
        rows = [r for r in per_iteration if r["n_requests"] == level]
        by_level[str(level)] = {
            "iterations": len(rows),
            "total_concurrent_requests": level * len(rows),
            "iterations_with_exactly_one_order": sum(1 for r in rows if r["orders_rows_for_cart"] == 1),
            "iterations_with_exactly_one_ALLOW_decision_row": sum(1 for r in rows if r["guard_decisions_by_decision"].get("ALLOW") == 1),
            "iterations_with_exactly_one_razorpay_call": sum(1 for r in rows if r["razorpay_create_order_calls"] == 1),
            "total_duplicate_orders": sum(r["duplicate_orders"] for r in rows),
            "total_unexpected_BLOCK": sum(r["returned_BLOCK"] for r in rows),
            "total_unexpected_exceptions": sum(len(r["unexpected_exceptions"]) for r in rows),
            "total_safe_loser_rejections": sum(r["safe_loser_rejections"] for r in rows),
            "iterations_flagged_unsafe_or_invalid": sum(1 for r in rows if r["unsafe_or_invalid"]),
        }

    total_iters = len(per_iteration)
    total_requests = sum(r["n_requests"] for r in per_iteration)
    total_dupes = sum(r["duplicate_orders"] for r in per_iteration)
    total_unsafe = sum(1 for r in per_iteration if r["unsafe_or_invalid"])
    total_other_exc = sum(len(r["unexpected_exceptions"]) for r in per_iteration)

    report = {
        "benchmark": "concurrency (B4)",
        "measurement_type": "DIRECT BACKEND -- N threads x N psycopg connections calling payments_service.create_payment() simultaneously (threading.Barrier) against ONE shared confirmed cart; Razorpay create_order = counting fake",
        "mechanism_under_test": [
            "_lock_cart(): atomic conditional UPDATE carts SET status='LOCKED' WHERE status='ACTIVE' (rowcount==0 -> CartLockConflictError)",
            "guard_decisions.idempotency_key UNIQUE constraint (AD-07) -- racing loser catches UniqueViolation and returns the winner's row",
            "orders row created once per guard_decision; true duplicates looked up by guard_decision_id (no 2nd Razorpay call)",
        ],
        "started_at": started_at,
        "wall_elapsed_seconds": wall_elapsed_s,
        "iterations_per_level": iters,
        "levels": LEVELS,
        "totals": {
            "iterations": total_iters,
            "concurrent_requests_issued": total_requests,
            "duplicate_or_unsafe_payment_state_transitions": total_dupes,
            "iterations_flagged_unsafe_or_invalid": total_unsafe,
            "unexpected_or_db_errors": total_other_exc,
            "invariant_held_for_all_iterations": total_unsafe == 0 and total_iters > 0,
        },
        "by_level": by_level,
        "per_iteration": per_iteration,
        "products_restored_after": restored,
        "bench_rows_deleted_after": deleted,
    }

    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = RESULTS_DIR / f"concurrency_{stamp}.json"
    out_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    print(f"\n=== BENCHMARK 4 :: concurrency [{wall_elapsed_s:.1f}s wall] ===")
    print(f"  {'level':<7}{'iters':<7}{'reqs':<7}{'1 order':<9}{'1 ALLOW':<9}{'1 rzp':<8}{'dup':<6}{'unsafe':<8}{'baderr'}")
    for level in LEVELS:
        v = by_level[str(level)]
        print(f"  {level:<7}{v['iterations']:<7}{v['total_concurrent_requests']:<7}"
              f"{v['iterations_with_exactly_one_order']:<9}"
              f"{v['iterations_with_exactly_one_ALLOW_decision_row']:<9}"
              f"{v['iterations_with_exactly_one_razorpay_call']:<8}"
              f"{v['total_duplicate_orders']:<6}{v['iterations_flagged_unsafe_or_invalid']:<8}"
              f"{v['total_unexpected_exceptions']}")
    t = report["totals"]
    print(f"\n  total concurrent requests issued:        {t['concurrent_requests_issued']}")
    print(f"  duplicate/unsafe payment transitions:    {t['duplicate_or_unsafe_payment_state_transitions']}")
    print(f"  iterations flagged unsafe/invalid:       {t['iterations_flagged_unsafe_or_invalid']}")
    print(f"  unexpected/DB errors:                    {t['unexpected_or_db_errors']}")
    print(f"  INVARIANT held for all iterations:       {t['invariant_held_for_all_iterations']}")
    print(f"\n  raw results -> {out_path}")


if __name__ == "__main__":
    main()
