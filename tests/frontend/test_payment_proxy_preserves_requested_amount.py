"""Regression: the customer-facing demo-mismatch flow, through the REAL
Next.js proxy route.

PaymentPanel.tsx's "Demo: simulate a mismatched request" field is the
only way a value other than the confirmed amount enters
requested_amount_paise. Its "Pay Now" does exactly:

    fetch("/api/payments/create", {
      method: "POST",
      headers: { ..., Authorization: `Bearer ${sessionToken}` },
      body: JSON.stringify({ requested_amount_paise: resolveRequestedAmountPaise() }),
    })

This test drives that exact request against the running Next.js server
(apps/web/src/app/api/payments/create/route.ts) and proves the proxy
forwards the manipulated amount to the backend UNCHANGED -- it is not
dropped, coerced, or replaced with the authoritative amount somewhere in
the Next layer. A regression where the proxy silently swallowed the body
(or the field name drifted) would make the demo mismatch flow show a
false ALLOW; this catches that.

The BLOCK path makes zero Razorpay calls (verified by the backend suite),
so this test is deterministic and never touches the real payment
provider. The matching (requested == authoritative -> ALLOW) case is
covered by tests/api/test_payments.py with a fake Razorpay -- not
repeated here, since a live ALLOW would hit the real Razorpay network.
"""

import httpx
import pytest

# The demo cart from the buildathon script: 1x Adidas Runner, Rs 3,999.
ADIDAS_RUNNER_PAISE = 399_900
# What resolveRequestedAmountPaise() sends for a demo input of "39990"
# (Rs 39,990): Math.round(39990 * 100).
MANIPULATED_PAISE = 3_999_000


@pytest.fixture
def demo_confirmation(running_api, db_connection):
    """A real session + confirmed 1x Adidas Runner cart, created straight
    through the backend (the same create_session/cart/confirm a human
    reaches via the chat UI), cleaned up afterwards."""
    session = httpx.post(f"{running_api}/session", timeout=10).json()
    token = session["token"]
    session_id = session["session_id"]
    headers = {"Authorization": f"Bearer {token}"}

    products = httpx.get(f"{running_api}/catalog/search", params={"q": "Adidas Runner"}, timeout=10).json()
    product_id = next(p["id"] for p in products["results"] if p["name"] == "Adidas Runner")

    cart_id = httpx.post(f"{running_api}/cart", headers=headers, timeout=10).json()["id"]
    cart = httpx.post(
        f"{running_api}/cart/{cart_id}/items", headers=headers,
        json={"product_id": product_id, "quantity": 1}, timeout=10,
    ).json()
    assert cart["total_paise"] == ADIDAS_RUNNER_PAISE, "seed drift: Adidas Runner is no longer Rs 3,999"
    confirmation = httpx.post(f"{running_api}/checkout/{cart_id}/confirm", headers=headers, timeout=10).json()
    assert confirmation["approved_amount_paise"] == ADIDAS_RUNNER_PAISE

    yield {"token": token, "headers": headers, "cart_id": cart_id}

    with db_connection.cursor() as cur:
        cur.execute("DELETE FROM orders WHERE cart_id = %s", (cart_id,))
        cur.execute("DELETE FROM guard_decisions WHERE cart_id = %s", (cart_id,))
        cur.execute("DELETE FROM customer_confirmations WHERE cart_id = %s", (cart_id,))
        cur.execute("DELETE FROM cart_items WHERE cart_id = %s", (cart_id,))
        cur.execute("DELETE FROM carts WHERE id = %s", (cart_id,))
        cur.execute("DELETE FROM audit_logs WHERE session_id = %s", (session_id,))
        cur.execute("DELETE FROM sessions WHERE id = %s", (session_id,))
    db_connection.commit()


def test_proxy_forwards_manipulated_requested_amount_and_backend_blocks(
    running_frontend, demo_confirmation, db_connection,
):
    response = httpx.post(
        f"{running_frontend}/api/payments/create",
        headers={**demo_confirmation["headers"], "Content-Type": "application/json"},
        json={"requested_amount_paise": MANIPULATED_PAISE},
        timeout=15,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "BLOCK", (
        "a mismatched requested amount through the real proxy must BLOCK -- "
        f"got {body!r}"
    )
    assert body["checks"]["cart_integrity"] == "FAIL"
    assert body["expected_amount_paise"] == ADIDAS_RUNNER_PAISE
    # The manipulated value survived the Next proxy byte-for-byte -- it was
    # not dropped, rounded, or swapped for the authoritative amount.
    assert body["requested_amount_paise"] == MANIPULATED_PAISE

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM orders WHERE cart_id = %s", (demo_confirmation["cart_id"],),
        )
        assert cur.fetchone()[0] == 0, "BLOCK must create zero orders"
        cur.execute(
            "SELECT status FROM carts WHERE id = %s", (demo_confirmation["cart_id"],),
        )
        assert cur.fetchone()[0] == "ACTIVE", "BLOCK must leave the cart intact and released"
