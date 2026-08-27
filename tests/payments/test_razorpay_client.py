"""services/payments/razorpay_client.py -- real Razorpay Test Mode
integration test. SKIPS (never fails, never fakes success) if
RAZORPAY_KEY_ID/RAZORPAY_KEY_SECRET are not configured, exactly the same
convention tests/api/test_agent_chat.py uses for the real-Gemini tests --
this is deliberately NOT part of the routine/mocked suite (see
tests/api/test_payments.py, tests/agentguard/test_evaluate.py for the
mocked/deterministic tests that run every time).
"""

import pytest


def _require_razorpay_credentials() -> None:
    from apps.api.config import get_settings

    get_settings.cache_clear()
    settings = get_settings()
    if not settings.razorpay_key_id or not settings.razorpay_key_secret:
        pytest.skip(
            "RAZORPAY_KEY_ID/RAZORPAY_KEY_SECRET not configured -- real "
            "Razorpay integration test cannot run in this environment."
        )


def test_create_order_against_real_razorpay_test_mode_preserves_paise_amount():
    """Same guarantee scripts/spike_razorpay.py proved standalone on Day 1
    (no rupee/paise conversion bug at the Razorpay boundary, AD-06),
    now proven through the actual wrapper this app calls."""
    _require_razorpay_credentials()
    from services.payments import razorpay_client

    order = razorpay_client.create_order(
        amount_paise=509_800, currency="INR", receipt="day6-integration-test",
    )
    assert order["amount"] == 509_800
    assert order["currency"] == "INR"
    assert order["id"]
