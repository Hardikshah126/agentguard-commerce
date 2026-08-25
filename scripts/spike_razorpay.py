"""Day 1 Razorpay Test Mode smoke test.

THROWAWAY DIAGNOSTIC SCRIPT — not part of the production payment
architecture. Its only job is to prove, against Razorpay's real Test Mode
API, that:

  1. Authentication works (key id / key secret are valid).
  2. A Test Mode order can be created.
  3. The amount is sent in the smallest currency unit (paise).
  4. A Test Mode payment can be completed, using Razorpay's documented test
     flow.
  5. Payment/order status can be retrieved after payment.

Sources consulted (current as of this script's authoring — not guessed):
  - https://razorpay.com/docs/api/orders/create/            (order params, paise)
  - https://raw.githubusercontent.com/razorpay/razorpay-python/master/documents/order.md
  - https://raw.githubusercontent.com/razorpay/razorpay-python/master/documents/payment.md
  - https://raw.githubusercontent.com/razorpay/markdown-docs/master/payments/payments/test-card-details.md

Important, verified fact that shaped this script's design: current Razorpay
order-creation docs do NOT list a `payment_capture` parameter (older
tutorials commonly show `"payment_capture": 1`, but that's not in the
current official parameter list — capture behavior is dashboard-configured
now). This script does not send that field.

Second important, verified fact: Razorpay does not offer a pure
server-to-server way to complete a standard card payment against an order
using a Python script alone. Payment collection for card/UPI is via
Razorpay's Checkout.js running in a browser (this is true even in Test
Mode — test cards are documented as "Checkout integration" credentials).
So step 4 above cannot be done by this script in isolation: it creates the
order via the API (steps 1-3), writes a companion HTML file that loads
Checkout.js against that order, and tells you (or an automated browser) to
complete the payment there using an official test card. Step 5 is then a
second run of this script in --check-order mode.

Usage:
    python scripts/spike_razorpay.py
        Verifies auth, creates one Test Mode order for Rs 5,098 (509800
        paise -- the PRD's canonical demo amount), and writes
        scripts/spike_razorpay_checkout.html to complete the payment in a
        browser.

    python scripts/spike_razorpay.py --check-order <order_id>
        Fetches the order and its payments after you've completed the
        checkout, to verify status retrieval works.

Requires RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET in .env. If they are not
set, this script stops and tells you exactly what to configure -- it does
not fabricate a result.
"""

import sys
import time
from pathlib import Path

import razorpay
from dotenv import dotenv_values

REPO_ROOT = Path(__file__).resolve().parents[1]
CHECKOUT_HTML_PATH = Path(__file__).resolve().parent / "spike_razorpay_checkout.html"

DEMO_AMOUNT_PAISE = 509_800  # Rs 5,098 -- PRD section 7 canonical demo cart total
DEMO_CURRENCY = "INR"

# Official Razorpay Test Mode card (Visa, domestic), per
# markdown-docs/payments/payments/test-card-details.md. Any CVV, any future
# expiry date.
TEST_CARD_NUMBER = "4100 2800 0000 1007"
TEST_CARD_NOTE = "Any CVV, any future expiry date. OTP: any 4-10 digit number to succeed."


def load_credentials() -> tuple[str, str]:
    env = {**dotenv_values(REPO_ROOT / ".env")}
    key_id = env.get("RAZORPAY_KEY_ID", "").strip()
    key_secret = env.get("RAZORPAY_KEY_SECRET", "").strip()

    if not key_id or not key_secret:
        print("BLOCKED: Razorpay Test Mode credentials are not configured.\n")
        print("What I need from you:")
        print("  1. Sign up / log in at https://dashboard.razorpay.com/")
        print("  2. Switch to Test Mode (toggle in the dashboard).")
        print("  3. Go to Settings > API Keys > Generate Test Key.")
        print("  4. Copy the Key Id (starts with 'rzp_test_') and Key Secret.")
        print(f"  5. Put them in {REPO_ROOT / '.env'}:")
        print("       RAZORPAY_KEY_ID=rzp_test_xxxxxxxxxxxxxx")
        print("       RAZORPAY_KEY_SECRET=xxxxxxxxxxxxxxxxxxxxxxxx")
        print("  6. Re-run: python scripts/spike_razorpay.py")
        raise SystemExit(1)

    return key_id, key_secret


def verify_authentication(client: razorpay.Client) -> None:
    print("[1/3] Verifying authentication...")
    try:
        client.order.all({"count": 1})
    except razorpay.errors.BadRequestError as exc:
        print(f"  FAILED: credentials rejected by Razorpay -- {exc}")
        raise SystemExit(1)
    except Exception as exc:  # noqa: BLE001 -- surface whatever Razorpay/network raised
        print(f"  FAILED: unexpected error while authenticating -- {exc!r}")
        raise SystemExit(1)
    print("  OK: authenticated successfully.")


def create_test_order(client: razorpay.Client) -> dict:
    print("[2/3] Creating a Test Mode order...")
    receipt = f"day1-spike-{int(time.time())}"
    order = client.order.create({
        "amount": DEMO_AMOUNT_PAISE,
        "currency": DEMO_CURRENCY,
        "receipt": receipt,
    })
    print(f"  OK: order created -- id={order['id']} status={order['status']}")

    print("[3/3] Verifying amount is in the smallest currency unit (paise)...")
    if order["amount"] != DEMO_AMOUNT_PAISE:
        print(
            f"  FAILED: sent amount={DEMO_AMOUNT_PAISE} paise, "
            f"Razorpay echoed back amount={order['amount']}. Investigate "
            "before trusting the paise convention anywhere else."
        )
        raise SystemExit(1)
    print(
        f"  OK: sent {DEMO_AMOUNT_PAISE} (paise) for Rs "
        f"{DEMO_AMOUNT_PAISE / 100:.2f} -- Razorpay order.amount matches "
        "exactly. No rupee/paise conversion bug at this boundary."
    )
    return order


def write_checkout_html(key_id: str, order: dict) -> None:
    html = f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>AgentGuard Commerce -- Day 1 Razorpay spike checkout</title>
</head>
<body>
<h1>Day 1 Razorpay Test Mode checkout</h1>
<p>Order: <code>{order['id']}</code> -- Rs {DEMO_AMOUNT_PAISE / 100:.2f}</p>
<p>Test card: <code>{TEST_CARD_NUMBER}</code><br>{TEST_CARD_NOTE}</p>
<button id="pay-button">Pay Rs {DEMO_AMOUNT_PAISE / 100:.2f}</button>
<pre id="result" style="white-space: pre-wrap; border: 1px solid #ccc; padding: 1em; margin-top: 1em;"></pre>

<script src="https://checkout.razorpay.com/v1/checkout.js"></script>
<script>
document.getElementById("pay-button").onclick = function () {{
  var options = {{
    "key": "{key_id}",
    "amount": "{DEMO_AMOUNT_PAISE}",
    "currency": "{DEMO_CURRENCY}",
    "order_id": "{order['id']}",
    "name": "AgentGuard Commerce -- Day 1 spike",
    "description": "Throwaway diagnostic payment. Test Mode only.",
    "handler": function (response) {{
      document.getElementById("result").textContent =
        "razorpay_payment_id: " + response.razorpay_payment_id + "\\n" +
        "razorpay_order_id: "   + response.razorpay_order_id   + "\\n" +
        "razorpay_signature: "  + response.razorpay_signature  + "\\n\\n" +
        "Now run:\\n  python scripts/spike_razorpay.py --check-order " +
        response.razorpay_order_id;
    }},
    "theme": {{ "color": "#111111" }}
  }};
  var rzp = new Razorpay(options);
  rzp.open();
}};
</script>
</body>
</html>
"""
    CHECKOUT_HTML_PATH.write_text(html, encoding="utf-8")
    print(f"\nWrote {CHECKOUT_HTML_PATH}")
    print("Open that file in a browser, click Pay, and complete the payment")
    print(f"with test card {TEST_CARD_NUMBER} ({TEST_CARD_NOTE})")
    print(
        "This step needs a browser -- Razorpay does not support completing "
        "a standard card payment via a pure server-to-server API call, "
        "even in Test Mode (see this script's module docstring)."
    )


def check_order(client: razorpay.Client, order_id: str) -> None:
    print(f"Fetching order {order_id}...")
    order = client.order.fetch(order_id)
    print(f"  status: {order['status']}  amount_paid: {order['amount_paid']}  "
          f"amount_due: {order['amount_due']}")

    payments = client.order.payments(order_id)
    if not payments["items"]:
        print("  No payments recorded against this order yet.")
        return

    for payment in payments["items"]:
        print(
            f"  payment {payment['id']}: status={payment['status']} "
            f"captured={payment['captured']} method={payment['method']} "
            f"amount={payment['amount']}"
        )


def main() -> None:
    key_id, key_secret = load_credentials()
    client = razorpay.Client(auth=(key_id, key_secret))

    if len(sys.argv) >= 3 and sys.argv[1] == "--check-order":
        check_order(client, sys.argv[2])
        return

    verify_authentication(client)
    order = create_test_order(client)
    write_checkout_html(key_id, order)


if __name__ == "__main__":
    main()
