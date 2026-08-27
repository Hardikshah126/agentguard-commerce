"""POST /payments/create's actual orchestration logic (Day 6) -- "the only
door" (architecture.md section 1/5, AD-01/AD-02).

create_payment() is called from exactly two places: apps/api/routes/
payments.py's HTTP handler, and services/agent/tools.py's
execute_request_payment (the ONLY AI tool that can reach this function --
see that module's docstring). Both call this SAME function, not two
separate implementations, so "there is exactly one endpoint that can cause
money to move" (AD-02) is a real code-level fact, not just a convention
both call sites happen to follow.

Flow:
  resolve session's active cart
  -> initiate_checkout() (Day 5, reused unchanged -- ownership, cart
     validity, stock, confirmation existence/ownership/expiry/version/
     amount, all pre-lock, fast-fail)
  -> atomically lock the cart (ACTIVE -> LOCKED; a conditional UPDATE, not
     a SELECT-then-UPDATE -- see _lock_cart)
  -> AgentGuard.evaluate() (in-process, deterministic; writes
     guard_decisions with the UNIQUE idempotency_key as the real
     concurrency referee -- AD-07)
  -> BLOCK: release the cart to ACTIVE, no Razorpay call, no orders row.
  -> ALLOW: services/payments/razorpay_client.create_order() using
     AgentGuard's authoritative_amount_paise -- NEVER requested_amount_paise
     -- then an orders row (PENDING_PAYMENT). Cart stays LOCKED.

Concurrency note: the guard_decisions INSERT (inside evaluate()) is its
own committed transaction, deliberately NOT held open across the Razorpay
HTTP call that follows it -- holding a DB transaction across an external
network call is bad practice on its own, and AD-07's actual enforceable
guarantee ("duplicate concurrent requests cannot both proceed") comes from
the idempotency_key UNIQUE constraint at insert time, not from transaction
span. The residual gap this leaves -- a second request racing in the thin
window between "ALLOW committed" and "orders row inserted" -- is handled
defensively below (see the confirmation_id check) and documented as a
remaining issue in the Day 6 report; closing it fully would need a UNIQUE
constraint on orders.guard_decision_id, which docs/data-model.md does not
specify, so it is not added here. The Day 6 -> Day 7 audit fired this
exact race with real concurrent threads against the live database and
confirmed it resolves safely (zero duplicate orders, zero duplicate
Razorpay calls) -- see tests/payments/test_concurrency.py for the
persisted version of that experiment.

Day 7 adds mark_order_paid() and mark_order_failed(): deterministic,
idempotent order-outcome transitions. Neither calls Razorpay -- both
assume the caller has ALREADY separately determined the real outcome
(Day 8's job, via a verified webhook or synchronous verify call); these
functions only apply that outcome's DB-side consequences atomically.
mark_order_paid() is the ONLY place in the codebase that ever writes
products.stock (AD-10's atomic conditional decrement, one UPDATE per cart
line, in the same transaction as the PAID/CONVERTED/CONSUMED writes).
Deliberately NOT exposed via any new HTTP route in Day 7: architecture.md
names exactly one synchronous transition mechanism
(POST /payments/{order_id}/verify, payment-flow.md step 8a) and it
requires verifying a Razorpay-issued signature to be safe -- building that
route without the verification step would be exactly the "client-controlled
payment status" vulnerability this codebase's own security review checks
for, and building the verification itself is adjacent enough to "webhook
signature verification" that Day 7's explicit exclusion of that covers it
in spirit too. mark_order_paid/mark_order_failed are the complete Day 7
deliverable as plain, directly-callable, fully-tested service functions --
"exercised" by tests now, and callable unchanged by whatever verified
caller Day 8 builds.
"""

import psycopg
from psycopg.rows import dict_row

from services.agentguard import evaluate as agentguard
from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.payments import razorpay_client


class NoActiveCartError(Exception):
    pass


class CartLockConflictError(Exception):
    pass


class RazorpayOrderCreationError(Exception):
    pass


class OrderNotFoundError(Exception):
    pass


class StockDecrementFailedError(Exception):
    pass


def _get_merchant(conn: psycopg.Connection) -> dict:
    # Single-merchant MVP convention, matching every other service
    # module's own copy of this lookup (services/cart/service.py,
    # services/session/service.py) rather than a shared cross-module helper.
    # razorpay_key_id is the PUBLISHABLE key only (security.md section 3 --
    # not secret by Razorpay's own design) -- this is the only value from
    # this row this module ever returns to a caller.
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT id, razorpay_key_id FROM merchants ORDER BY created_at LIMIT 1"
        )
        row = cur.fetchone()
    if row is None:
        raise RuntimeError("No merchant found. Has database/seed/seed_day1.py been run?")
    return row


def _lock_cart(conn: psycopg.Connection, cart_id: str) -> None:
    """Atomic, race-safe: a conditional UPDATE, not a SELECT-then-UPDATE.
    Two near-simultaneous payment attempts on the same cart race for this
    single UPDATE; only one can match `status = 'ACTIVE'` and flip it to
    LOCKED. The loser's rowcount is 0 and it fails cleanly here, before
    ever reaching AgentGuard -- it never gets a chance to race the winner
    on the idempotency_key insert either, since it never gets that far."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE carts SET status = 'LOCKED', updated_at = now() "
            "WHERE id = %s AND status = 'ACTIVE'",
            (cart_id,),
        )
        locked = cur.rowcount
    if locked == 0:
        conn.rollback()
        raise CartLockConflictError(
            "cart is not available for checkout right now "
            "(a payment attempt may already be in progress)"
        )
    conn.commit()


def _release_cart(conn: psycopg.Connection, cart_id: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE carts SET status = 'ACTIVE', updated_at = now() "
            "WHERE id = %s AND status = 'LOCKED'",
            (cart_id,),
        )
    conn.commit()


def _get_order_for_guard_decision(conn: psycopg.Connection, guard_decision_id: str) -> dict | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT id, cart_id, amount_paise, currency, status, razorpay_order_id "
            "FROM orders WHERE guard_decision_id = %s",
            (guard_decision_id,),
        )
        return cur.fetchone()


def create_payment(
    conn: psycopg.Connection,
    *,
    session_id: str,
    requested_amount_paise: int,
    idempotency_ref: str | None = None,  # currently inert -- see module docstring
    create_order=None,
) -> dict:
    """Returns a plain dict, discriminated by "decision": "ALLOW" | "BLOCK"
    -- matching this codebase's convention of services returning dicts and
    the API layer (apps/api/schemas/payments.py) validating them into
    typed responses. `create_order` is injectable so callers (this
    module's own tests, and nothing else) can avoid the real network
    without touching this function's logic.

    Defaults to None, resolved to razorpay_client.create_order INSIDE the
    function body (Day 7 fix) rather than as `create_order=
    razorpay_client.create_order` in the signature -- a signature default
    is evaluated exactly once, at module-import time, and permanently
    binds to whatever razorpay_client.create_order was at that moment.
    monkeypatch.setattr(razorpay_client, "create_order", fake) run by a
    test AFTER import therefore never takes effect on that bound default:
    every call still silently reaches the real function, and therefore
    the real Razorpay network, defeating the mock entirely. Confirmed live
    in this exact codebase (Day 7 audit): tests/agent/test_tools.py's and
    tests/agent/test_orchestrator.py's request_payment tests used exactly
    this (broken) monkeypatch pattern and were silently hitting the real
    Razorpay Test Mode API on every run. Resolving the default inside the
    function body re-reads the module attribute on every call, which is
    what makes monkeypatch actually work."""
    if create_order is None:
        create_order = razorpay_client.create_order

    # get_current_cart (not get_active_cart): a duplicate/retried request
    # for a cart this SAME session already locked must still find it --
    # see that function's docstring.
    cart = cart_service.get_current_cart(conn, session_id)
    if cart is None:
        raise NoActiveCartError("there is no cart for this session")
    cart_id = cart["id"]

    # If the cart is still ACTIVE, this is a fresh attempt: run the
    # pre-lock precondition gate (reused exactly as Day 5 built it, not
    # reimplemented) and acquire the lock ourselves. If it's already
    # LOCKED, this is a duplicate/retry for an attempt this SAME session
    # already has in flight or already decided -- initiate_checkout()
    # would wrongly reject a LOCKED cart (it only accepts ACTIVE), so we
    # skip straight to AgentGuard, whose idempotency check will find the
    # existing guard_decisions row (if the original finished) and return
    # it, or race safely against the still-in-flight original (see
    # evaluate()'s UniqueViolation handling) -- never re-running the full
    # gate a second time. Any other status (CONVERTED/ABANDONED) is a
    # real conflict, not a retry.
    we_locked_it = False
    if cart["status"] == "ACTIVE":
        checkout_service.initiate_checkout(conn, cart_id=cart_id, session_id=session_id)
        _lock_cart(conn, cart_id)
        we_locked_it = True
    elif cart["status"] != "LOCKED":
        raise CartLockConflictError(f"cart is not available for checkout (status={cart['status']})")

    try:
        decision = agentguard.evaluate(
            conn, session_id=session_id, cart_id=cart_id,
            requested_amount_paise=requested_amount_paise,
        )
    except Exception:
        # Never leave a cart stuck LOCKED because of an unexpected error
        # inside evaluation itself (as opposed to a legitimate BLOCK,
        # handled below) -- but only release a lock THIS call acquired; a
        # duplicate call that found the cart already LOCKED must not
        # release a lock some other, possibly still-in-flight, request
        # owns.
        if we_locked_it:
            _release_cart(conn, cart_id)
        raise

    if decision.decision == "BLOCK":
        if we_locked_it:
            _release_cart(conn, cart_id)
        return {
            "decision": "BLOCK",
            "checks": decision.checks,
            "reasons": decision.reasons,
            "expected_amount_paise": decision.authoritative_amount_paise,
            "requested_amount_paise": decision.requested_amount_paise,
        }

    merchant = _get_merchant(conn)

    # ALLOW. A true duplicate of an already-completed ALLOW returns the
    # existing order untouched -- no second Razorpay call, ever (AD-07).
    existing_order = _get_order_for_guard_decision(conn, decision.id)
    if existing_order is not None:
        return {
            "decision": "ALLOW",
            "order_id": str(existing_order["id"]),
            "razorpay_order_id": existing_order["razorpay_order_id"],
            "amount_paise": existing_order["amount_paise"],
            "currency": existing_order["currency"],
            "razorpay_key_id": merchant["razorpay_key_id"],
        }

    if decision.confirmation_id is None:
        # Narrow residual race: a duplicate request arrived in the thin
        # window between this decision's ALLOW being committed by another
        # request and that request finishing its own order insert (see
        # module docstring). Fail safely rather than violate
        # orders.confirmation_id NOT NULL -- the cart stays LOCKED, since
        # the original, still-in-flight request owns completing it.
        raise RazorpayOrderCreationError(
            "a payment for this cart is already being created -- please retry shortly"
        )

    try:
        razorpay_order = create_order(
            amount_paise=decision.authoritative_amount_paise,
            currency="INR",
            receipt=decision.idempotency_key,
        )
    except Exception as exc:
        _release_cart(conn, cart_id)
        raise RazorpayOrderCreationError(f"Razorpay order creation failed: {exc}") from exc

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            INSERT INTO orders
                (merchant_id, customer_id, cart_id, confirmation_id, guard_decision_id,
                 amount_paise, currency, status, razorpay_order_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'PENDING_PAYMENT', %s)
            RETURNING id, cart_id, amount_paise, currency, status, razorpay_order_id
            """,
            (
                merchant["id"], decision.customer_id, cart_id, decision.confirmation_id,
                decision.id, decision.authoritative_amount_paise, "INR", razorpay_order["id"],
            ),
        )
        order_row = cur.fetchone()
    conn.commit()

    return {
        "decision": "ALLOW",
        "order_id": str(order_row["id"]),
        "razorpay_order_id": order_row["razorpay_order_id"],
        "amount_paise": order_row["amount_paise"],
        "currency": order_row["currency"],
        "razorpay_key_id": merchant["razorpay_key_id"],
    }


def _get_order_or_raise(conn: psycopg.Connection, order_id: str) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT id, cart_id, confirmation_id, status FROM orders WHERE id = %s",
            (order_id,),
        )
        order = cur.fetchone()
    if order is None:
        raise OrderNotFoundError(f"no such order: {order_id}")
    return order


def mark_order_paid(conn: psycopg.Connection, order_id: str) -> dict:
    """Deterministic, idempotent PAID transition. Does NOT call Razorpay --
    the caller (Day 8: a signature-verified webhook or synchronous verify
    step) is responsible for having already established that this order's
    payment genuinely succeeded; this function only applies the DB-side
    consequences of that outcome, atomically.

    Idempotent: PAID and FAILED are both terminal (data-model.md's orders
    section: "PAID and FAILED are terminal. A webhook or reconciliation
    result arriving for an order already in a terminal state is a no-op").
    Calling this on an already-PAID order is a pure no-op (does not
    re-decrement stock). Calling it on an already-FAILED order is also a
    no-op -- nothing in data-model.md's legal-transitions list allows
    FAILED -> PAID, so this is treated as terminal/no-op rather than
    inventing a reversal transition.

    Stock decrement (AD-10): one atomic conditional UPDATE per cart line,
    `WHERE stock >= quantity`, all inside the SAME transaction as the
    order/cart/confirmation writes below -- this is the ONLY place in the
    codebase that ever writes products.stock. If ANY line's conditional
    UPDATE affects zero rows (oversold between confirm-time and pay-time,
    despite AgentGuard's earlier inventory check having passed), the whole
    transaction is rolled back: no partial decrement, order stays
    non-terminal, cart stays LOCKED, confirmation stays ACTIVE -- nothing
    is marked PAID for a purchase that can't actually be fulfilled."""
    order = _get_order_or_raise(conn, order_id)
    if order["status"] in ("PAID", "FAILED"):
        return {"status": order["status"], "changed": False}

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT ci.product_id, ci.quantity, p.name FROM cart_items ci "
            "JOIN products p ON p.id = ci.product_id WHERE ci.cart_id = %s",
            (order["cart_id"],),
        )
        items = cur.fetchall()

    try:
        with conn.cursor() as cur:
            for item in items:
                cur.execute(
                    "UPDATE products SET stock = stock - %s WHERE id = %s AND stock >= %s",
                    (item["quantity"], item["product_id"], item["quantity"]),
                )
                if cur.rowcount == 0:
                    raise StockDecrementFailedError(
                        f"insufficient stock for '{item['name']}' at payment time "
                        f"(requested {item['quantity']})"
                    )

            cur.execute(
                "UPDATE orders SET status = 'PAID', updated_at = now() WHERE id = %s",
                (order_id,),
            )
            cur.execute(
                "UPDATE carts SET status = 'CONVERTED', updated_at = now() WHERE id = %s",
                (order["cart_id"],),
            )
            cur.execute(
                "UPDATE customer_confirmations SET status = 'CONSUMED' WHERE id = %s",
                (order["confirmation_id"],),
            )
        conn.commit()
    except Exception:
        # Rolls back EVERY write above, including any stock decrements
        # already applied earlier in this same loop -- nothing commits
        # until the single conn.commit() at the end, so a failure on cart
        # line 3 of 5 correctly undoes lines 1-2 as well, not just line 3.
        conn.rollback()
        raise

    return {"status": "PAID", "changed": True}


def mark_order_failed(conn: psycopg.Connection, order_id: str) -> dict:
    """Deterministic, idempotent FAILED transition. Never touches
    products.stock (nothing was ever decremented for a non-PAID order) and
    never consumes the confirmation (the customer may still retry with the
    same confirmation, if it's still ACTIVE/unexpired). Idempotent the
    same way as mark_order_paid: PAID and FAILED are both terminal, so
    calling this on either is a no-op -- in particular, an already-PAID
    order is never reversed to FAILED by this function."""
    order = _get_order_or_raise(conn, order_id)
    if order["status"] in ("PAID", "FAILED"):
        return {"status": order["status"], "changed": False}

    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE orders SET status = 'FAILED', updated_at = now() WHERE id = %s",
                (order_id,),
            )
            cur.execute(
                "UPDATE carts SET status = 'ACTIVE', updated_at = now() "
                "WHERE id = %s AND status = 'LOCKED'",
                (order["cart_id"],),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {"status": "FAILED", "changed": True}
