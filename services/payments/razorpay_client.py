"""Thin Razorpay client wrapper.

THE ONLY module in this codebase permitted to hold/read
RAZORPAY_KEY_SECRET (docs/security.md section 3). Built on the exact
pattern scripts/spike_razorpay.py proved on Day 1 (Razorpay's own Python
SDK, amount in paise, no `payment_capture` parameter -- current Razorpay
order-creation docs don't list one; that script's docstring cites sources).

Never imported by services/agent (grep-checked in
tests/agent/test_tools.py) or services/agentguard (grep-checked in
tests/agentguard/test_evaluate.py) -- those modules reach payments only
through services/payments/service.py's create_payment(), which calls this
module's create_order() strictly after AgentGuard has already returned
ALLOW. The secret itself never crosses back out of this module: create_order
returns Razorpay's order dict (id, amount, currency, status, ...), which
contains no credential.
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
