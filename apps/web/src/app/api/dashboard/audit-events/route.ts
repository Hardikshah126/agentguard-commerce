/**
 * Proxies GET /dashboard/audit-events to the FastAPI backend, attaching
 * DASHBOARD_TOKEN server-side -- same convention as
 * app/api/dashboard/decisions/route.ts. Exists so
 * components/dashboard/AuditExplorer.tsx can re-fetch client-side on
 * page changes without ever putting the merchant token in browser-
 * reachable code.
 */

const API_BASE_URL = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";
const DASHBOARD_TOKEN = process.env.DASHBOARD_TOKEN ?? "";

export async function GET(request: Request) {
  const { search } = new URL(request.url);
  const response = await fetch(`${API_BASE_URL}/dashboard/audit-events${search}`, {
    headers: { Authorization: `Bearer ${DASHBOARD_TOKEN}` },
    cache: "no-store",
  });
  const body = await response.text();
  return new Response(body, {
    status: response.status,
    headers: { "Content-Type": "application/json" },
  });
}
