/**
 * Proxies synchronous payment verification to the FastAPI backend (Day 8,
 * payment-flow.md step 8a) -- same same-origin/server-only-backend-address
 * principle as api/payments/create/route.ts and
 * api/checkout/[cartId]/confirm/route.ts. Forwards the Authorization
 * header and the request body (razorpay_payment_id/razorpay_signature,
 * the values Razorpay Checkout's own success callback hands back)
 * unchanged; the backend does the real signature verification
 * (services/payments/service.py's verify_and_mark_paid, via
 * services/payments/razorpay_client.py's verify_checkout_signature) --
 * this route is not a security boundary itself and never sees
 * RAZORPAY_KEY_SECRET.
 */

const API_BASE_URL = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";

export async function POST(
  request: Request,
  { params }: { params: Promise<{ orderId: string }> },
) {
  const { orderId } = await params;
  const body = await request.text();
  const authorization = request.headers.get("authorization");

  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (authorization) {
    headers["Authorization"] = authorization;
  }

  const response = await fetch(
    `${API_BASE_URL}/payments/${encodeURIComponent(orderId)}/verify`,
    { method: "POST", headers, body },
  );

  const responseBody = await response.text();
  return new Response(responseBody, {
    status: response.status,
    headers: { "Content-Type": "application/json" },
  });
}
