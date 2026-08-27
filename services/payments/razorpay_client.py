"""Thin Razorpay client wrapper.

THE ONLY module in this codebase permitted to hold/read
RAZORPAY_KEY_SECRET or RAZORPAY_WEBHOOK_SECRET (docs/security.md section
3/5). Built on the exact pattern scripts/spike_razorpay.py proved on Day 1
(Razorpay's own Python SDK, amount in paise, no `payment_capture`
parameter -- current Razorpay order-creation docs don't list one; that
script's docstring cites sources).

Never imported by services/agent (grep-checked in
tests/agent/test_tools.py) or services/agentguard (grep-checked in
tests/agentguard/test_evaluate.py) -- those modules reach payments only
through services/payments/service.py's create_payment(), which calls this
module's create_order() strictly after AgentGuard has already returned
ALLOW. No function in this module ever returns the secret itself: order/
payment dicts returned to callers contain no credential, and the two
verify_* functions return a plain bool, never the computed signature or
the key used to compute it.

Day 8 adds the two DISTINCT signature mechanisms payment-flow.md/
security.md name -- do not conflate them:
  verify_webhook_signature()   HMAC-SHA256(raw_body, RAZORPAY_WEBHOOK_SECRET)
                                -- security.md section 5 (AD-11).
  verify_checkout_signature()  Razorpay's own documented checkout-payment
                                signature: HMAC-SHA256("{order_id}|{payment_id}",
                                RAZORPAY_KEY_SECRET) -- a DIFFERENT secret
                                than the webhook one, and a synchronous,
                                purely local computation with no Razorpay
                                network call. Both are implemented via the
                                Razorpay SDK's own razorpay.Utility class
                                (client.utility.verify_payment_signature /
                                verify_webhook_signature), which is "the
                                documented Razorpay signature verification
                                algorithm" itself -- not hand-rolled here,
                                and already uses hmac.compare_digest
                                (constant-time) internally.
plus fetch_order_payments() for UNKNOWN-state reconciliation
(payment-flow.md section 5), using the exact razorpay_order_id already
stored on the local order row -- never a client-supplied one.
"""

import razorpay

from apps.api.config import get_settings


def _client() -> razorpay.Client:
    settings = get_settings()
    if not settings.razorpay_key_id or not settings.razorpay_key_secret:
        raise RuntimeError(
            "RAZORPAY_KEY_ID/RAZORPAY_KEY_SECRET are not configured. Set "
            "them in .env (see .env.example)."
        )
    return razorpay.Client(auth=(settings.razorpay_key_id, settings.razorpay_key_secret))


def create_order(*, amount_paise: int, currency: str, receipt: str) -> dict:
    """Creates a Razorpay Test Mode order. amount_paise is passed through
    unchanged -- Razorpay's Orders API already expects the smallest
    currency unit (AD-06); there is no rupee/paise conversion at this
    boundary. `receipt` is set to the idempotency_key that produced this
    call, matching scripts/spike_razorpay.py's convention, so a Razorpay-
    side order can always be traced back to the guard_decisions row that
    authorized it."""
    client = _client()
    return client.order.create({
        "amount": amount_paise,
        "currency": currency,
        "receipt": receipt,
    })


def verify_webhook_signature(raw_body: bytes, signature: str | None) -> bool:
    """AD-11 / security.md section 5: HMAC-SHA256 over the EXACT raw
    bytes Razorpay signed -- the caller (apps/api/routes/webhooks.py) must
    pass `await request.body()` unchanged, never a re-serialized/parsed
    JSON object, which can produce a different byte sequence and falsely
    reject a genuine webhook (or, worse, be workable around). Decoding
    those bytes as UTF-8 text here (required by the SDK's own
    verify_signature, which re-encodes internally) is not "parsing JSON"
    -- it is a lossless round-trip for any valid UTF-8 body, which every
    well-formed webhook payload is; no key reordering, no whitespace
    change, no re-serialization happens.

    Returns a plain bool (never raises) so the route can respond with a
    clean, safe 400 on any failure -- missing signature, wrong secret,
    tampered body, or a malformed non-UTF-8 body -- without distinguishing
    the reason to the caller (docs/security.md: "reject", not "explain
    why")."""
    settings = get_settings()
    if not signature or not settings.razorpay_webhook_secret:
        return False
    try:
        razorpay.Utility().verify_webhook_signature(
            raw_body.decode("utf-8"), signature, settings.razorpay_webhook_secret,
        )
        return True
    except (razorpay.errors.SignatureVerificationError, UnicodeDecodeError, ValueError):
        return False


def verify_checkout_signature(
    *, razorpay_order_id: str, razorpay_payment_id: str, razorpay_signature: str,
) -> bool:
    """Razorpay Checkout's own documented verification (payment-flow.md
    step 8a) -- a DIFFERENT mechanism from verify_webhook_signature above:
    uses RAZORPAY_KEY_SECRET (not the webhook secret), over
    "{order_id}|{payment_id}" (not a raw request body), and involves no
    network call to Razorpay at all -- it is a pure local HMAC comparison.
    All three inputs are attacker-observable (the customer's own browser
    sees them via Razorpay's checkout.js callback) -- the security
    property is that only someone holding RAZORPAY_KEY_SECRET could have
    produced a signature that verifies, not that the inputs are secret."""
    try:
        _client().utility.verify_payment_signature({
            "razorpay_order_id": razorpay_order_id,
            "razorpay_payment_id": razorpay_payment_id,
            "razorpay_signature": razorpay_signature,
        })
        return True
    except razorpay.errors.SignatureVerificationError:
        return False


def fetch_order_payments(razorpay_order_id: str) -> list[dict]:
    """For UNKNOWN-state reconciliation (payment-flow.md section 5) --
    queries Razorpay directly for every payment attempt recorded against
    this order, using the razorpay_order_id ALREADY stored on the local
    order row (never a client-supplied one; see
    services/payments/service.py's reconcile_order()). Matches the same
    call scripts/spike_razorpay.py's --check-order mode already proved
    works (client.order.payments(order_id))."""
    client = _client()
    response = client.order.payments(razorpay_order_id)
    return response.get("items", [])
