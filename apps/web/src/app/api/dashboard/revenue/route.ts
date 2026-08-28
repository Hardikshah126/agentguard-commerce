/**
 * Proxies GET /dashboard/revenue to the FastAPI backend -- same pattern
 * and same reasoning as ../decisions/route.ts, for
 * components/dashboard/RevenueChart.tsx's Daily/Weekly/Monthly control.
 */

const API_BASE_URL = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";
const DASHBOARD_TOKEN = process.env.DASHBOARD_TOKEN ?? "";

export async function GET(request: Request) {
  const { search } = new URL(request.url);
  const response = await fetch(`${API_BASE_URL}/dashboard/revenue${search}`, {
    headers: { Authorization: `Bearer ${DASHBOARD_TOKEN}` },
    cache: "no-store",
  });
  const body = await response.text();
  return new Response(body, {
    status: response.status,
    headers: { "Content-Type": "application/json" },
  });
}
