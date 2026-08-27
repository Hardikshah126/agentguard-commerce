/**
 * Proxies purchase confirmation to the FastAPI backend -- same same-origin/
 * server-only-backend-address principle as api/chat/route.ts and
 * api/cart/[cartId]/items/[itemId]/route.ts. Forwards the Authorization
 * header only; there is no request body to forward at all -- the backend
 * endpoint (POST /checkout/{cart_id}/confirm) takes none, and this route
 * doesn't invent one. The backend does the real ownership and amount
 * work (services/checkout/service.py); this route is not a security
 * boundary itself.
 */

const API_BASE_URL = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";

export async function POST(
  request: Request,
  { params }: { params: Promise<{ cartId: string }> },
) {
  const { cartId } = await params;
  const authorization = request.headers.get("authorization");

  const headers: Record<string, string> = {};
  if (authorization) {
    headers["Authorization"] = authorization;
  }

  const response = await fetch(
    `${API_BASE_URL}/checkout/${encodeURIComponent(cartId)}/confirm`,
    { method: "POST", headers },
  );

  const responseBody = await response.text();
  return new Response(responseBody, {
    status: response.status,
    headers: { "Content-Type": "application/json" },
  });
}
