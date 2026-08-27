"""AgentGuard: the deterministic financial control plane (Day 6).

evaluate(conn, session_id, cart_id, requested_amount_paise) -> Decision

Never calls an LLM. Never makes a probabilistic decision -- given the same
DB state and inputs, always returns the same decision. Never imports or
calls Razorpay (AD-01/AD-02): the Razorpay call, if any, happens in
services/payments/service.py's create_payment(), strictly AFTER this
function returns ALLOW. There is no import of services.payments anywhere
in this module -- see tests/agentguard/test_evaluate.py's structural check.

Six checks, ALL recorded in `checks` regardless of which one(s) fail
(architecture.md section 2, item under AgentGuard):

  agent_permission    agents.status == 'active' for the session's agent.
  customer_consent    an ACTIVE, unexpired, session-owned confirmation
                       exists for this exact (cart_id, cart_version).
  cart_integrity      the confirmation's approved_amount_paise still
                       equals the LIVE authoritative recompute (AD-04 --
                       catches a merchant price change / stale
                       confirmation), AND requested_amount_paise agrees
                       with the authoritative amount (payment-flow.md
                       section 2's worked failure-demo example folds the
                       mismatch-detection into cart_integrity specifically
                       -- not a separate check).
  inventory           every cart line's quantity is available in current
                       products.stock (AD-10) -- checked, never decremented
                       here; the atomic conditional decrement is Day 7/8.
  transaction_limit    authoritative_amount_paise <= the merchant's
                       max_autonomous_amount_paise. Always the authoritative
                       amount -- requested_amount_paise is NEVER used here
                       (payment-flow.md section 2's explicit warning: using
                       the untrusted value would be a worse bug, not a
                       stricter check). If the untrusted requested amount
                       would ALSO have exceeded the limit, that's appended
                       to `reasons` as informational context only (mirrors
                       PRD section 24's example output) -- it never changes
                       this check's own PASS/FAIL.
  idempotency          claims guard_decisions.idempotency_key via INSERT;
                       the UNIQUE constraint is the race referee (AD-07),
                       not an unenforced SELECT-then-INSERT assumption. A
                       genuinely new attempt always PASSes this (the row
                       only gets created once the key is confirmed free);
                       a duplicate/losing-race attempt never gets its own
                       row with idempotency=FAIL recorded -- it transparently
                       returns whichever row actually won instead. See
                       _claim_idempotency_key's docstring for the exact
                       key-derivation algorithm.

customer_consent/cart_integrity/inventory deliberately do NOT call
services/checkout/service.py's initiate_checkout() as one bundled,
short-circuiting call -- that would only ever yield ONE failure reason
per evaluation, not all three independently. Instead this module calls
the same underlying, already-tested primitives initiate_checkout() itself
is built from (checkout_service.get_active_confirmation,
cart_service.get_authoritative_cart_total, checkout_service.verify_stock)
directly, so every check can be evaluated and recorded independently of
whether an earlier one failed. This is still "reuse", not
reimplementation: no comparison/validation logic is duplicated, only
re-sequenced so each check owns its own PASS/FAIL.

ALLOW/BLOCK only (AD-08) -- there is no REVIEW branch, not even a stub.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from services.cart import service as cart_service
from services.checkout import service as checkout_service

CHECK_NAMES = (
    "agent_permission", "customer_consent", "cart_integrity",
    "inventory", "transaction_limit", "idempotency",
)


@dataclass
class Decision:
    id: str
    decision: str  # "ALLOW" | "BLOCK"
    checks: dict[str, str]
    reasons: list[str]
    authoritative_amount_paise: int
    requested_amount_paise: int | None
    idempotency_key: str
    cart_id: str
    cart_version: int
    customer_id: str
    confirmation_id: str | None = field(default=None)


def _resolve_session(conn: psycopg.Connection, session_id: str) -> tuple[str, str]:
    """Returns (customer_id, agent_id). Only reachable with a bogus
    session_id if a caller bypassed apps/api/auth.py entirely -- a caller
    bug, not a customer-triggerable state (mirrors services/checkout/
    service.py's _get_customer_id_for_session)."""
    with conn.cursor() as cur:
        cur.execute("SELECT customer_id, agent_id FROM sessions WHERE id = %s", (session_id,))
        row = cur.fetchone()
    if row is None:
        raise RuntimeError(f"no such session: {session_id}")
    return str(row[0]), row[1]


def _get_merchant_limit(conn: psycopg.Connection) -> int:
    # Single-merchant MVP convention, matching services/cart/service.py's
    # _get_default_merchant_id.
    with conn.cursor() as cur:
        cur.execute("SELECT max_autonomous_amount_paise FROM merchants ORDER BY created_at LIMIT 1")
        row = cur.fetchone()
    if row is None:
        raise RuntimeError("No merchant found. Has database/seed/seed_day1.py been run?")
    return row[0]


def _claim_idempotency_key(
    conn: psycopg.Connection, cart_id: str, cart_version: int,
) -> tuple[str, dict | None]:
    """Implements the exact idempotency-key algorithm (resolves the
    documented AD-07 / payment-flow.md section 3 inconsistency):

      1. First attempt for (cart_id, cart_version): key =
         "checkout:{cart_id}:{cart_version}".
      2. If a guard_decisions row already exists with that bare key:
           - decision == ALLOW  -> this is a true duplicate. Return it
             (second tuple element non-None) so the caller returns the
             cached decision untouched -- never re-evaluates, never calls
             Razorpay.
           - decision == BLOCK  -> the bare key is NOT reused. A fresh
             attempt is allowed to proceed under
             "checkout:{cart_id}:{cart_version}:{attempt_seq}", where
             attempt_seq = 1 + the number of prior BLOCK decisions
             recorded for this exact (cart_id, cart_version) -- so a
             second retry after two BLOCKs gets :3, not :2 again.
      3. If no row exists for the bare key, use it.

    Returns (key_to_use, existing_row_or_None). The caller still performs
    the actual INSERT with an ON CONFLICT/UniqueViolation catch as the
    real race referee (AD-07) -- this function's own SELECT is a
    fast-path, not the enforcement mechanism, since two callers can race
    past this SELECT and reach the INSERT with the same key at nearly the
    same time under real concurrency."""
    bare_key = f"checkout:{cart_id}:{cart_version}"
    existing = _fetch_by_key(conn, bare_key)
    if existing is None:
        return bare_key, None
    if existing["decision"] == "ALLOW":
        return bare_key, existing

    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM guard_decisions "
            "WHERE cart_id = %s AND cart_version = %s AND decision = 'BLOCK'",
            (cart_id, cart_version),
        )
        prior_blocks = cur.fetchone()[0]
    attempt_seq = prior_blocks + 1
    return f"checkout:{cart_id}:{cart_version}:{attempt_seq}", None


def _fetch_by_key(conn: psycopg.Connection, key: str) -> dict | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT id, session_id, cart_id, cart_version, agent_id, customer_id, "
            "requested_amount_paise, authoritative_amount_paise, decision, "
            "checks, reasons, idempotency_key FROM guard_decisions "
            "WHERE idempotency_key = %s",
            (key,),
        )
        return cur.fetchone()


def _decision_from_row(row: dict) -> Decision:
    return Decision(
        id=str(row["id"]), decision=row["decision"], checks=row["checks"],
        reasons=row["reasons"], authoritative_amount_paise=row["authoritative_amount_paise"],
        requested_amount_paise=row["requested_amount_paise"],
        idempotency_key=row["idempotency_key"], cart_id=str(row["cart_id"]),
        cart_version=row["cart_version"], customer_id=str(row["customer_id"]),
        confirmation_id=None,  # not persisted on guard_decisions itself; see orders.confirmation_id
    )


def evaluate(
    conn: psycopg.Connection, *, session_id: str, cart_id: str,
    requested_amount_paise: int | None,
) -> Decision:
    customer_id, agent_id = _resolve_session(conn, session_id)

    # Ownership re-verified independently here -- AgentGuard never trusts
    # an earlier caller's ownership check (AD-04's "always recompute"
    # philosophy applied to identity, not just price). Raises
    # cart_service.CartOwnershipError/CartNotFoundError, which
    # apps/api/routes/payments.py maps the same way cart.py/checkout.py do.
    cart = cart_service.get_cart(conn, cart_id, session_id)
    cart_version = cart["version"]

    checks: dict[str, str] = {}
    reasons: list[str] = []

    # 1. agent_permission
    with conn.cursor() as cur:
        cur.execute("SELECT status FROM agents WHERE id = %s", (agent_id,))
        agent_status = cur.fetchone()[0]
    if agent_status == "active":
        checks["agent_permission"] = "PASS"
    else:
        checks["agent_permission"] = "FAIL"
        reasons.append(f"agent '{agent_id}' is not active")

    # 2. customer_consent
    confirmation = checkout_service.get_active_confirmation(conn, cart_id)
    consent_ok = False
    if confirmation is None:
        checks["customer_consent"] = "FAIL"
        reasons.append("no active confirmation exists for this cart")
    elif confirmation["session_id"] != session_id:
        checks["customer_consent"] = "FAIL"
        reasons.append("confirmation does not belong to this session")
    elif confirmation["expires_at"] <= datetime.now(timezone.utc):
        checks["customer_consent"] = "FAIL"
        reasons.append("confirmation has expired")
    elif confirmation["cart_version"] != cart_version:
        checks["customer_consent"] = "FAIL"
        reasons.append("cart has changed since this confirmation was created")
    else:
        checks["customer_consent"] = "PASS"
        consent_ok = True

    # 3. cart_integrity -- live recompute (never the cached carts.total_paise
    # or the cart_items.unit_price_paise snapshot), compared against BOTH
    # the confirmation's approved amount (price-drift detection, AD-04) and
    # the untrusted requested_amount (mismatch detection, AD-03 -- this is
    # the mechanism behind the mandatory failure demo).
    live_total = cart_service.get_authoritative_cart_total(conn, cart_id)
    authoritative_amount_paise = live_total["total_paise"]

    cart_integrity_reasons = []
    if not consent_ok:
        cart_integrity_reasons.append("cannot verify cart integrity without a valid confirmation")
    elif confirmation["approved_amount_paise"] != authoritative_amount_paise:
        cart_integrity_reasons.append(
            f"cart total has drifted since confirmation (confirmed "
            f"{confirmation['approved_amount_paise']}, now {authoritative_amount_paise})"
        )
    if requested_amount_paise is not None and requested_amount_paise != authoritative_amount_paise:
        cart_integrity_reasons.append(
            f"requested amount ({requested_amount_paise}) does not match "
            f"customer-approved amount ({authoritative_amount_paise})"
        )

    if cart_integrity_reasons:
        checks["cart_integrity"] = "FAIL"
        reasons.extend(cart_integrity_reasons)
    else:
        checks["cart_integrity"] = "PASS"

    # 4. inventory -- checked, never decremented (AD-10; the atomic
    # conditional decrement happens at PAID time, Day 7/8, which doesn't
    # exist yet).
    try:
        checkout_service.verify_stock(conn, cart["items"])
        checks["inventory"] = "PASS"
    except checkout_service.StockUnavailableError as exc:
        checks["inventory"] = "FAIL"
        reasons.append(str(exc))

    # 5. transaction_limit -- authoritative amount only, never requested_amount_paise.
    merchant_limit = _get_merchant_limit(conn)
    if authoritative_amount_paise <= merchant_limit:
        checks["transaction_limit"] = "PASS"
    else:
        checks["transaction_limit"] = "FAIL"
        reasons.append(
            f"amount {authoritative_amount_paise} exceeds merchant "
            f"autonomous limit {merchant_limit}"
        )
    # Informational only (payment-flow.md section 2): never changes the
    # PASS/FAIL above.
    if (
        requested_amount_paise is not None
        and requested_amount_paise != authoritative_amount_paise
        and requested_amount_paise > merchant_limit
    ):
        reasons.append(
            f"requested amount {requested_amount_paise} exceeds merchant "
            f"autonomous limit {merchant_limit} (informational -- the "
            "authoritative amount is what was actually evaluated above)"
        )

    provisional_decision = "ALLOW" if all(
        checks[name] == "PASS" for name in CHECK_NAMES if name != "idempotency"
    ) else "BLOCK"

    # 6. idempotency
    key, existing = _claim_idempotency_key(conn, cart_id, cart_version)
    if existing is not None:
        return _decision_from_row(existing)
    checks["idempotency"] = "PASS"

    try:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                INSERT INTO guard_decisions
                    (session_id, cart_id, cart_version, agent_id, customer_id,
                     requested_amount_paise, authoritative_amount_paise,
                     decision, checks, reasons, idempotency_key)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, decision, checks, reasons, authoritative_amount_paise,
                          requested_amount_paise, idempotency_key
                """,
                (
                    session_id, cart_id, cart_version, agent_id, customer_id,
                    requested_amount_paise, authoritative_amount_paise,
                    provisional_decision, Jsonb(checks), Jsonb(reasons), key,
                ),
            )
            row = cur.fetchone()
        conn.commit()
    except psycopg.errors.UniqueViolation:
        # Lost a race against a concurrent evaluation that claimed the
        # exact same key first -- the UNIQUE constraint is the referee
        # (AD-07), not this function's own earlier SELECT. Fetch and
        # return whatever the winner recorded; never retry, never call
        # Razorpay from the loser.
        conn.rollback()
        winner = _fetch_by_key(conn, key)
        return _decision_from_row(winner)
    except Exception:
        conn.rollback()
        raise

    return Decision(
        id=str(row["id"]), decision=row["decision"], checks=row["checks"],
        reasons=row["reasons"], authoritative_amount_paise=row["authoritative_amount_paise"],
        requested_amount_paise=row["requested_amount_paise"],
        idempotency_key=row["idempotency_key"], cart_id=cart_id, cart_version=cart_version,
        customer_id=customer_id, confirmation_id=(confirmation["id"] if confirmation else None),
    )
