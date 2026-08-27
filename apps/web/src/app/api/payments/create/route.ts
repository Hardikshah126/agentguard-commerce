/**
 * Proxies payment attempts to the FastAPI backend -- same same-origin/
 * server-only-backend-address principle as api/chat/route.ts and
 * api/checkout/[cartId]/confirm/route.ts. Forwards the Authorization
 * header and the request body (requested_amount_paise) unchanged; the
 * backend does the real work (services/payments/service.py -> AgentGuard
 * -> Razorpay), this route is not a security boundary itself.
 */

const API_BASE_URL = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";

export async function POST(request: Request) {
  const body = await request.text();
  const authorization = request.headers.get("authorization");

  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (authorization) {
    headers["Authorization"] = authorization;
  }

  const response = await fetch(`${API_BASE_URL}/payments/create`, {
    method: "POST",
    headers,
    body,
  });

  const responseBody = await response.text();
  return new Response(responseBody, {
    status: response.status,
    headers: { "Content-Type": "application/json" },
  });
}
