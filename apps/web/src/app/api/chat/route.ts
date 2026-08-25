/**
 * Proxies chat requests to the FastAPI backend. Exists so the browser
 * never learns the backend's address -- same-origin only, matching
 * lib/api.ts's server-only API_BASE_URL for the catalog search calls.
 */

const API_BASE_URL = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";

export async function POST(request: Request) {
  const body = await request.text();

  const response = await fetch(`${API_BASE_URL}/agent/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body,
  });

  const responseBody = await response.text();
  return new Response(responseBody, {
    status: response.status,
    headers: { "Content-Type": "application/json" },
  });
}
