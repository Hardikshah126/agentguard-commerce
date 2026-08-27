"""Real multi-threaded concurrency tests against the live database -- each
worker gets its OWN psycopg connection (a separate real connection, the
same as two separate HTTP requests would get), not a shared connection
called sequentially. These persist the exact experiments the Day 6 -> Day 7
audit ran ad hoc and found safe; see services/payments/service.py's module
docstring for the reasoning each of these proves in code.
"""

import threading

import pytest

from apps.api.db import get_connection
from services.agentguard import evaluate as agentguard
from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.payments import service as payments_service
from services.session.service import create_session


def _fake_create_order(order_id="order_concurrency_fake", delay=0.0):
    def _create(*, amount_paise, currency, receipt):
        if delay:
            import time
            time.sleep(delay)
        return {"id": order_id, "amount": amount_paise, "currency": currency, "status": "created"}
    return _create


@pytest.fixture
def confirmed_cart(db_connection):
    """A real, owned, confirmed, non-empty cart, on its OWN setup
    connection (closed before any concurrent worker connections are
    created, so it never interferes with them)."""
    setup_conn = get_connection()
    _, context = create_session(setup_conn)
    with setup_conn.cursor() as cur:
        cur.execute("SELECT id, price_paise FROM products WHERE name = 'Nike Air Run'")
        product_id, price_paise = cur.fetchone()
    cart = cart_service.create_cart(setup_conn, context.id)
    cart = cart_service.add_item(
        setup_conn, cart_id=cart["id"], session_id=context.id,
        product_id=str(product_id), quantity=1,
    )
    checkout_service.create_confirmation(setup_conn, cart_id=cart["id"], session_id=context.id)
    setup_conn.close()

    yield {"session_id": context.id, "cart_id": cart["id"], "total_paise": cart["total_paise"]}

    cleanup_conn = get_connection()
    with cleanup_conn.cursor() as cur:
        cur.execute("DELETE FROM orders WHERE cart_id = %s", (cart["id"],))
        cur.execute("DELETE FROM guard_decisions WHERE cart_id = %s", (cart["id"],))
        cur.execute("DELETE FROM customer_confirmations WHERE cart_id = %s", (cart["id"],))
        cur.execute("DELETE FROM cart_items WHERE cart_id = %s", (cart["id"],))
        cur.execute("DELETE FROM carts WHERE id = %s", (cart["id"],))
        cur.execute("DELETE FROM audit_logs WHERE session_id = %s", (context.id,))
        cur.execute("DELETE FROM sessions WHERE id = %s", (context.id,))
        cur.execute("DELETE FROM customers WHERE id = %s", (context.customer_id,))
    cleanup_conn.commit()
    cleanup_conn.close()


def _run_workers(target, n):
    """Runs n target()s on n separate threads, each getting a fresh
    connection, and returns the collected (label, outcome) results in
    whatever order threads finished. A Barrier maximizes actual
    simultaneity at the specific race point each test cares about."""
    results = []
    lock = threading.Lock()
    barrier = threading.Barrier(n)
    conns = [get_connection() for _ in range(n)]

    def wrapped(i):
        barrier.wait()
        conn = conns[i]
        try:
            outcome = target(conn, i)
            with lock:
                results.append((i, "OK", outcome))
        except Exception as exc:  # noqa: BLE001 -- capturing for assertion, not swallowing silently
            with lock:
                results.append((i, type(exc).__name__, str(exc)))

    threads = [threading.Thread(target=wrapped, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for c in conns:
        c.close()
    return results


# --- 1. Two requests racing the initial ACTIVE -> LOCKED lock ---------

def test_two_concurrent_payment_attempts_race_the_initial_lock(confirmed_cart):
    def attempt(conn, i):
        return payments_service.create_payment(
            conn, session_id=confirmed_cart["session_id"],
            requested_amount_paise=confirmed_cart["total_paise"],
            create_order=_fake_create_order(),
        )

    results = _run_workers(attempt, 2)

    outcomes = [status for _, status, _ in results]
    allows = [r for _, status, r in results if status == "OK" and r["decision"] == "ALLOW"]
    lock_conflicts = [status for status in outcomes if status == "CartLockConflictError"]

    assert len(allows) == 1, f"exactly one attempt must win ALLOW; got {results}"
    assert len(lock_conflicts) == 1, f"the loser must fail with CartLockConflictError; got {results}"

    verify_conn = get_connection()
    with verify_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE cart_id = %s", (confirmed_cart["cart_id"],))
        assert cur.fetchone()[0] == 1, "no duplicate order may be created"
        cur.execute("SELECT count(*) FROM guard_decisions WHERE cart_id = %s", (confirmed_cart["cart_id"],))
        assert cur.fetchone()[0] == 1, "no duplicate decision may be recorded"
        cur.execute("SELECT status FROM carts WHERE id = %s", (confirmed_cart["cart_id"],))
        assert cur.fetchone()[0] == "LOCKED", "the winner's cart must remain LOCKED"
    verify_conn.close()


# --- 2. Duplicate landing between ALLOW commit and the orders INSERT ----

def test_duplicate_landing_between_allow_commit_and_order_insert_is_safe(confirmed_cart):
    """Widens the real race window with a deliberate delay inside the
    fake Razorpay call, then fires a genuine duplicate request slightly
    after the first -- timed to land inside that window (after
    guard_decisions ALLOW is committed, before the first request's own
    orders INSERT has happened)."""
    def slow_attempt(conn, i):
        return payments_service.create_payment(
            conn, session_id=confirmed_cart["session_id"],
            requested_amount_paise=confirmed_cart["total_paise"],
            create_order=_fake_create_order(delay=0.4),
        )

    results = []
    lock = threading.Lock()
    conn_a = get_connection()
    conn_b = get_connection()

    def worker_a():
        try:
            r = slow_attempt(conn_a, "A")
            with lock:
                results.append(("A", "OK", r))
        except Exception as exc:
            with lock:
                results.append(("A", type(exc).__name__, str(exc)))

    def worker_b():
        try:
            r = slow_attempt(conn_b, "B")
            with lock:
                results.append(("B", "OK", r))
        except Exception as exc:
            with lock:
                results.append(("B", type(exc).__name__, str(exc)))

    t1 = threading.Thread(target=worker_a)
    t1.start()
    threading.Event().wait(0.05)  # let A get past the lock and into evaluate()/the slow Razorpay call
    t2 = threading.Thread(target=worker_b)
    t2.start()
    t1.join()
    t2.join()
    conn_a.close()
    conn_b.close()

    outcomes = {label: status for label, status, _ in results}
    # A (the original) must succeed with a real ALLOW. B (landing in the
    # documented narrow window) must either get the safe, established
    # RazorpayOrderCreationError ("please retry shortly") or, if it lands
    # slightly later than the window, the same cached ALLOW A produced --
    # both are established-safe outcomes; what must NEVER happen is a
    # second Razorpay order or an unhandled crash.
    assert outcomes["A"] == "OK", results
    assert outcomes["B"] in ("OK", "RazorpayOrderCreationError"), results

    verify_conn = get_connection()
    with verify_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE cart_id = %s", (confirmed_cart["cart_id"],))
        order_count = cur.fetchone()[0]
        cur.execute(
            "SELECT count(*) FROM guard_decisions WHERE cart_id = %s AND decision = 'ALLOW'",
            (confirmed_cart["cart_id"],),
        )
        allow_count = cur.fetchone()[0]
    verify_conn.close()
    assert order_count == 1, f"exactly one order, never a duplicate; got {order_count}. results={results}"
    assert allow_count == 1, f"exactly one ALLOW decision; got {allow_count}. results={results}"


# --- 3. N-way simultaneous AgentGuard.evaluate() on the same key -------

def test_five_way_simultaneous_evaluate_produces_exactly_one_decision(confirmed_cart):
    # Cart is pre-locked so this test isolates the guard_decisions INSERT
    # race itself, independent of the separate lock-acquisition race
    # already covered by test 1 above.
    lock_conn = get_connection()
    with lock_conn.cursor() as cur:
        cur.execute("UPDATE carts SET status = 'LOCKED' WHERE id = %s", (confirmed_cart["cart_id"],))
    lock_conn.commit()
    lock_conn.close()

    def attempt(conn, i):
        return agentguard.evaluate(
            conn, session_id=confirmed_cart["session_id"], cart_id=confirmed_cart["cart_id"],
            requested_amount_paise=confirmed_cart["total_paise"],
        )

    results = _run_workers(attempt, 5)

    oks = [(i, r) for i, status, r in results if status == "OK"]
    assert len(oks) == 5, f"every worker should get a decision object back (cached or fresh); got {results}"

    decision_ids = {r.id for _, r in oks}
    idempotency_keys = {r.idempotency_key for _, r in oks}
    decisions = {r.decision for _, r in oks}
    assert len(decision_ids) == 1, f"all 5 workers must converge on the SAME decision id; got {decision_ids}"
    assert len(idempotency_keys) == 1, f"all 5 must share one idempotency_key; got {idempotency_keys}"
    assert decisions == {"ALLOW"}

    verify_conn = get_connection()
    with verify_conn.cursor() as cur:
        cur.execute(
            "SELECT count(*), count(DISTINCT id) FROM guard_decisions WHERE cart_id = %s",
            (confirmed_cart["cart_id"],),
        )
        total, distinct = cur.fetchone()
    verify_conn.close()
    assert total == 1, f"exactly one guard_decisions row, not {total} (UNIQUE(idempotency_key) is the referee)"
    assert distinct == 1


# --- 6. AD-10 stock concurrency: two orders, one remaining unit -----------

def test_two_concurrent_paid_transitions_for_the_last_unit_of_stock(db_connection):
    """Two DIFFERENT orders (different carts, different customers) each
    holding a line item for the SAME product, which has exactly 1 unit of
    stock left. Both attempt mark_order_paid() concurrently -- exactly one
    may win; the other must fail cleanly, stock must land at exactly 0,
    and it must never go negative."""
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, stock FROM products WHERE name = 'Running Bottle'")
        product_id, original_stock = cur.fetchone()
        cur.execute("UPDATE products SET stock = 1 WHERE id = %s", (product_id,))
    db_connection.commit()

    orders = []
    setup_conn = get_connection()
    try:
        for _ in range(2):
            _, context = create_session(setup_conn)
            cart = cart_service.create_cart(setup_conn, context.id)
            cart = cart_service.add_item(
                setup_conn, cart_id=cart["id"], session_id=context.id,
                product_id=str(product_id), quantity=1,
            )
            checkout_service.create_confirmation(setup_conn, cart_id=cart["id"], session_id=context.id)
            result = payments_service.create_payment(
                setup_conn, session_id=context.id, requested_amount_paise=cart["total_paise"],
                create_order=_fake_create_order(f"order_stockrace_{context.id}"),
            )
            assert result["decision"] == "ALLOW", (
                "AgentGuard's own inventory check passes here -- both orders were created "
                "while stock was still nominally 1, before either has actually consumed it; "
                "the real oversell race is at mark_order_paid time, which this test targets"
            )
            orders.append({"order_id": result["order_id"], "cart_id": cart["id"], "context": context})
    finally:
        setup_conn.close()

    def attempt(conn, i):
        return payments_service.mark_order_paid(conn, orders[i]["order_id"])

    results = _run_workers(attempt, 2)

    successes = [(i, r) for i, status, r in results if status == "OK" and r["changed"] is True]
    failures = [
        (i, status) for i, status, _ in results
        if status == "StockDecrementFailedError"
    ]
    assert len(successes) == 1, f"exactly one order must actually become PAID; got {results}"
    assert len(failures) == 1, f"the other must fail cleanly with StockDecrementFailedError; got {results}"

    verify_conn = get_connection()
    with verify_conn.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (product_id,))
        (final_stock,) = cur.fetchone()
        cur.execute(
            "SELECT status FROM orders WHERE id = ANY(%s) ORDER BY status",
            ([o["order_id"] for o in orders],),
        )
        final_statuses = sorted(row[0] for row in cur.fetchall())
    verify_conn.close()

    assert final_stock == 0, f"stock must land at exactly 0, never negative; got {final_stock}"
    assert final_statuses == ["PAID", "PENDING_PAYMENT"], (
        f"exactly one order PAID, the other left non-terminal (not silently marked PAID or FAILED "
        f"by this function -- mark_order_paid only raises, it doesn't call mark_order_failed itself); "
        f"got {final_statuses}"
    )

    cleanup_conn = get_connection()
    with cleanup_conn.cursor() as cur:
        cur.execute("UPDATE products SET stock = %s WHERE id = %s", (original_stock, product_id))
        for o in orders:
            cur.execute("DELETE FROM orders WHERE id = %s", (o["order_id"],))
            cur.execute("DELETE FROM guard_decisions WHERE cart_id = %s", (o["cart_id"],))
            cur.execute("DELETE FROM customer_confirmations WHERE cart_id = %s", (o["cart_id"],))
            cur.execute("DELETE FROM cart_items WHERE cart_id = %s", (o["cart_id"],))
            cur.execute("DELETE FROM carts WHERE id = %s", (o["cart_id"],))
            cur.execute("DELETE FROM audit_logs WHERE session_id = %s", (o["context"].id,))
            cur.execute("DELETE FROM sessions WHERE id = %s", (o["context"].id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (o["context"].customer_id,))
    cleanup_conn.commit()
    cleanup_conn.close()


# --- 7. Same-order duplicate PAID/FAILED transition (Day 8 -> 9 audit) ----
#
# The Day 8 -> Day 9 transition audit found and empirically reproduced (10/10
# runs, two independent scenarios) a TOCTOU race in mark_order_paid/
# mark_order_failed: the "already terminal?" check was a plain, unlocked
# SELECT, and the orders UPDATE that follows had no conditional guard, so
# two genuinely concurrent callers for the SAME order (a webhook racing a
# synchronous /verify call, or Razorpay's own retry racing the original
# delivery) could both pass the check before either committed -- double
# stock decrement, duplicate PAYMENT_SUCCESS audit rows. Fixed by
# services/payments/service.py's _get_order_for_update: mark_order_paid and
# mark_order_failed now fetch the order row with SELECT ... FOR UPDATE OF o,
# so a second concurrent caller blocks on that SELECT until the first
# caller's transaction commits, then re-reads the row's latest committed
# status and correctly takes the no-op branch. These three tests persist
# that fix as a permanent regression test, each repeating the race 5 times
# with a FRESH order per iteration (not just relying on one lucky/unlucky
# scheduling) so a reintroduced race would fail reliably, not flakily.


def _make_single_item_order(conn, product_id: str, order_id_suffix: str) -> dict:
    """A real PENDING_PAYMENT order for exactly one unit of `product_id`,
    via the real create_payment() ALLOW path (mocked Razorpay call only) --
    same convention as every other fixture in this file."""
    _, context = create_session(conn)
    cart = cart_service.create_cart(conn, context.id)
    cart = cart_service.add_item(
        conn, cart_id=cart["id"], session_id=context.id, product_id=product_id, quantity=1,
    )
    checkout_service.create_confirmation(conn, cart_id=cart["id"], session_id=context.id)
    result = payments_service.create_payment(
        conn, session_id=context.id, requested_amount_paise=cart["total_paise"],
        create_order=_fake_create_order(f"order_same_order_race_{order_id_suffix}"),
    )
    assert result["decision"] == "ALLOW", result
    return {"order_id": result["order_id"], "cart_id": cart["id"], "context": context}


def _cleanup_order(conn, order: dict) -> None:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM orders WHERE id = %s", (order["order_id"],))
        cur.execute("DELETE FROM guard_decisions WHERE cart_id = %s", (order["cart_id"],))
        cur.execute("DELETE FROM customer_confirmations WHERE cart_id = %s", (order["cart_id"],))
        cur.execute("DELETE FROM cart_items WHERE cart_id = %s", (order["cart_id"],))
        cur.execute("DELETE FROM carts WHERE id = %s", (order["cart_id"],))
        cur.execute("DELETE FROM audit_logs WHERE session_id = %s", (order["context"].id,))
        cur.execute("DELETE FROM sessions WHERE id = %s", (order["context"].id,))
        cur.execute("DELETE FROM customers WHERE id = %s", (order["context"].customer_id,))
    conn.commit()


def test_two_concurrent_mark_order_paid_calls_for_the_same_order_are_serialized():
    """Two threads call mark_order_paid() on the EXACT SAME order at the
    same instant (webhook vs synchronous /verify, or a duplicate webhook
    delivery). Must resolve to: exactly one changed=True, exactly one
    changed=False, stock decremented exactly once, exactly one
    PAYMENT_SUCCESS audit row, final order status PAID."""
    setup_conn = get_connection()
    with setup_conn.cursor() as cur:
        cur.execute("SELECT id, stock FROM products WHERE name = 'Adidas Runner'")
        product_id, stock_before = cur.fetchone()
    setup_conn.close()

    for i in range(5):
        setup_conn = get_connection()
        order = _make_single_item_order(setup_conn, str(product_id), f"paid_paid_{i}")
        setup_conn.close()

        def attempt(conn, _i):
            return payments_service.mark_order_paid(conn, order["order_id"])

        results = _run_workers(attempt, 2)

        changed_true = [r for _, status, r in results if status == "OK" and r["changed"] is True]
        changed_false = [r for _, status, r in results if status == "OK" and r["changed"] is False]
        assert len(changed_true) == 1, f"iteration {i}: exactly one caller must actually transition; got {results}"
        assert len(changed_false) == 1, f"iteration {i}: the other must observe the completed transition as a no-op; got {results}"

        verify_conn = get_connection()
        with verify_conn.cursor() as cur:
            cur.execute("SELECT stock FROM products WHERE id = %s", (product_id,))
            (stock_after,) = cur.fetchone()
            cur.execute("SELECT status FROM orders WHERE id = %s", (order["order_id"],))
            (final_status,) = cur.fetchone()
            cur.execute(
                "SELECT count(*) FROM audit_logs WHERE input->>'order_id' = %s AND action = 'PAYMENT_SUCCESS'",
                (order["order_id"],),
            )
            (audit_count,) = cur.fetchone()
        verify_conn.close()

        assert final_status == "PAID", f"iteration {i}: final status must be PAID; got {final_status}"
        assert stock_after == stock_before - 1, (
            f"iteration {i}: stock must decrement by exactly 1, not {stock_before - stock_after} "
            f"(double-decrement is the exact bug this test guards against)"
        )
        assert audit_count == 1, f"iteration {i}: exactly one PAYMENT_SUCCESS audit row; got {audit_count}"

        cleanup_conn = get_connection()
        with cleanup_conn.cursor() as cur:
            cur.execute("UPDATE products SET stock = %s WHERE id = %s", (stock_before, product_id))
        cleanup_conn.commit()
        _cleanup_order(cleanup_conn, order)
        cleanup_conn.close()


def test_concurrent_mark_order_paid_vs_mark_order_failed_for_the_same_order_resolves_to_one_terminal_state():
    """mark_order_paid() and mark_order_failed() racing for the SAME order
    (e.g. a webhook reporting payment.captured while a stale reconciliation
    attempt concludes FAILED for the same order). Whichever transaction's
    row lock is granted first determines the outcome; the loser must
    observe that outcome and no-op -- never a contradictory terminal state,
    never a stock decrement paired with a FAILED order, never a PAID order
    with unchanged stock."""
    setup_conn = get_connection()
    with setup_conn.cursor() as cur:
        cur.execute("SELECT id, stock FROM products WHERE name = 'Adidas Runner'")
        product_id, stock_before = cur.fetchone()
    setup_conn.close()

    for i in range(5):
        setup_conn = get_connection()
        order = _make_single_item_order(setup_conn, str(product_id), f"paid_failed_{i}")
        setup_conn.close()

        barrier = threading.Barrier(2)
        results = []
        lock = threading.Lock()

        def paid_worker():
            conn = get_connection()
            try:
                barrier.wait()
                r = payments_service.mark_order_paid(conn, order["order_id"])
                with lock:
                    results.append(("paid", "OK", r))
            except Exception as exc:  # noqa: BLE001
                with lock:
                    results.append(("paid", type(exc).__name__, str(exc)))
            finally:
                conn.close()

        def failed_worker():
            conn = get_connection()
            try:
                barrier.wait()
                r = payments_service.mark_order_failed(conn, order["order_id"])
                with lock:
                    results.append(("failed", "OK", r))
            except Exception as exc:  # noqa: BLE001
                with lock:
                    results.append(("failed", type(exc).__name__, str(exc)))
            finally:
                conn.close()

        t1 = threading.Thread(target=paid_worker)
        t2 = threading.Thread(target=failed_worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        changed_true = [r for _, status, r in results if status == "OK" and r["changed"] is True]
        changed_false = [r for _, status, r in results if status == "OK" and r["changed"] is False]
        assert len(changed_true) == 1, f"iteration {i}: exactly one side must win; got {results}"
        assert len(changed_false) == 1, f"iteration {i}: the other must observe the winner's outcome; got {results}"

        verify_conn = get_connection()
        with verify_conn.cursor() as cur:
            cur.execute("SELECT stock FROM products WHERE id = %s", (product_id,))
            (stock_after,) = cur.fetchone()
            cur.execute("SELECT status FROM orders WHERE id = %s", (order["order_id"],))
            (final_status,) = cur.fetchone()
            cur.execute(
                "SELECT action FROM audit_logs WHERE input->>'order_id' = %s", (order["order_id"],),
            )
            audit_actions = [row[0] for row in cur.fetchall()]
        verify_conn.close()

        assert final_status in ("PAID", "FAILED"), f"iteration {i}: must resolve to exactly one terminal state; got {final_status}"
        if final_status == "PAID":
            assert stock_after == stock_before - 1, (
                f"iteration {i}: order is PAID, stock must have decremented by exactly 1; "
                f"got delta {stock_before - stock_after}"
            )
            assert audit_actions == ["PAYMENT_SUCCESS"], f"iteration {i}: {audit_actions}"
        else:
            assert stock_after == stock_before, (
                f"iteration {i}: order is FAILED, stock must be untouched; got delta {stock_before - stock_after}"
            )
            assert audit_actions == ["PAYMENT_FAILED"], f"iteration {i}: {audit_actions}"

        cleanup_conn = get_connection()
        with cleanup_conn.cursor() as cur:
            cur.execute("UPDATE products SET stock = %s WHERE id = %s", (stock_before, product_id))
        cleanup_conn.commit()
        _cleanup_order(cleanup_conn, order)
        cleanup_conn.close()


def test_two_concurrent_mark_order_failed_calls_for_the_same_order_are_serialized():
    """Two threads call mark_order_failed() on the EXACT SAME order at the
    same instant (e.g. a duplicate payment.failed webhook delivery). Must
    resolve to exactly one real transition and exactly one PAYMENT_FAILED
    audit row -- never two."""
    setup_conn = get_connection()
    with setup_conn.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Adidas Runner'")
        (product_id,) = cur.fetchone()
    setup_conn.close()

    for i in range(5):
        setup_conn = get_connection()
        order = _make_single_item_order(setup_conn, str(product_id), f"failed_failed_{i}")
        setup_conn.close()

        def attempt(conn, _i):
            return payments_service.mark_order_failed(conn, order["order_id"])

        results = _run_workers(attempt, 2)

        changed_true = [r for _, status, r in results if status == "OK" and r["changed"] is True]
        changed_false = [r for _, status, r in results if status == "OK" and r["changed"] is False]
        assert len(changed_true) == 1, f"iteration {i}: exactly one caller must actually transition; got {results}"
        assert len(changed_false) == 1, f"iteration {i}: the other must no-op; got {results}"

        verify_conn = get_connection()
        with verify_conn.cursor() as cur:
            cur.execute("SELECT status FROM orders WHERE id = %s", (order["order_id"],))
            (final_status,) = cur.fetchone()
            cur.execute(
                "SELECT count(*) FROM audit_logs WHERE input->>'order_id' = %s AND action = 'PAYMENT_FAILED'",
                (order["order_id"],),
            )
            (audit_count,) = cur.fetchone()
        verify_conn.close()

        assert final_status == "FAILED", f"iteration {i}: final status must be FAILED; got {final_status}"
        assert audit_count == 1, f"iteration {i}: exactly one PAYMENT_FAILED audit row; got {audit_count}"

        cleanup_conn = get_connection()
        _cleanup_order(cleanup_conn, order)
        cleanup_conn.close()
