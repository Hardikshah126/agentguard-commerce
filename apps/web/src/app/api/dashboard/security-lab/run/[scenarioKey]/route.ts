/**
 * Proxies POST /security-lab/run/{scenario_key} to the FastAPI backend,
 * attaching DASHBOARD_TOKEN server-side -- same pattern and same
 * reasoning as api/dashboard/decisions/route.ts and
 * api/dashboard/revenue/route.ts. The browser never sees the merchant
 * token; it only ever talks to this same-origin route.
 */

const API_BASE_URL = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";
const DASHBOARD_TOKEN = process.env.DASHBOARD_TOKEN ?? "";

export async function POST(
  request: Request,
  { params }: { params: Promise<{ scenarioKey: string }> },
) {
  const { scenarioKey } = await params;
  const response = await fetch(
    `${API_BASE_URL}/security-lab/run/${encodeURIComponent(scenarioKey)}`,
    { method: "POST", headers: { Authorization: `Bearer ${DASHBOARD_TOKEN}` } },
  );
  const body = await response.text();
  return new Response(body, {
    status: response.status,
    headers: { "Content-Type": "application/json" },
  });
}
