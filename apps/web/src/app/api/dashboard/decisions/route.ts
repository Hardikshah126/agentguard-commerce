/**
 * Proxies GET /dashboard/decisions to the FastAPI backend, attaching
 * DASHBOARD_TOKEN server-side (apps/web/src/lib/dashboardApi.ts's own
 * doc comment explains why this is a separate credential from a customer
 * session token). Exists so components/dashboard/AgentGuardDecisionTable.tsx
 * can re-fetch client-side on sort/page changes (for real loading states,
 * Day 11 spec section 8) without ever putting the merchant token in
 * browser-reachable code -- the browser only ever talks to this
 * same-origin route, which needs no credential of its own.
 */

const API_BASE_URL = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";
const DASHBOARD_TOKEN = process.env.DASHBOARD_TOKEN ?? "";

export async function GET(request: Request) {
  const { search } = new URL(request.url);
  const response = await fetch(`${API_BASE_URL}/dashboard/decisions${search}`, {
    headers: { Authorization: `Bearer ${DASHBOARD_TOKEN}` },
    cache: "no-store",
  });
  const body = await response.text();
  return new Response(body, {
    status: response.status,
    headers: { "Content-Type": "application/json" },
  });
}
