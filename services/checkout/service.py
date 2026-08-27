"""Customer confirmation creation + checkout initiation (pre-flight gate).

Two functions, two distinct jobs -- kept separate because they answer
different questions and have different preconditions:

  create_confirmation()  "the customer just said yes -- record what they
                          approved, against the cart as it exists right
                          now." Always succeeds if the cart is a real,
                          owned, non-empty cart; always writes a fresh
                          `customer_confirmations` row.

  initiate_checkout()    "is a *previously recorded* confirmation still
                          good enough to hand off to a payment attempt?"
                          Requires a confirmation to already exist, and is
                          pure validation -- no write, no side effect, safe
                          to call repeatedly. This is deliberately NOT
                          named/shaped after any endpoint in
                          docs/architecture.md (which only defines
                          `POST /checkout/{cart_id}/confirm` and
                          `POST /payments/create`, the latter AgentGuard/
                          Razorpay-gated and out of scope for Day 5) -- it
                          exists so the explicit precondition checklist
                          Day 5 asks for (ownership, cart validity, stock,
                          confirmation existence/ownership/expiry/version/
                          amount) has somewhere to run and be tested before
                          Day 6+ wires AgentGuard behind it. See the Day 5
                          report's "architectural deviation" note.

Confirmation states (docs/data-model.md, exactly four, no more):
  ACTIVE      created by create_confirmation(); usable while unexpired.
  SUPERSEDED  cart mutated after this confirmation was recorded (AD-05) --
              written by services/cart/service.py's _bump_version, and by
              create_confirmation() itself when replacing a prior ACTIVE
              row for the same cart.
  EXPIRED     TTL elapsed. Per data-model.md this is "checked at read
              time" -- nothing here writes status='EXPIRED' to the row (a
              periodic sweep is explicitly a nice-to-have, not required
              for MVP); initiate_checkout() treats an ACTIVE-but-past-
              expires_at row as invalid without rewriting its status.
  CONSUMED    the order it authorized reached PAID. No code path in this
              module (or anywhere in Day 5) ever writes this -- it belongs
              to the not-yet-built payment/order flow (Day 6+). The value
              exists in the CHECK constraint now because data-model.md
              specifies it, the same way Day 4's carts.status included
              LOCKED/CONVERTED/ABANDONED before any code path used them.

Legal transitions: ACTIVE -> SUPERSEDED, ACTIVE -> CONSUMED (not built
yet). Nothing ever transitions OUT of SUPERSEDED/CONSUMED/EXPIRED. There
is no "material change" judgment call anywhere in this module (AD-05) --
every cart_items mutation invalidates unconditionally, full stop.
"""

from datetime import datetime, timedelta, timezone

import psycopg
from psycopg.rows import dict_row

from services.cart import service as cart_service

CONFIRMATION_TTL = timedelta(minutes=15)  # AD-05's stated default


class CartEmptyError(Exception):
    pass


class CartNotReadyError(Exception):
    pass


class ConfirmationNotFoundError(Exception):
    pass


class ConfirmationOwnershipError(Exception):
    pass


class ConfirmationExpiredError(Exception):
    pass


class ConfirmationStaleError(Exception):
    pass


class AmountMismatchError(Exception):
    pass


class StockUnavailableError(Exception):
    pass


def _get_customer_id_for_session(conn: psycopg.Connection, session_id: str) -> str:
    with conn.cursor() as cur:
        cur.execute("SELECT customer_id FROM sessions WHERE id = %s", (session_id,))
        row = cur.fetchone()
    if row is None:
        # Only reachable if a caller passes a session_id that was never
        # resolved through apps/api/auth.py -- a caller bug, not a
        # customer-triggerable state (mirrors services/agent/tools.py's
        # _require_session RuntimeError for the same class of bug).
        raise RuntimeError(f"no such session: {session_id}")
    return str(row[0])


def _confirmation_row_to_dict(row: dict) -> dict:
    return {
        "id": str(row["id"]),
        "cart_id": str(row["cart_id"]),
        "cart_version": row["cart_version"],
        "customer_id": str(row["customer_id"]),
        "session_id": str(row["session_id"]),
        "approved_amount_paise": row["approved_amount_paise"],
        "currency": row["currency"],
        "status": row["status"],
        "confirmed_at": row["confirmed_at"],
        "expires_at": row["expires_at"],
    }


def _require_ready_cart(cart: dict) -> None:
    """Shared "is this cart even confirmable/checkout-able" precondition
    for both create_confirmation and initiate_checkout. cart["status"] can
    only be 'ACTIVE' today -- no Day 5 code path ever sets LOCKED/
    CONVERTED/ABANDONED -- so this branch is currently unreachable in
    practice, kept for the same forward-compatibility reason Day 4 kept
    those status values in the CHECK constraint before any code used them."""
    if cart["status"] != "ACTIVE":
        raise CartNotReadyError(f"cart is not ACTIVE (status={cart['status']})")
    if not cart["items"]:
        raise CartEmptyError("cart is empty -- nothing to confirm")


def create_confirmation(conn: psycopg.Connection, *, cart_id: str, session_id: str) -> dict:
    """Reads the live cart (ownership-checked), recomputes its total from
    LIVE product prices (never the cached carts.total_paise, never a
    client-supplied amount -- docs/payment-flow.md step 5's "same recompute
    logic AgentGuard will use"), and writes a fresh ACTIVE confirmation
    bound to the cart's CURRENT version and that recomputed amount.

    Any prior ACTIVE confirmation for this cart is unconditionally
    superseded first (payment-flow.md step 5 / §3) -- there is no "nothing
    changed, just reuse it" shortcut, matching AD-05's "no material-change
    judgment calls" philosophy applied to re-confirmation too."""
    cart = cart_service.get_cart(conn, cart_id, session_id)  # ownership + existence
    _require_ready_cart(cart)

    customer_id = _get_customer_id_for_session(conn, session_id)
    live_total = cart_service.get_authoritative_cart_total(conn, cart_id)
    expires_at = datetime.now(timezone.utc) + CONFIRMATION_TTL

    try:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "UPDATE customer_confirmations SET status = 'SUPERSEDED' "
                "WHERE cart_id = %s AND status = 'ACTIVE'",
                (cart_id,),
            )
            cur.execute(
                """
                INSERT INTO customer_confirmations
                    (cart_id, cart_version, customer_id, session_id,
                     approved_amount_paise, currency, status, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s, 'ACTIVE', %s)
                RETURNING id, cart_id, cart_version, customer_id, session_id,
                          approved_amount_paise, currency, status,
                          confirmed_at, expires_at
                """,
                (
                    cart_id, cart["version"], customer_id, session_id,
                    live_total["total_paise"], cart["currency"], expires_at,
                ),
            )
            row = cur.fetchone()
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return _confirmation_row_to_dict(row)


def get_active_confirmation(conn: psycopg.Connection, cart_id: str) -> dict | None:
    """Read-only. Returns the cart's current ACTIVE confirmation row
    regardless of whether it has passed its TTL -- expiry is a separate,
    explicit check in initiate_checkout(), not folded into this query, so
    "no confirmation exists" and "a confirmation exists but is expired"
    stay distinguishable (data-model.md's ConfirmationExpiredError vs
    ConfirmationNotFoundError)."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT id, cart_id, cart_version, customer_id, session_id,
                   approved_amount_paise, currency, status,
                   confirmed_at, expires_at
            FROM customer_confirmations
            WHERE cart_id = %s AND status = 'ACTIVE'
            ORDER BY confirmed_at DESC LIMIT 1
            """,
            (cart_id,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return _confirmation_row_to_dict(row)


def verify_stock(conn: psycopg.Connection, items: list[dict]) -> None:
    """Public (no leading underscore, unlike this module's other helpers):
    services/agentguard/evaluate.py calls this directly as its own
    `inventory` check, independently of initiate_checkout(), so that a
    stock failure doesn't prevent the OTHER checks (customer_consent,
    cart_integrity) from also being independently evaluated and recorded
    -- architecture.md requires every check's result to be recorded
    regardless of which one(s) fail, which a single short-circuiting call
    to initiate_checkout() can't give AgentGuard on its own."""
    if not items:
        return
    product_ids = [item["product_id"] for item in items]
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT id, stock FROM products WHERE id = ANY(%s)", (product_ids,))
        stock_by_id = {str(row["id"]): row["stock"] for row in cur.fetchall()}

    shortages = [
        f"{item['name']}: requested {item['quantity']}, only "
        f"{stock_by_id.get(item['product_id'], 0)} in stock"
        for item in items
        if item["quantity"] > stock_by_id.get(item["product_id"], 0)
    ]
    if shortages:
        raise StockUnavailableError("; ".join(shortages))


def initiate_checkout(conn: psycopg.Connection, *, cart_id: str, session_id: str) -> dict:
    """Pure validation gate -- no write, no side effect, safe to call more
    than once. Runs every precondition Day 5 asks for, in order, each with
    its own specific exception so the API layer can return a precise
    reason:

      1-2. authenticate + verify cart ownership -- cart_service.get_cart
           (401 is enforced one layer up, by apps/api/auth.py's
           require_session, before this function is ever reached)
      3.   verify cart is valid                 -- _require_ready_cart
      4.   verify stock                         -- verify_stock, live
           products.stock, no reservation/decrement (that's AD-10 /
           Day 7+; this only checks, never touches stock)
      5.   verify confirmation exists            -- get_active_confirmation
      6.   verify confirmation belongs to this
           customer/session                      -- session_id match
      7.   verify confirmation is not expired     -- expires_at > now()
      8.   verify confirmation cart_version
           matches current cart.version           -- integer equality.
           Structurally this should already be implied by "confirmation
           exists" (a cart mutation supersedes the old ACTIVE row per
           AD-05, so a version bump normally means step 5 already failed
           with ConfirmationNotFoundError) -- kept as its own explicit
           check anyway, exactly as architecture.md's AgentGuard consent
           check phrases it ("a row exists for this exact
           (cart_id, cart_version)"), as defense in depth.
      9.   verify confirmation amount matches the
           authoritative cart total                -- live recompute,
           integer equality, no tolerance (AD-06) -- catches a merchant
           price change between confirm-time and now even when
           cart_version never moved.

    On success, returns a "ready" descriptor. It does NOT create an order,
    does NOT call AgentGuard, does NOT call Razorpay, and does NOT mark the
    confirmation CONSUMED -- consumption is defined (data-model.md) as
    happening only when the resulting order reaches PAID, which doesn't
    exist yet. A confirmation that is still ACTIVE, unexpired, and matches
    the current cart stays exactly that after initiate_checkout succeeds,
    and can be validated again (e.g. by a retried request) with the same
    result."""
    cart = cart_service.get_cart(conn, cart_id, session_id)  # 1-2
    _require_ready_cart(cart)  # 3

    verify_stock(conn, cart["items"])  # 4

    confirmation = get_active_confirmation(conn, cart_id)  # 5
    if confirmation is None:
        raise ConfirmationNotFoundError("no active confirmation exists for this cart")

    if confirmation["session_id"] != session_id:  # 6
        raise ConfirmationOwnershipError("this confirmation does not belong to the current session")

    if confirmation["expires_at"] <= datetime.now(timezone.utc):  # 7
        raise ConfirmationExpiredError("confirmation has expired -- please reconfirm")

    if confirmation["cart_version"] != cart["version"]:  # 8
        raise ConfirmationStaleError(
            "cart has changed since this confirmation was created -- please reconfirm"
        )

    live_total = cart_service.get_authoritative_cart_total(conn, cart_id)  # 9
    if confirmation["approved_amount_paise"] != live_total["total_paise"]:
        raise AmountMismatchError(
            f"approved amount {confirmation['approved_amount_paise']} does not match "
            f"the current cart total {live_total['total_paise']}"
        )

    return {
        "ready": True,
        "cart_id": cart_id,
        "confirmation_id": confirmation["id"],
        "cart_version": cart["version"],
        "approved_amount_paise": confirmation["approved_amount_paise"],
        "currency": confirmation["currency"],
    }
