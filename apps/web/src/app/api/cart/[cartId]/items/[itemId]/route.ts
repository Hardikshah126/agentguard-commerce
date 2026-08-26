/**
 * Proxies cart item removal to the FastAPI backend -- same same-origin/
 * server-only-backend-address principle as api/chat/route.ts. Forwards the
 * Authorization header; the backend does the real ownership check
 * (apps/api/auth.py's require_session), this route is not a security
 * boundary itself.
 */

const API_BASE_URL = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";

export async function DELETE(
  request: Request,
  { params }: { params: Promise<{ cartId: string; itemId: string }> },
) {
  const { cartId, itemId } = await params;
  const authorization = request.headers.get("authorization");

  const headers: Record<string, string> = {};
  if (authorization) {
    headers["Authorization"] = authorization;
  }

  const response = await fetch(
    `${API_BASE_URL}/cart/${encodeURIComponent(cartId)}/items/${encodeURIComponent(itemId)}`,
    { method: "DELETE", headers },
  );

  const responseBody = await response.text();
  return new Response(responseBody, {
    status: response.status,
    headers: { "Content-Type": "application/json" },
  });
}
