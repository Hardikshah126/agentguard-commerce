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

import logging

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from services.agentguard import evaluate as agentguard
from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.payments import razorpay_client

logger = logging.getLogger(__name__)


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


class PaymentVerificationError(Exception):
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
            "checks": decision.checks,
            "requested_amount_paise": decision.requested_amount_paise,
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
        "checks": decision.checks,
        "requested_amount_paise": decision.requested_amount_paise,
    }


def _get_order_or_raise(conn: psycopg.Connection, order_id: str) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT o.id, o.cart_id, o.confirmation_id, o.status, o.customer_id, "
            "o.razorpay_order_id, o.razorpay_payment_id, c.session_id "
            "FROM orders o JOIN carts c ON c.id = o.cart_id WHERE o.id = %s",
            (order_id,),
        )
        order = cur.fetchone()
    if order is None:
        raise OrderNotFoundError(f"no such order: {order_id}")
    return order


def _get_order_for_update(conn: psycopg.Connection, order_id: str) -> dict:
    """Same shape as _get_order_or_raise, but takes a row-level lock
    (`FOR UPDATE OF o` -- restricted to the orders row only, not the
    joined carts row) for the remainder of the current transaction. Used
    ONLY by mark_order_paid/mark_order_failed, at the exact point where
    the terminal-state check gates a real mutation -- this is what
    actually serializes two genuinely concurrent callers (e.g. a webhook
    and a synchronous /verify call, or Razorpay's own retry delivering
    the same webhook twice) racing to transition the SAME order.

    Under READ COMMITTED (Postgres's default, unchanged by this fix), a
    second transaction's SELECT ... FOR UPDATE on a row already locked by
    an uncommitted first transaction BLOCKS until that transaction ends,
    then re-reads the row's latest COMMITTED version -- not the stale
    pre-transition snapshot a plain SELECT would still return. That
    re-read is what makes the existing "if order.status in (PAID,
    FAILED): no-op" check actually correct under concurrency: before this
    fix, that check and the UPDATE that follows it were two separate
    unlocked statements, so two callers could both observe a non-terminal
    order and both proceed (empirically confirmed: double stock
    decrement, duplicate PAYMENT_SUCCESS audit rows -- see
    tests/payments/test_concurrency.py's same-order duplicate-transition
    tests).

    Deliberately NOT used by verify_and_mark_paid's or reconcile_order's
    OWN initial order fetch (still the plain _get_order_or_raise above)
    -- both of those do additional work before ever reaching a real
    mutation (a local checkout-signature computation, or a live Razorpay
    network call) that must not happen while holding a row lock --
    holding a DB lock across an external HTTP call is exactly the
    anti-pattern this module's own docstring already calls out for a
    different race (see the module docstring's "Concurrency note").
    The lock is acquired only at the actual mutation boundary, inside
    mark_order_paid/mark_order_failed themselves, which is also the only
    place it's needed: if reconcile_order's own unlocked pre-check is
    stale, the subsequent mark_order_paid/mark_order_failed call still
    correctly resolves to a safe no-op once it takes this lock -- the
    cost is at most one wasted-but-harmless Razorpay lookup, never a
    duplicate transition."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT o.id, o.cart_id, o.confirmation_id, o.status, o.customer_id, "
            "o.razorpay_order_id, o.razorpay_payment_id, c.session_id "
            "FROM orders o JOIN carts c ON c.id = o.cart_id WHERE o.id = %s FOR UPDATE OF o",
            (order_id,),
        )
        order = cur.fetchone()
    if order is None:
        raise OrderNotFoundError(f"no such order: {order_id}")
    return order


def _write_audit_log(
    conn: psycopg.Connection, *, session_id: str, actor: str, action: str,
    input: dict | None = None, decision: str | None = None, reason: str | None = None,
) -> None:
    """Append-only, per docs/data-model.md's audit_logs. Not committed here
    -- callers write this INSIDE the same transaction as the state change
    it's recording, so a rollback (e.g. mark_order_paid's stock-decrement
    failure) correctly undoes the audit row too, rather than leaving a
    log entry for a transition that didn't actually happen.

    `input` is a small, explicitly hand-built dict at every call site in
    this module (order_id, razorpay_payment_id, event_type, ...) -- never
    a raw request body, raw webhook payload, or anything containing a
    signature/secret/token field, so there is no generic redaction step
    to apply here (security.md section 4's redaction rule exists for
    logging arbitrary tool-call arguments, e.g. agent_actions -- not
    applicable to these fixed, narrow, hand-constructed dicts)."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO audit_logs (session_id, actor, action, input, decision, reason) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (session_id, actor, action, Jsonb(input) if input is not None else None, decision, reason),
        )


def mark_order_paid(
    conn: psycopg.Connection, order_id: str, *,
    razorpay_payment_id: str | None = None, actor: str = "SYSTEM",
) -> dict:
    """Deterministic, idempotent PAID transition. Does NOT call Razorpay --
    the caller (Day 8: a signature-verified webhook or synchronous verify
    step) is responsible for having already established that this order's
    payment genuinely succeeded; this function only applies the DB-side
    consequences of that outcome, atomically.

    Idempotent: PAID and FAILED are both terminal (data-model.md's orders
    section: "PAID and FAILED are terminal. A webhook or reconciliation
    result arriving for an order already in a terminal state is a no-op").
    Calling this on an already-PAID order is a pure no-op (does not
    re-decrement stock, does not re-write audit_logs). Calling it on an
    already-FAILED order is also a no-op -- nothing in data-model.md's
    legal-transitions list allows FAILED -> PAID, so this is treated as
    terminal/no-op rather than inventing a reversal transition.

    Stock decrement (AD-10): one atomic conditional UPDATE per cart line,
    `WHERE stock >= quantity`, all inside the SAME transaction as the
    order/cart/confirmation writes below -- this is the ONLY place in the
    codebase that ever writes products.stock. If ANY line's conditional
    UPDATE affects zero rows (oversold between confirm-time and pay-time,
    despite AgentGuard's earlier inventory check having passed), the whole
    transaction is rolled back: no partial decrement, order stays
    non-terminal, cart stays LOCKED, confirmation stays ACTIVE -- nothing
    is marked PAID for a purchase that can't actually be fulfilled.

    Day 8 additions (both optional, additive -- every Day 7 caller that
    doesn't pass them keeps working unchanged):
      razorpay_payment_id  recorded on the order row (COALESCE -- never
                           overwrites an already-set value with NULL) the
                           first time it's known, since this is the first
                           point in the whole flow anything ever learns
                           it. orders.razorpay_payment_id already existed
                           (Day 6 migration, UNIQUE) and was always NULL
                           until now.
      actor                who is responsible for this transition, for the
                           audit_logs row this function writes on a REAL
                           (non-no-op) transition -- payment-flow.md
                           section 6 step 7 names actor=RAZORPAY_WEBHOOK
                           for the webhook path specifically; the
                           synchronous verify path and reconciliation use
                           other values. Defaults to SYSTEM.

    Concurrency: the order row is fetched via _get_order_for_update (a
    FOR UPDATE lock, not a plain SELECT) precisely so that two genuinely
    concurrent callers for the SAME order_id cannot both pass the
    terminal-state check below before either commits -- the second caller
    blocks on the SELECT until the first's transaction ends, then
    correctly observes the already-terminal row and takes the no-op
    branch. See _get_order_for_update's docstring for the full reasoning
    and tests/payments/test_concurrency.py for the empirical proof."""
    order = _get_order_for_update(conn, order_id)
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
                "UPDATE orders SET status = 'PAID', updated_at = now(), "
                "razorpay_payment_id = COALESCE(%s, razorpay_payment_id) WHERE id = %s",
                (razorpay_payment_id, order_id),
            )
            cur.execute(
                "UPDATE carts SET status = 'CONVERTED', updated_at = now() WHERE id = %s",
                (order["cart_id"],),
            )
            cur.execute(
                "UPDATE customer_confirmations SET status = 'CONSUMED' WHERE id = %s",
                (order["confirmation_id"],),
            )
            _write_audit_log(
                conn, session_id=order["session_id"], actor=actor, action="PAYMENT_SUCCESS",
                input={"order_id": order_id, "razorpay_payment_id": razorpay_payment_id},
                decision="PAID",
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


def mark_order_failed(
    conn: psycopg.Connection, order_id: str, *,
    razorpay_payment_id: str | None = None, actor: str = "SYSTEM",
) -> dict:
    """Deterministic, idempotent FAILED transition. Never touches
    products.stock (nothing was ever decremented for a non-PAID order) and
    never consumes the confirmation (the customer may still retry with the
    same confirmation, if it's still ACTIVE/unexpired). Idempotent the
    same way as mark_order_paid: PAID and FAILED are both terminal, so
    calling this on either is a no-op -- in particular, an already-PAID
    order is never reversed to FAILED by this function. razorpay_payment_id
    and actor are the same Day 8 additions as mark_order_paid's -- see
    that function's docstring.

    Concurrency: same _get_order_for_update lock as mark_order_paid, for
    the identical reason -- including a concurrent mark_order_paid/
    mark_order_failed race against each other for the same order: both
    lock the same orders row, so whichever transaction commits first
    determines the terminal state, and the loser's re-read (after
    unblocking) correctly sees that terminal state and no-ops rather than
    applying a second, contradictory transition."""
    order = _get_order_for_update(conn, order_id)
    if order["status"] in ("PAID", "FAILED"):
        return {"status": order["status"], "changed": False}

    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE orders SET status = 'FAILED', updated_at = now(), "
                "razorpay_payment_id = COALESCE(%s, razorpay_payment_id) WHERE id = %s",
                (razorpay_payment_id, order_id),
            )
            cur.execute(
                "UPDATE carts SET status = 'ACTIVE', updated_at = now() "
                "WHERE id = %s AND status = 'LOCKED'",
                (order["cart_id"],),
            )
            _write_audit_log(
                conn, session_id=order["session_id"], actor=actor, action="PAYMENT_FAILED",
                input={"order_id": order_id, "razorpay_payment_id": razorpay_payment_id},
                decision="FAILED",
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {"status": "FAILED", "changed": True}


def get_order_by_razorpay_order_id(conn: psycopg.Connection, razorpay_order_id: str) -> dict | None:
    """The authoritative lookup for both the webhook handler and
    reconciliation (payment-flow.md section 6 step 4 / section 5 step 2)
    -- razorpay_order_id is UNIQUE-indexed (Day 6 migration), so this is a
    single indexed lookup, never a scan."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT o.id, o.cart_id, o.confirmation_id, o.status, o.customer_id, "
            "o.razorpay_order_id, o.razorpay_payment_id, c.session_id "
            "FROM orders o JOIN carts c ON c.id = o.cart_id WHERE o.razorpay_order_id = %s",
            (razorpay_order_id,),
        )
        return cur.fetchone()


def verify_and_mark_paid(
    conn: psycopg.Connection, *, order_id: str, session_id: str,
    razorpay_payment_id: str, razorpay_signature: str,
) -> dict:
    """POST /payments/{order_id}/verify's core logic (payment-flow.md
    step 8a) -- the SYNCHRONOUS path, a DIFFERENT mechanism from the
    webhook (see razorpay_client.py's module docstring for the exact
    distinction).

    Ownership: re-verified independently via the order's own cart
    (cart_service.get_cart re-raises CartOwnershipError/CartNotFoundError
    if this session doesn't own it -- the same "service layer enforces it
    too" pattern used everywhere else in this codebase, not a new check
    invented here) -- never trusted from session_id alone without
    checking the resource it's touching actually belongs to it (AD-09).

    Verifies the Razorpay CHECKOUT signature using the order's OWN STORED
    razorpay_order_id (never a client-supplied one) plus the
    client-supplied razorpay_payment_id/razorpay_signature (which
    legitimately originate from Razorpay's own checkout.js callback in the
    customer's browser -- attacker-observable, but only verifiable by
    someone holding RAZORPAY_KEY_SECRET). Only on a verified signature does
    this call mark_order_paid() -- an invalid signature makes ZERO state
    changes: no PAID, no stock decrement, no confirmation consumed."""
    order = _get_order_or_raise(conn, order_id)
    cart_service.get_cart(conn, order["cart_id"], session_id)  # ownership check

    if not order["razorpay_order_id"]:
        raise PaymentVerificationError("order has no Razorpay order to verify against")

    verified = razorpay_client.verify_checkout_signature(
        razorpay_order_id=order["razorpay_order_id"],
        razorpay_payment_id=razorpay_payment_id,
        razorpay_signature=razorpay_signature,
    )
    if not verified:
        raise PaymentVerificationError("payment signature verification failed")

    return mark_order_paid(
        conn, order_id, razorpay_payment_id=razorpay_payment_id, actor="CUSTOMER",
    )


def process_webhook_event(conn: psycopg.Connection, event: dict) -> dict:
    """The verified-webhook business logic (payment-flow.md section 6,
    steps 3-8). The caller (apps/api/routes/webhooks.py) is responsible
    for having ALREADY verified the HMAC signature over the raw body
    BEFORE this function is ever called -- this function trusts its
    `event` argument completely, which is only safe because of that
    precondition.

    Never creates an order from a webhook alone (payment-flow.md step 4)
    -- an event for an unrecognized razorpay_order_id is logged and
    ignored, not treated as an error (a webhook retry storm must not
    produce a 5xx that makes Razorpay think something is wrong on our
    end -- the route still returns 200 for this case, see that route's
    docstring). Reuses mark_order_paid/mark_order_failed exactly as Day 7
    built them, unmodified in their transition logic -- their own
    idempotency (no-op on an already-terminal order) IS this function's
    duplicate-webhook protection; nothing here reimplements it or adds a
    separate webhook-specific idempotency table."""
    event_type = event.get("event")
    try:
        payment_entity = event["payload"]["payment"]["entity"]
        razorpay_order_id = payment_entity["order_id"]
        razorpay_payment_id = payment_entity["id"]
    except (KeyError, TypeError):
        logger.warning("webhook event missing expected payment fields (event_type=%s)", event_type)
        return {"handled": False, "reason": "malformed_payload"}

    order = get_order_by_razorpay_order_id(conn, razorpay_order_id)
    if order is None:
        logger.warning(
            "webhook event for unknown razorpay_order_id=%s (event_type=%s, "
            "razorpay_payment_id=%s) -- no local order found, ignoring",
            razorpay_order_id, event_type, razorpay_payment_id,
        )
        return {"handled": False, "reason": "order_not_found"}

    order_id = str(order["id"])
    if event_type == "payment.captured":
        result = mark_order_paid(
            conn, order_id, razorpay_payment_id=razorpay_payment_id, actor="RAZORPAY_WEBHOOK",
        )
    elif event_type == "payment.failed":
        result = mark_order_failed(
            conn, order_id, razorpay_payment_id=razorpay_payment_id, actor="RAZORPAY_WEBHOOK",
        )
    else:
        logger.info("webhook event_type=%s not handled, ignoring", event_type)
        return {"handled": False, "reason": "unhandled_event_type", "event_type": event_type}

    return {"handled": True, "order_id": order_id, **result}


def _mark_unknown(conn: psycopg.Connection, order_id: str) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE orders SET status = 'UNKNOWN', updated_at = now() "
            "WHERE id = %s AND status NOT IN ('PAID', 'FAILED')",
            (order_id,),
        )
        return cur.rowcount > 0


def reconcile_order(conn: psycopg.Connection, order_id: str) -> dict:
    """UNKNOWN-state reconciliation (payment-flow.md section 5). A single
    reconciliation attempt: queries Razorpay directly using the order's
    OWN stored razorpay_order_id (never a client-supplied one, and never
    a second Razorpay.create_order call -- no new order is ever created
    for the same attempt, per that section's explicit requirement), and
    applies a definitive outcome via mark_order_paid/mark_order_failed if
    Razorpay's answer is conclusive, or marks/leaves the order UNKNOWN if
    it is still ambiguous (no payment recorded yet) or Razorpay itself is
    unreachable.

    Only a `captured` payment counts as definitively PAID -- matching the
    one webhook event this project's docs actually name
    (payment.captured); an `authorized`-but-not-yet-captured payment is
    left ambiguous rather than treated as a success. Safe to call
    repeatedly: every call is independent and idempotent via
    mark_order_paid/mark_order_failed's own idempotency. This function
    does NOT implement a bounded-retry loop or scheduler itself --
    payment-flow.md notes the retry/backoff wrapper "can be a synchronous
    retry-with-backoff inside the same request for MVP, or a small
    background job"; building that trigger is explicitly Day 9+ scope
    (see the Day 8 report), not this function's job. Every attempt is
    logged to audit_logs (actor=SYSTEM, action=PAYMENT_RECONCILIATION),
    per that section's step 4 -- as its own row, distinct from the
    PAYMENT_SUCCESS/PAYMENT_FAILED row mark_order_paid/mark_order_failed
    write when the outcome is definitive, since "we attempted to
    reconcile this order" and "this order was marked paid/failed" are
    different facts."""
    order = _get_order_or_raise(conn, order_id)
    if order["status"] in ("PAID", "FAILED"):
        return {"status": order["status"], "changed": False, "reconciliation": "already_terminal"}

    if not order["razorpay_order_id"]:
        raise PaymentVerificationError("order has no razorpay_order_id -- nothing to reconcile against")

    try:
        payments = razorpay_client.fetch_order_payments(order["razorpay_order_id"])
    except Exception as exc:
        _mark_unknown(conn, order_id)
        result = {"status": "UNKNOWN", "changed": True}
        outcome, reason, reconciliation = (
            "UNKNOWN", f"Razorpay unreachable: {type(exc).__name__}", "razorpay_unreachable",
        )
    else:
        captured = [p for p in payments if p.get("status") == "captured"]
        definitively_failed = [p for p in payments if p.get("status") == "failed"]

        if captured:
            result = mark_order_paid(
                conn, order_id, razorpay_payment_id=captured[0]["id"], actor="SYSTEM",
            )
            outcome, reason, reconciliation = "PAID", None, "razorpay_confirmed_paid"
        elif definitively_failed:
            result = mark_order_failed(
                conn, order_id, razorpay_payment_id=definitively_failed[0]["id"], actor="SYSTEM",
            )
            outcome, reason, reconciliation = "FAILED", None, "razorpay_confirmed_failed"
        else:
            _mark_unknown(conn, order_id)
            result = {"status": "UNKNOWN", "changed": True}
            outcome, reason, reconciliation = (
                "UNKNOWN", "no definitive payment found yet", "no_definitive_payment_yet",
            )

    _write_audit_log(
        conn, session_id=order["session_id"], actor="SYSTEM", action="PAYMENT_RECONCILIATION",
        input={"order_id": order_id, "razorpay_order_id": order["razorpay_order_id"]},
        decision=outcome, reason=reason,
    )
    conn.commit()

    return {**result, "reconciliation": reconciliation}


def reconcile_order_for_session(conn: psycopg.Connection, *, order_id: str, session_id: str) -> dict:
    """Day 10: reconcile_order()'s production trigger -- POST
    /orders/{order_id}/reconcile (payment-flow.md section 5). Everything
    below this docstring is auth/ownership plumbing; reconcile_order()
    itself is called unmodified, exactly as tests/payments/
    test_reconciliation.py already exercises it directly.

    Why a dedicated endpoint rather than folding this into
    verify_and_mark_paid's invalid-signature branch (the other option
    considered): an invalid checkout signature is NOT the "genuinely
    ambiguous Razorpay response" payment-flow.md section 5 describes --
    it is a deterministic, purely local HMAC check (razorpay_client.py's
    own docstring: "involves no network call to Razorpay at all"), and
    this codebase already has a deliberate, tested security invariant
    that an invalid/forged signature causes NO state change whatsoever
    (tests/api/test_payments.py::test_verify_with_invalid_signature_makes_no_state_change
    -- order stays PENDING_PAYMENT, cart stays LOCKED, stock untouched).
    Routing a failed signature check into a live Razorpay lookup would
    silently change that invariant (an attacker-supplied garbage
    signature would now trigger a state-changing side effect) -- exactly
    the kind of silent reinterpretation Day 10's own instructions say to
    avoid. This module's actual ambiguous case -- Razorpay's
    create_order() call itself timing out -- already has its own handling
    (RazorpayOrderCreationError, no order row is ever created for that
    attempt) and there is nothing to reconcile in that case: no order_id
    exists yet. A dedicated, explicitly-authenticated endpoint is
    therefore the smallest change that gives reconcile_order() a real
    caller without touching either of those two already-correct, already-
    tested behaviors.

    Same ownership pattern as verify_and_mark_paid immediately above:
    resolve the order, then re-verify that the calling session's cart
    actually owns it via cart_service.get_cart (raises
    CartOwnershipError/CartNotFoundError -- caught by
    apps/api/routes/payments.py's existing _handle_payment_errors,
    unchanged) BEFORE ever touching Razorpay or reconcile_order's own
    state-changing logic. No new auth model (AD-09 / Day 10 invariant
    #14) -- this is the exact same bearer-token-then-ownership-check used
    by every other session-scoped endpoint in this codebase."""
    order = _get_order_or_raise(conn, order_id)
    cart_service.get_cart(conn, order["cart_id"], session_id)  # ownership check
    return reconcile_order(conn, order_id)
