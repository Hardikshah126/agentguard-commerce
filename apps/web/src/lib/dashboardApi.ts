import type {
  AgentGuardSummary,
  AgentInfo,
  DashboardSummary,
  DecisionsPage,
  Inventory,
  OrderDetail,
  RevenuePeriod,
  SecurityLabScenarioList,
} from "./types";

/**
 * Server-only fetch helpers for the Day 11 merchant dashboard
 * (apps/web/src/app/dashboard/page.tsx). Same "server-only env var, no
 * NEXT_PUBLIC_ prefix" pattern as lib/api.ts's API_BASE_URL -- these
 * functions only ever run in a Server Component or a Next.js route
 * handler (apps/web/src/app/api/dashboard/*), never in the browser, so
 * DASHBOARD_TOKEN never reaches client JS. It authenticates the merchant
 * principal against apps/api/auth.py's require_merchant -- a different,
 * separate credential from a customer's session bearer token (never mix
 * the two).
 */
const API_BASE_URL = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";
const DASHBOARD_TOKEN = process.env.DASHBOARD_TOKEN ?? "";

function authHeaders(): Record<string, string> {
  return { Authorization: `Bearer ${DASHBOARD_TOKEN}` };
}

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    headers: authHeaders(),
    cache: "no-store",
  });
  if (!response.ok) {
    throw new Error(`Dashboard request failed: ${path} (${response.status})`);
  }
  return response.json();
}

export function getDashboardSummary(): Promise<DashboardSummary> {
  return getJson<DashboardSummary>("/dashboard/summary");
}

export function getAgentGuardSummary(): Promise<AgentGuardSummary> {
  return getJson<AgentGuardSummary>("/dashboard/agentguard");
}

export function getRevenueSeries(groupBy: "day" | "week" | "month"): Promise<RevenuePeriod[]> {
  return getJson<RevenuePeriod[]>(`/dashboard/revenue?group_by=${groupBy}`);
}

export function getDecisions(params: {
  limit?: number;
  offset?: number;
  sort?: "created_at_desc" | "created_at_asc";
} = {}): Promise<DecisionsPage> {
  const query = new URLSearchParams();
  if (params.limit !== undefined) query.set("limit", String(params.limit));
  if (params.offset !== undefined) query.set("offset", String(params.offset));
  if (params.sort) query.set("sort", params.sort);
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return getJson<DecisionsPage>(`/dashboard/decisions${suffix}`);
}

export function getInventory(): Promise<Inventory> {
  return getJson<Inventory>("/dashboard/inventory");
}

export function getSecurityLabScenarios(): Promise<SecurityLabScenarioList> {
  return getJson<SecurityLabScenarioList>("/security-lab/scenarios");
}

export function getAgents(): Promise<AgentInfo[]> {
  return getJson<AgentInfo[]>("/dashboard/agents");
}

export async function getOrderDetail(orderId: string): Promise<OrderDetail | null> {
  const response = await fetch(`${API_BASE_URL}/dashboard/orders/${orderId}`, {
    headers: authHeaders(),
    cache: "no-store",
  });
  if (response.status === 404) return null;
  if (!response.ok) {
    throw new Error(`Dashboard request failed: /dashboard/orders/${orderId} (${response.status})`);
  }
  return response.json();
}
