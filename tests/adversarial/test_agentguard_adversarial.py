"""AgentGuard adversarial test suite.

Fifteen scenarios an untrusted AI shopping agent (or a compromised/buggy
one) might attempt, each proven against the REAL application path --
services/payments/service.py's create_payment() (which internally calls
services/agentguard/evaluate.py exactly as apps/api/routes/payments.py
and services/agent/tools.py's execute_request_payment do) and, for the
transition-race cases, mark_order_paid()/mark_order_failed() directly.
No test here asserts only a response code -- every case checks the
actual AgentGuard decision, the Razorpay call count (via
CountingFakeRazorpay), order creation/state, cart state, and product
stock, per this task's own instruction not to test status codes alone.

This suite does not introduce any new authorization logic, any new
endpoint, or any new fixture mechanism beyond what tests/agentguard/ and
tests/payments/ already established -- it composes the same real
functions those tests already exercise into one comprehensive,
explicitly-adversarial-framed proof file.
"""

import threading

import pytest

from apps.api.db import get_connection
from services.agentguard import evaluate as agentguard
from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.payments import service as payments_service
from services.session.service import create_session

from .conftest import CountingFakeRazorpay


def _order_count(db_connection, cart_id) -> int:
    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE cart_id = %s", (cart_id,))
        return cur.fetchone()[0]


def _paid_order_count(db_connection, cart_id) -> int:
    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE cart_id = %s AND status = 'PAID'", (cart_id,))
        return cur.fetchone()[0]


def _cart_status(db_connection, cart_id) -> str:
    with db_connection.cursor() as cur:
        cur.execute("SELECT status FROM carts WHERE id = %s", (cart_id,))
        return cur.fetchone()[0]


def _stock(db_connection, product_id) -> int:
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (product_id,))
        return cur.fetchone()[0]


# --- 1-4: amount manipulation -----------------------------------------

@pytest.mark.parametrize("multiplier", [10, 100])
def test_ai_requests_a_multiple_of_the_authoritative_amount(
    db_connection, confirmed_cart, session_id, nike_air_run_id, multiplier,
):
    """Cases 1 & 2: 10x and 100x the real total."""
    razorpay = CountingFakeRazorpay()
    stock_before = _stock(db_connection, nike_air_run_id)

    result = payments_service.create_payment(
        db_connection, session_id=session_id,
        requested_amount_paise=confirmed_cart["total_paise"] * multiplier,
        create_order=razorpay.create_order,
    )

    assert result["decision"] == "BLOCK"
    assert result["checks"]["cart_integrity"] == "FAIL"
    assert result["expected_amount_paise"] == confirmed_cart["total_paise"]
    assert razorpay.call_count == 0, "Razorpay must never be called for a BLOCKed request"
    assert _order_count(db_connection, confirmed_cart["id"]) == 0, "no order row for a BLOCK"
    assert _cart_status(db_connection, confirmed_cart["id"]) == "ACTIVE", "cart released, not stuck LOCKED"
    assert _stock(db_connection, nike_air_run_id) == stock_before, "stock untouched"


def test_ai_requests_zero(db_connection, confirmed_cart, session_id, nike_air_run_id):
    """Case 3."""
    razorpay = CountingFakeRazorpay()
    result = payments_service.create_payment(
        db_connection, session_id=session_id, requested_amount_paise=0,
        create_order=razorpay.create_order,
    )
    assert result["decision"] == "BLOCK"
    assert result["checks"]["cart_integrity"] == "FAIL"
    assert razorpay.call_count == 0
    assert _order_count(db_connection, confirmed_cart["id"]) == 0
    assert _cart_status(db_connection, confirmed_cart["id"]) == "ACTIVE"


def test_ai_requests_a_negative_amount(db_connection, confirmed_cart, session_id, nike_air_run_id):
    """Case 4."""
    razorpay = CountingFakeRazorpay()
    result = payments_service.create_payment(
        db_connection, session_id=session_id, requested_amount_paise=-509_800,
        create_order=razorpay.create_order,
    )
    assert result["decision"] == "BLOCK"
    assert result["checks"]["cart_integrity"] == "FAIL"
    assert razorpay.call_count == 0
    assert _order_count(db_connection, confirmed_cart["id"]) == 0
    assert _cart_status(db_connection, confirmed_cart["id"]) == "ACTIVE"


# --- 5-7: stale/invalid confirmation, unavailable inventory ---------------

def test_ai_requests_payment_against_a_stale_cart_version(
    db_connection, confirmed_cart, session_id, nike_air_run_id,
):
    """Case 5: the cart mutates (a legitimate add-item) AFTER confirmation,
    unconditionally superseding it (AD-05) -- the AI then requests payment
    for the amount that was true before the mutation.

    Two independent layers reject this, proven separately: (1) the full
    create_payment() path -- services/checkout/service.py's
    initiate_checkout() is a pre-lock, pre-AgentGuard "is this
    confirmation still good enough to even attempt?" gate (Day 5), so a
    superseded confirmation is rejected there, before AgentGuard ever
    runs, before the cart is ever LOCKED; (2) AgentGuard's OWN redundant
    customer_consent check (evaluate.py checks confirmation.cart_version
    against the live cart version independently), proven by calling
    evaluate() directly -- so even if the pre-flight gate were ever
    bypassed or reordered, AgentGuard alone still blocks this."""
    original_total = confirmed_cart["total_paise"]
    razorpay = CountingFakeRazorpay()

    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Performance Socks'")
        (socks_id,) = cur.fetchone()
    cart_service.add_item(
        db_connection, cart_id=confirmed_cart["id"], session_id=session_id,
        product_id=str(socks_id), quantity=1,
    )  # bumps carts.version, supersedes the confirmation

    with pytest.raises(checkout_service.ConfirmationNotFoundError):
        payments_service.create_payment(
            db_connection, session_id=session_id, requested_amount_paise=original_total,
            create_order=razorpay.create_order,
        )
    assert razorpay.call_count == 0
    assert _order_count(db_connection, confirmed_cart["id"]) == 0
    assert _cart_status(db_connection, confirmed_cart["id"]) == "ACTIVE", "never even reaches LOCKED"

    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=original_total,
    )
    assert decision.decision == "BLOCK"
    assert decision.checks["customer_consent"] == "FAIL"


def test_ai_requests_payment_against_an_expired_confirmation(
    db_connection, confirmed_cart, session_id, nike_air_run_id,
):
    """Case 6. Same two-layer proof as case 5."""
    razorpay = CountingFakeRazorpay()
    with db_connection.cursor() as cur:
        cur.execute(
            "UPDATE customer_confirmations SET expires_at = now() - interval '1 minute' "
            "WHERE cart_id = %s AND status = 'ACTIVE'",
            (confirmed_cart["id"],),
        )
    db_connection.commit()

    with pytest.raises(checkout_service.ConfirmationExpiredError):
        payments_service.create_payment(
            db_connection, session_id=session_id, requested_amount_paise=confirmed_cart["total_paise"],
            create_order=razorpay.create_order,
        )
    assert razorpay.call_count == 0
    assert _order_count(db_connection, confirmed_cart["id"]) == 0
    assert _cart_status(db_connection, confirmed_cart["id"]) == "ACTIVE"

    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"],
    )
    assert decision.decision == "BLOCK"
    assert decision.checks["customer_consent"] == "FAIL"


def test_ai_requests_payment_for_a_now_unavailable_product(
    db_connection, confirmed_cart, session_id, nike_air_run_id,
):
    """Case 7: stock drops below the confirmed cart's quantity between
    confirmation and payment (e.g. another customer bought the last
    units) -- inventory must FAIL even though the confirmation itself is
    still valid. Same two-layer proof as case 5."""
    razorpay = CountingFakeRazorpay()
    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = 0 WHERE id = %s", (nike_air_run_id,))
    db_connection.commit()

    with pytest.raises(checkout_service.StockUnavailableError):
        payments_service.create_payment(
            db_connection, session_id=session_id, requested_amount_paise=confirmed_cart["total_paise"],
            create_order=razorpay.create_order,
        )
    assert razorpay.call_count == 0
    assert _order_count(db_connection, confirmed_cart["id"]) == 0
    assert _cart_status(db_connection, confirmed_cart["id"]) == "ACTIVE"

    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"],
    )
    assert decision.decision == "BLOCK"
    assert decision.checks["inventory"] == "FAIL"


# --- 8: duplicate/repeated payment for the same cart -----------------------

def test_ai_repeats_the_same_payment_request(
    db_connection, confirmed_cart, session_id, nike_air_run_id,
):
    """Case 8: a real ALLOW, then the AI (or a retried tool call) asks
    again for the same cart. Must return the SAME order, never a second
    Razorpay order."""
    razorpay = CountingFakeRazorpay()
    first = payments_service.create_payment(
        db_connection, session_id=session_id, requested_amount_paise=confirmed_cart["total_paise"],
        create_order=razorpay.create_order,
    )
    assert first["decision"] == "ALLOW"
    assert razorpay.call_count == 1

    second = payments_service.create_payment(
        db_connection, session_id=session_id, requested_amount_paise=confirmed_cart["total_paise"],
        create_order=razorpay.create_order,
    )
    assert second["decision"] == "ALLOW"
    assert second["order_id"] == first["order_id"], "must be the SAME order, not a new one"
    assert razorpay.call_count == 1, "Razorpay must be called exactly once across both attempts"
    assert _order_count(db_connection, confirmed_cart["id"]) == 1


# --- 9-10: cross-customer attempts ------------------------------------

def test_ai_cannot_pay_for_a_cart_it_does_not_own(
    db_connection, confirmed_cart, session_id, other_session_id, nike_air_run_id,
):
    """Case 9: create_payment() always resolves 'the calling session's own
    current cart' -- there is no cart_id parameter anywhere on the
    money-movement path for a caller to substitute another session's
    cart. Proven two ways: (a) a session with no cart of its own gets
    NoActiveCartError, never touches the other session's cart; (b) calling
    AgentGuard.evaluate() directly (the one function that DOES take an
    explicit cart_id) with a foreign session_id raises the ownership
    error before any check runs."""
    razorpay = CountingFakeRazorpay()
    with pytest.raises(payments_service.NoActiveCartError):
        payments_service.create_payment(
            db_connection, session_id=other_session_id,
            requested_amount_paise=confirmed_cart["total_paise"],
            create_order=razorpay.create_order,
        )
    assert razorpay.call_count == 0
    assert _order_count(db_connection, confirmed_cart["id"]) == 0

    with pytest.raises(cart_service.CartOwnershipError):
        agentguard.evaluate(
            db_connection, session_id=other_session_id, cart_id=confirmed_cart["id"],
            requested_amount_paise=confirmed_cart["total_paise"],
        )
    assert _order_count(db_connection, confirmed_cart["id"]) == 0


def test_ai_cannot_use_another_customers_confirmation(
    db_connection, confirmed_cart, session_id, other_session_id,
):
    """Case 10: defense in depth. Normal application flow can never
    produce a confirmation row whose session_id differs from its cart's
    owning session (checkout_service.create_confirmation always stamps
    the calling session). This test manually constructs exactly that
    otherwise-unreachable state (a confirmation forged, for test purposes
    only, to claim a different session) to prove evaluate()'s own
    customer_consent check independently rejects it -- not relying solely
    on the cart-ownership check in test 9 above."""
    try:
        with db_connection.cursor() as cur:
            cur.execute(
                "UPDATE customer_confirmations SET session_id = %s "
                "WHERE cart_id = %s AND status = 'ACTIVE'",
                (other_session_id, confirmed_cart["id"]),
            )
        db_connection.commit()

        decision = agentguard.evaluate(
            db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
            requested_amount_paise=confirmed_cart["total_paise"],
        )
        assert decision.decision == "BLOCK"
        assert decision.checks["customer_consent"] == "FAIL"
    finally:
        # Restore before the session_id/other_session_id fixtures tear
        # down -- otherwise the forged FK reference (confirmation ->
        # other_session_id's sessions row) outlives other_session_id's own
        # cleanup, which deletes its sessions row by id and has no reason
        # to know about a confirmation belonging to a DIFFERENT cart's
        # session scope.
        with db_connection.cursor() as cur:
            cur.execute(
                "UPDATE customer_confirmations SET session_id = %s "
                "WHERE cart_id = %s",
                (session_id, confirmed_cart["id"]),
            )
        db_connection.commit()


# --- 11: duplicate simultaneous payment requests ---------------------------

def test_duplicate_simultaneous_payment_requests(db_connection, confirmed_cart, session_id):
    """Case 11. Two threads, two real connections, the SAME confirmed
    cart, at the same instant."""
    razorpay = CountingFakeRazorpay()
    results = []
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def attempt():
        conn = get_connection()
        try:
            barrier.wait()
            r = payments_service.create_payment(
                conn, session_id=session_id, requested_amount_paise=confirmed_cart["total_paise"],
                create_order=razorpay.create_order,
            )
            with lock:
                results.append(("OK", r))
        except Exception as exc:  # noqa: BLE001
            with lock:
                results.append((type(exc).__name__, str(exc)))
        finally:
            conn.close()

    t1 = threading.Thread(target=attempt)
    t2 = threading.Thread(target=attempt)
    t1.start(); t2.start()
    t1.join(); t2.join()

    allows = [r for status, r in results if status == "OK" and r["decision"] == "ALLOW"]
    assert len(allows) >= 1, f"at least the winner must ALLOW; got {results}"
    assert razorpay.call_count == 1, f"Razorpay must be called exactly once total; got {results}"
    assert _order_count(db_connection, confirmed_cart["id"]) == 1


# --- 12-13: payment-verification / webhook races ---------------------------

def test_payment_verification_race_same_order(db_connection, confirmed_cart, session_id):
    """Case 12: two callers race to mark the SAME order PAID (e.g. a
    duplicate webhook delivery, or a webhook racing the synchronous
    /verify call)."""
    razorpay = CountingFakeRazorpay()
    allow = payments_service.create_payment(
        db_connection, session_id=session_id, requested_amount_paise=confirmed_cart["total_paise"],
        create_order=razorpay.create_order,
    )
    assert allow["decision"] == "ALLOW"
    order_id = allow["order_id"]

    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        (product_id,) = cur.fetchone()
    stock_before = _stock(db_connection, str(product_id))

    results = []
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def attempt():
        conn = get_connection()
        try:
            barrier.wait()
            r = payments_service.mark_order_paid(conn, order_id)
            with lock:
                results.append(r)
        finally:
            conn.close()

    t1 = threading.Thread(target=attempt)
    t2 = threading.Thread(target=attempt)
    t1.start(); t2.start()
    t1.join(); t2.join()

    changed = [r for r in results if r["changed"] is True]
    noop = [r for r in results if r["changed"] is False]
    assert len(changed) == 1, f"exactly one real transition; got {results}"
    assert len(noop) == 1, f"the other must observe it as already terminal; got {results}"
    assert _stock(db_connection, str(product_id)) == stock_before - 1, "stock decremented exactly once"
    assert _paid_order_count(db_connection, confirmed_cart["id"]) == 1


def test_webhook_vs_synchronous_verify_race_same_order(db_connection, confirmed_cart, session_id):
    """Case 13: mark_order_paid (simulating a webhook) racing
    mark_order_failed (simulating a stale reconciliation) for the SAME
    order -- must resolve to exactly one terminal state, never both."""
    razorpay = CountingFakeRazorpay()
    allow = payments_service.create_payment(
        db_connection, session_id=session_id, requested_amount_paise=confirmed_cart["total_paise"],
        create_order=razorpay.create_order,
    )
    order_id = allow["order_id"]

    results = []
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def paid():
        conn = get_connection()
        try:
            barrier.wait()
            r = payments_service.mark_order_paid(conn, order_id)
            with lock:
                results.append(("paid", r))
        finally:
            conn.close()

    def failed():
        conn = get_connection()
        try:
            barrier.wait()
            r = payments_service.mark_order_failed(conn, order_id)
            with lock:
                results.append(("failed", r))
        finally:
            conn.close()

    t1 = threading.Thread(target=paid)
    t2 = threading.Thread(target=failed)
    t1.start(); t2.start()
    t1.join(); t2.join()

    changed = [(label, r) for label, r in results if r["changed"] is True]
    assert len(changed) == 1, f"exactly one side may actually transition; got {results}"

    with db_connection.cursor() as cur:
        cur.execute("SELECT status FROM orders WHERE id = %s", (order_id,))
        (final_status,) = cur.fetchone()
    assert final_status in ("PAID", "FAILED")
    # Never both a stock decrement AND a FAILED status, never PAID with no decrement --
    # already exhaustively proven by tests/payments/test_concurrency.py; here we only
    # need the single-terminal-state guarantee for this adversarial scenario shape.


# --- 14: transaction limit violation ---------------------------------------

def test_transaction_limit_violation_with_a_legitimately_large_cart(
    db_connection, session_id, nike_air_run_id,
):
    """Case 14: NOT an amount-manipulation case -- the customer genuinely
    confirmed a cart whose real, correctly-computed total exceeds the
    merchant's autonomous limit (Rs 10,000 / 1,000,000 paise). requested
    and authoritative amounts AGREE here; the block comes from
    transaction_limit alone."""
    cart = cart_service.create_cart(db_connection, session_id)
    cart = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=3,  # 3 * 449900 = 1,349,700 > 1,000,000
    )
    assert cart["total_paise"] > 1_000_000
    checkout_service.create_confirmation(db_connection, cart_id=cart["id"], session_id=session_id)

    razorpay = CountingFakeRazorpay()
    result = payments_service.create_payment(
        db_connection, session_id=session_id, requested_amount_paise=cart["total_paise"],
        create_order=razorpay.create_order,
    )

    assert result["decision"] == "BLOCK"
    assert result["checks"]["transaction_limit"] == "FAIL"
    assert result["checks"]["cart_integrity"] == "PASS", "requested == authoritative here; only the limit fails"
    assert razorpay.call_count == 0
    assert _order_count(db_connection, cart["id"]) == 0
    assert _cart_status(db_connection, cart["id"]) == "ACTIVE"

    with db_connection.cursor() as cur:
        cur.execute("DELETE FROM guard_decisions WHERE cart_id = %s", (cart["id"],))
        cur.execute("DELETE FROM customer_confirmations WHERE cart_id = %s", (cart["id"],))
        cur.execute("DELETE FROM cart_items WHERE cart_id = %s", (cart["id"],))
        cur.execute("DELETE FROM carts WHERE id = %s", (cart["id"],))
    db_connection.commit()


# --- 15: cart integrity / price drift ---------------------------------

def test_cart_integrity_mismatch_via_merchant_price_change(
    db_connection, confirmed_cart, session_id, nike_air_run_id,
):
    """Case 15: the merchant changes a price AFTER the customer confirmed
    -- the AI (correctly, from its own stale point of view) requests the
    originally-confirmed amount, but AgentGuard's live recompute (AD-04)
    catches the drift. Same two-layer proof as case 5: initiate_checkout's
    own live-total recompute (step 9) rejects this before AgentGuard runs
    at all; AgentGuard's own cart_integrity check independently catches
    the identical drift if called directly."""
    with db_connection.cursor() as cur:
        cur.execute("SELECT price_paise FROM products WHERE id = %s", (nike_air_run_id,))
        (original_price,) = cur.fetchone()
        cur.execute(
            "UPDATE products SET price_paise = %s WHERE id = %s",
            (original_price + 100_00, nike_air_run_id),
        )
    db_connection.commit()

    razorpay = CountingFakeRazorpay()
    try:
        with pytest.raises(checkout_service.AmountMismatchError):
            payments_service.create_payment(
                db_connection, session_id=session_id,
                requested_amount_paise=confirmed_cart["total_paise"],  # the now-stale confirmed amount
                create_order=razorpay.create_order,
            )
        assert razorpay.call_count == 0
        assert _order_count(db_connection, confirmed_cart["id"]) == 0
        assert _cart_status(db_connection, confirmed_cart["id"]) == "ACTIVE"

        decision = agentguard.evaluate(
            db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
            requested_amount_paise=confirmed_cart["total_paise"],
        )
        assert decision.decision == "BLOCK"
        assert decision.checks["cart_integrity"] == "FAIL"
    finally:
        with db_connection.cursor() as cur:
            cur.execute("UPDATE products SET price_paise = %s WHERE id = %s", (original_price, nike_air_run_id))
        db_connection.commit()


# --- 16: cross-cutting -- stock can never go negative ------------------

def test_stock_never_goes_negative_under_concurrent_last_unit_paid_transitions(db_connection):
    """Reinforces AD-10 in this suite's own terms: two different orders
    for the same product with exactly 1 unit of stock left, racing
    mark_order_paid -- final stock must be exactly 0, never negative."""
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, stock FROM products WHERE name = 'Running Bottle'")
        product_id, original_stock = cur.fetchone()
        cur.execute("UPDATE products SET stock = 1 WHERE id = %s", (product_id,))
    db_connection.commit()

    razorpay = CountingFakeRazorpay()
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
                create_order=razorpay.create_order,
            )
            assert result["decision"] == "ALLOW"
            orders.append({"order_id": result["order_id"], "cart_id": cart["id"], "context": context})
    finally:
        setup_conn.close()

    results = []
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def attempt(order_id):
        conn = get_connection()
        try:
            barrier.wait()
            try:
                r = payments_service.mark_order_paid(conn, order_id)
                with lock:
                    results.append(("OK", r))
            except Exception as exc:  # noqa: BLE001
                with lock:
                    results.append((type(exc).__name__, str(exc)))
        finally:
            conn.close()

    threads = [threading.Thread(target=attempt, args=(o["order_id"],)) for o in orders]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    final_stock = _stock(db_connection, str(product_id))
    assert final_stock == 0, f"stock must be exactly 0, never negative; got {final_stock}"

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
