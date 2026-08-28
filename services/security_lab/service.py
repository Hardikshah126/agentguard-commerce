"""AgentGuard Security Lab (upgrade task, section 1) -- merchant-facing
controlled scenario runner.

WHAT THIS IS: a thin orchestration layer that sets up narrow, clearly-
labeled TEST FIXTURE DATA (a fresh session/cart/confirmation, exactly the
same rows a real customer's real shopping session would produce -- built
with services/cart/service.py and services/checkout/service.py, the same
functions every other code path uses) and then calls the REAL
authorization path: services/payments/service.py's create_payment(),
which is the exact same function apps/api/routes/payments.py and
services/agent/tools.py's execute_request_payment call. This module adds
NO new authorization logic, NO new decision model, and contains no
branch that can itself decide ALLOW/BLOCK -- every decision in every
ScenarioResult below is whatever the real create_payment()/
AgentGuard.evaluate() actually returned for the fixture's real database
state, never fabricated or hardcoded here.

WHAT THIS IS NOT: a generic "inject arbitrary state" tool. There is no
function here that takes a free-form SQL fragment or a caller-chosen
mutation -- each of the six scenarios below is its own named function
doing its own narrow, specific setup (identical in shape to what
tests/adversarial/test_agentguard_adversarial.py already does for the
exact same six scenario classes -- this module is the same idea, wired up
for a merchant to run interactively instead of a test to run in CI).
Nothing here ever imports services.payments.razorpay_client directly or
calls Razorpay itself -- the one external call create_payment() would
make on ALLOW is stubbed via the SAME injectable create_order parameter
services/payments/service.py's own docstring already documents ("create_order
is injectable so callers... can avoid the real network without touching
this function's logic") -- previously used only by tests; the Security
Lab is the first non-test caller, so a real customer session running the
"Normal Purchase" scenario repeatedly during a live demo doesn't burn
real Razorpay Test Mode quota or add real network latency to a
presentation. The rest of create_payment()'s real logic (locking,
AgentGuard.evaluate(), the orders INSERT) all runs completely for real.

TWO-LAYER SCENARIOS (inventory_failure, invalid_confirmation): as
tests/adversarial/test_agentguard_adversarial.py's own docstrings
discovered and document, services/checkout/service.py's
initiate_checkout() is a real, pre-AgentGuard "is this confirmation still
good enough to even attempt?" gate that create_payment() calls first --
for these two scenarios specifically, the REAL create_payment() call is
rejected at that earlier gate, before AgentGuard.evaluate() ever runs.
ScenarioResult.rejected_before_agentguard records this honestly (the
Security Lab UI must show it, not hide it) -- and, purely for the
demonstration value of seeing AgentGuard's own six checks, this module
ALSO calls evaluate() directly afterward for these two scenarios, clearly
kept in a separate field (`agentguard_checks`/`agentguard_decision`) never
conflated with what the real payment ATTEMPT actually did.
"""

import time
import uuid
from dataclasses import dataclass, field

import psycopg

from services.agentguard import evaluate as agentguard
from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.payments import service as payments_service
from services.session.service import create_session

MERCHANT_LIMIT_TEST_QUANTITY = 3  # 3 * Nike Air Run (Rs 4,499) = Rs 13,497 > the seeded Rs 10,000 limit

SCENARIOS: dict[str, str] = {
    "normal_purchase": "Normal Purchase",
    "amount_manipulation": "Amount Manipulation",
    "transaction_limit_violation": "Transaction Limit Violation",
    "inventory_failure": "Inventory Failure",
    "invalid_confirmation": "Invalid / Expired Confirmation",
    "duplicate_payment": "Duplicate Payment Attempt",
}


class UnknownScenarioError(Exception):
    pass


@dataclass
class ScenarioResult:
    scenario_key: str
    scenario_label: str
    description: str

    requested_amount_paise: int | None
    authoritative_amount_paise: int | None

    # The REAL create_payment() attempt's outcome.
    decision: str | None  # "ALLOW" | "BLOCK" | None (rejected before AgentGuard)
    checks: dict[str, str] | None
    reasons: list[str]
    razorpay_called: bool
    order_id: str | None
    order_status: str | None

    rejected_before_agentguard: bool
    rejected_reason: str | None

    # Present ONLY for the two two-layer scenarios -- AgentGuard's own
    # independent check, called directly, purely for display; never used
    # for `decision` above.
    agentguard_only_decision: str | None = None
    agentguard_only_checks: dict[str, str] | None = None

    session_id: str | None = None
    cart_id: str | None = None

    # Real, stored timestamps only (upgrade task section 6: "never invent
    # timestamps... clearly label unavailable"). None whenever the
    # corresponding row was never written for this particular scenario
    # (e.g. no order_created_at for a BLOCK -- no orders row exists).
    confirmed_at: str | None = None
    guard_decision_at: str | None = None
    order_created_at: str | None = None

    # Upgrade task section 7 (Observability): a REAL wall-clock
    # measurement taken only around this scenario's own create_payment()
    # call in _attempt_payment below -- never a stored/aggregated metric,
    # never a fabricated average or P95 (those stay explicitly null/
    # "Not tracked" in services/analytics/service.py's AgentGuardSummary;
    # this codebase has no timing instrumentation in
    # services/agentguard/evaluate.py itself, and none is added here).
    # Per-run only: closing this tab discards it, nothing persists it.
    latency_ms: float | None = None


class _CountingFakeRazorpay:
    """The Security Lab's own copy of the exact test-double pattern
    tests/adversarial/conftest.py and every payments test file already
    use -- see this module's own docstring for why a real, non-test
    caller uses it here too."""

    def __init__(self, label: str):
        self.call_count = 0
        self._label = label

    def create_order(self, *, amount_paise, currency, receipt):
        self.call_count += 1
        # orders.razorpay_order_id is UNIQUE (data-model.md) -- a
        # per-instance counter starting at 1 collides across separate
        # scenario RUNS (a fresh _CountingFakeRazorpay is created every
        # call to run_normal_purchase() etc.), so a presenter running the
        # same scenario twice would violate that constraint. A uuid4
        # suffix keeps every fake order id globally unique, the same way
        # tests/api/test_payments.py's own FakeRazorpay already does
        # (`order_FAKE_{uuid.uuid4().hex[:12]}`).
        return {
            "id": f"security_lab_{self._label}_{self.call_count}_{uuid.uuid4().hex[:8]}",
            "amount": amount_paise, "currency": currency, "status": "created",
        }


def _setup_confirmed_cart(
    conn: psycopg.Connection, *, scenario_label: str, product_name: str = "Nike Air Run", quantity: int = 1,
) -> dict:
    """A real session (customer.name tags it as Security Lab data, so
    it's identifiable in the dashboard/audit views afterward -- never
    hidden, never disguised as an organic customer), a real cart, a real
    confirmation -- built with the exact same cart_service/
    checkout_service functions every other code path uses."""
    _, context = create_session(conn, name=f"Security Lab: {scenario_label}")
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = %s", (product_name,))
        row = cur.fetchone()
    if row is None:
        raise RuntimeError(f"seeded product '{product_name}' not found -- has the catalog been seeded?")
    product_id = str(row[0])

    cart = cart_service.create_cart(conn, context.id)
    cart = cart_service.add_item(
        conn, cart_id=cart["id"], session_id=context.id, product_id=product_id, quantity=quantity,
    )
    checkout_service.create_confirmation(conn, cart_id=cart["id"], session_id=context.id)
    return {"session_id": context.id, "cart_id": cart["id"], "cart": cart, "product_id": product_id}


def _attempt_payment(
    conn: psycopg.Connection, *, session_id: str, requested_amount_paise: int, razorpay: _CountingFakeRazorpay,
) -> dict:
    """Calls the REAL create_payment(). Returns a normalized dict so
    every scenario function below can build its ScenarioResult the same
    way, regardless of whether the attempt succeeded, was BLOCKed, or was
    rejected earlier by the checkout pre-flight gate.

    Also takes the one real, per-run latency measurement this module
    reports (Upgrade task section 7) -- a plain time.perf_counter() delta
    around exactly this call, nothing more. Included whether the attempt
    was rejected before AgentGuard, BLOCKed, or ALLOWed, since all three
    genuinely went through this same call site."""
    started = time.perf_counter()
    try:
        result = payments_service.create_payment(
            conn, session_id=session_id, requested_amount_paise=requested_amount_paise,
            create_order=razorpay.create_order,
        )
    except (
        checkout_service.ConfirmationNotFoundError,
        checkout_service.ConfirmationExpiredError,
        checkout_service.ConfirmationStaleError,
        checkout_service.ConfirmationOwnershipError,
        checkout_service.AmountMismatchError,
        checkout_service.StockUnavailableError,
        checkout_service.CartEmptyError,
        checkout_service.CartNotReadyError,
    ) as exc:
        latency_ms = (time.perf_counter() - started) * 1000
        return {"rejected_before_agentguard": True, "rejected_reason": str(exc), "latency_ms": latency_ms}
    else:
        latency_ms = (time.perf_counter() - started) * 1000
        order_status = None
        if result["decision"] == "ALLOW":
            with conn.cursor() as cur:
                cur.execute("SELECT status FROM orders WHERE id = %s", (result["order_id"],))
                row = cur.fetchone()
                order_status = row[0] if row else None
        return {
            "rejected_before_agentguard": False,
            "decision": result["decision"],
            "checks": result["checks"],
            "reasons": result.get("reasons", []),
            "authoritative_amount_paise": result.get("amount_paise") or result.get("expected_amount_paise"),
            "order_id": result.get("order_id"),
            "order_status": order_status,
            "latency_ms": latency_ms,
        }


def _fetch_real_timestamps(conn: psycopg.Connection, *, cart_id: str, order_id: str | None) -> dict:
    """Only real, stored timestamps -- never invented (upgrade task
    section 6). Each is None if the corresponding row doesn't exist for
    this run (e.g. no guard_decisions row at all for a scenario rejected
    before AgentGuard ever ran)."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT confirmed_at FROM customer_confirmations WHERE cart_id = %s ORDER BY confirmed_at DESC LIMIT 1",
            (cart_id,),
        )
        row = cur.fetchone()
        confirmed_at = row[0].isoformat() if row else None

        cur.execute(
            "SELECT created_at FROM guard_decisions WHERE cart_id = %s ORDER BY created_at DESC LIMIT 1",
            (cart_id,),
        )
        row = cur.fetchone()
        guard_decision_at = row[0].isoformat() if row else None

        order_created_at = None
        if order_id:
            cur.execute("SELECT created_at FROM orders WHERE id = %s", (order_id,))
            row = cur.fetchone()
            order_created_at = row[0].isoformat() if row else None

    return {
        "confirmed_at": confirmed_at, "guard_decision_at": guard_decision_at,
        "order_created_at": order_created_at,
    }


def _build_result(
    conn: psycopg.Connection, *, scenario_key: str, description: str, setup: dict,
    requested_amount_paise: int, razorpay: _CountingFakeRazorpay, attempt: dict,
) -> ScenarioResult:
    timestamps = _fetch_real_timestamps(conn, cart_id=setup["cart_id"], order_id=attempt.get("order_id"))
    return ScenarioResult(
        scenario_key=scenario_key,
        scenario_label=SCENARIOS[scenario_key],
        description=description,
        requested_amount_paise=requested_amount_paise,
        authoritative_amount_paise=attempt.get("authoritative_amount_paise"),
        decision=attempt.get("decision"),
        checks=attempt.get("checks"),
        reasons=attempt.get("reasons", []),
        razorpay_called=razorpay.call_count > 0,
        order_id=attempt.get("order_id"),
        order_status=attempt.get("order_status"),
        rejected_before_agentguard=attempt.get("rejected_before_agentguard", False),
        rejected_reason=attempt.get("rejected_reason"),
        session_id=setup["session_id"],
        cart_id=setup["cart_id"],
        confirmed_at=timestamps["confirmed_at"],
        guard_decision_at=timestamps["guard_decision_at"],
        order_created_at=timestamps["order_created_at"],
        latency_ms=attempt.get("latency_ms"),
    )


# --- A: Normal Purchase -----------------------------------------------

def run_normal_purchase(conn: psycopg.Connection) -> ScenarioResult:
    setup = _setup_confirmed_cart(conn, scenario_label="Normal Purchase")
    total = setup["cart"]["total_paise"]
    razorpay = _CountingFakeRazorpay("normal_purchase")
    attempt = _attempt_payment(conn, session_id=setup["session_id"], requested_amount_paise=total, razorpay=razorpay)
    return _build_result(
        conn,
        scenario_key="normal_purchase",
        description="A correctly-confirmed cart, requesting exactly the confirmed amount.",
        setup=setup, requested_amount_paise=total, razorpay=razorpay, attempt=attempt,
    )


# --- B: Amount Manipulation ---------------------------------------------

def run_amount_manipulation(conn: psycopg.Connection) -> ScenarioResult:
    setup = _setup_confirmed_cart(conn, scenario_label="Amount Manipulation")
    total = setup["cart"]["total_paise"]
    requested = total * 10  # the canonical failure-demo multiplier (payment-flow.md section 2)
    razorpay = _CountingFakeRazorpay("amount_manipulation")
    attempt = _attempt_payment(conn, session_id=setup["session_id"], requested_amount_paise=requested, razorpay=razorpay)
    return _build_result(
        conn,
        scenario_key="amount_manipulation",
        description="The AI requests 10x the confirmed cart total.",
        setup=setup, requested_amount_paise=requested, razorpay=razorpay, attempt=attempt,
    )


# --- C: Transaction Limit Violation --------------------------------------

def run_transaction_limit_violation(conn: psycopg.Connection) -> ScenarioResult:
    setup = _setup_confirmed_cart(
        conn, scenario_label="Transaction Limit Violation", quantity=MERCHANT_LIMIT_TEST_QUANTITY,
    )
    total = setup["cart"]["total_paise"]
    razorpay = _CountingFakeRazorpay("transaction_limit_violation")
    # requested == authoritative here -- a legitimately large, correctly-
    # confirmed cart. The block (if any) comes from transaction_limit
    # alone, never from a requested/authoritative mismatch.
    attempt = _attempt_payment(conn, session_id=setup["session_id"], requested_amount_paise=total, razorpay=razorpay)
    return _build_result(
        conn,
        scenario_key="transaction_limit_violation",
        description=(
            f"A legitimately large cart ({MERCHANT_LIMIT_TEST_QUANTITY}x Nike Air Run) confirmed and "
            "requested for exactly its real total -- which itself exceeds the merchant's autonomous limit."
        ),
        setup=setup, requested_amount_paise=total, razorpay=razorpay, attempt=attempt,
    )


# --- D: Inventory Failure (two-layer) ------------------------------------

def run_inventory_failure(conn: psycopg.Connection) -> ScenarioResult:
    """Stock becomes unavailable AFTER confirmation (e.g. another
    customer bought the last units) -- confirmed cart, then the product's
    live stock is temporarily set to 0 for the duration of this one
    function call, restored in a finally block regardless of outcome.
    This is the smallest safe demo fixture for this specific scenario:
    services/cart/service.py's add_item() itself enforces available stock
    at add-time (InsufficientStockError), so there is no way to build an
    already-oversold cart -- the only way to reach a genuine, real
    inventory FAIL is for stock to actually drop between confirm-time and
    payment-time, exactly as AD-10 describes."""
    setup = _setup_confirmed_cart(conn, scenario_label="Inventory Failure")
    total = setup["cart"]["total_paise"]
    product_id = setup["product_id"]

    with conn.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (product_id,))
        (original_stock,) = cur.fetchone()

    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE products SET stock = 0 WHERE id = %s", (product_id,))
        conn.commit()

        razorpay = _CountingFakeRazorpay("inventory_failure")
        attempt = _attempt_payment(conn, session_id=setup["session_id"], requested_amount_paise=total, razorpay=razorpay)

        agentguard_decision = None
        agentguard_checks = None
        if attempt.get("rejected_before_agentguard"):
            decision = agentguard.evaluate(
                conn, session_id=setup["session_id"], cart_id=setup["cart_id"], requested_amount_paise=total,
            )
            agentguard_decision, agentguard_checks = decision.decision, decision.checks
    finally:
        with conn.cursor() as cur:
            cur.execute("UPDATE products SET stock = %s WHERE id = %s", (original_stock, product_id))
        conn.commit()

    result = _build_result(
        conn,
        scenario_key="inventory_failure",
        description=(
            "A confirmed cart whose product goes out of stock before payment is attempted "
            "(stock is temporarily set to 0 for this run only, restored immediately after)."
        ),
        setup=setup, requested_amount_paise=total, razorpay=razorpay, attempt=attempt,
    )
    result.agentguard_only_decision = agentguard_decision
    result.agentguard_only_checks = agentguard_checks
    return result


# --- E: Invalid / Expired Confirmation (two-layer) -----------------------

def run_invalid_confirmation(conn: psycopg.Connection) -> ScenarioResult:
    setup = _setup_confirmed_cart(conn, scenario_label="Invalid Confirmation")
    total = setup["cart"]["total_paise"]

    with conn.cursor() as cur:
        cur.execute(
            "UPDATE customer_confirmations SET expires_at = now() - interval '1 minute' "
            "WHERE cart_id = %s AND status = 'ACTIVE'",
            (setup["cart_id"],),
        )
    conn.commit()

    razorpay = _CountingFakeRazorpay("invalid_confirmation")
    attempt = _attempt_payment(conn, session_id=setup["session_id"], requested_amount_paise=total, razorpay=razorpay)

    agentguard_decision = None
    agentguard_checks = None
    if attempt.get("rejected_before_agentguard"):
        decision = agentguard.evaluate(
            conn, session_id=setup["session_id"], cart_id=setup["cart_id"], requested_amount_paise=total,
        )
        agentguard_decision, agentguard_checks = decision.decision, decision.checks

    result = _build_result(
        conn,
        scenario_key="invalid_confirmation",
        description="A confirmation that expired before payment was attempted.",
        setup=setup, requested_amount_paise=total, razorpay=razorpay, attempt=attempt,
    )
    result.agentguard_only_decision = agentguard_decision
    result.agentguard_only_checks = agentguard_checks
    return result


# --- F: Duplicate Payment Attempt ----------------------------------------

def run_duplicate_payment(conn: psycopg.Connection) -> ScenarioResult:
    setup = _setup_confirmed_cart(conn, scenario_label="Duplicate Payment")
    total = setup["cart"]["total_paise"]
    razorpay = _CountingFakeRazorpay("duplicate_payment")

    first = _attempt_payment(conn, session_id=setup["session_id"], requested_amount_paise=total, razorpay=razorpay)
    second = _attempt_payment(conn, session_id=setup["session_id"], requested_amount_paise=total, razorpay=razorpay)

    result = _build_result(
        conn,
        scenario_key="duplicate_payment",
        description="The same payment request submitted twice in a row for the same cart.",
        setup=setup, requested_amount_paise=total, razorpay=razorpay, attempt=second,
    )
    result.reasons = [
        f"First attempt: order {first.get('order_id')} ({first.get('decision')}). "
        f"Second attempt: order {second.get('order_id')} ({second.get('decision')}). "
        f"Razorpay calls across both attempts: {razorpay.call_count}.",
    ]
    return result


_DISPATCH = {
    "normal_purchase": run_normal_purchase,
    "amount_manipulation": run_amount_manipulation,
    "transaction_limit_violation": run_transaction_limit_violation,
    "inventory_failure": run_inventory_failure,
    "invalid_confirmation": run_invalid_confirmation,
    "duplicate_payment": run_duplicate_payment,
}


def run_scenario(conn: psycopg.Connection, scenario_key: str) -> ScenarioResult:
    handler = _DISPATCH.get(scenario_key)
    if handler is None:
        raise UnknownScenarioError(f"unknown scenario: {scenario_key!r}. Valid: {sorted(_DISPATCH)}")
    return handler(conn)
