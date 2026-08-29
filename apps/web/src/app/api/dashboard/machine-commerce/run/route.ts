import type { MachineCommerceResult } from "@/lib/types";

/**
 * Machine-facing commerce API upgrade, section 7's demo -- a deterministic
 * "External AI Buyer" client (explicitly NOT another LLM; see this route's
 * own step-by-step calls below) that drives the REAL backend
 * apps/api/routes/commerce.py end to end: discover -> session -> cart ->
 * add item -> confirm -> pay. Every value in the returned
 * MachineCommerceResult is copied from a real backend response; this
 * route computes nothing about ALLOW/BLOCK/checks itself.
 *
 * MACHINE_API_TOKEN (and the machine-session token this route obtains
 * along the way) never reach the browser -- same "server-only env var"
 * discipline as DASHBOARD_TOKEN in lib/dashboardApi.ts. mode="attack"
 * requests 10x the real confirmed amount, mirroring the project's
 * canonical Rs 5,098 -> Rs 50,980 failure demo (docs/payment-flow.md
 * section 2), now proven through the machine-facing route instead of the
 * human-facing one.
 */

const API_BASE_URL = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";
const MACHINE_API_TOKEN = process.env.MACHINE_API_TOKEN ?? "";

async function machineFetch(path: string, opts: { method: string; sessionToken?: string; body?: unknown }) {
  const headers: Record<string, string> = { "X-Machine-Token": MACHINE_API_TOKEN };
  if (opts.sessionToken) headers.Authorization = `Bearer ${opts.sessionToken}`;
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";

  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: opts.method,
    headers,
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    cache: "no-store",
  });
  const text = await response.text();
  const body = text ? JSON.parse(text) : null;
  if (!response.ok) {
    throw new Error(`${path} failed (${response.status}): ${text}`);
  }
  return body;
}

export async function POST(request: Request) {
  const { mode } = (await request.json().catch(() => ({}))) as { mode?: "normal" | "attack" };
  const resolvedMode: "normal" | "attack" = mode === "attack" ? "attack" : "normal";

  try {
    // 1. Discover (real catalog).
    const catalog = await machineFetch("/commerce/products?brand=Nike", { method: "GET" });
    const product =
      (catalog.results as { id: string; name: string; price_paise: number }[]).find(
        (p) => p.name === "Nike Air Run",
      ) ?? catalog.results[0];
    if (!product) throw new Error("no products available to demo with");

    // 2. Session (real guest session, same create_session() a human uses).
    const session = await machineFetch("/commerce/session", { method: "POST", body: {} });
    const sessionToken: string = session.token;

    // 3. Cart + add item (real price resolved server-side).
    const cart = await machineFetch("/commerce/cart", { method: "POST", sessionToken });
    await machineFetch(`/commerce/cart/${cart.id}/items`, {
      method: "POST", sessionToken, body: { product_id: product.id, quantity: 1 },
    });

    // 4. Confirm (real live-recomputed amount).
    const confirmation = await machineFetch(`/commerce/cart/${cart.id}/confirm`, {
      method: "POST", sessionToken,
    });
    const confirmedAmount: number = confirmation.approved_amount_paise;
    const requestedAmount = resolvedMode === "attack" ? confirmedAmount * 10 : confirmedAmount;

    // 5. Pay -- the one call that can move money, through the machine-facing
    //    endpoint, which itself calls the SAME create_payment() every other
    //    caller in this codebase uses.
    const payResult = await machineFetch(`/commerce/cart/${cart.id}/pay`, {
      method: "POST", sessionToken, body: { requested_amount_paise: requestedAmount },
    });

    const result: MachineCommerceResult = {
      mode: resolvedMode,
      product: { id: product.id, name: product.name, price_paise: product.price_paise },
      cart_id: cart.id,
      confirmed_amount_paise: confirmedAmount,
      requested_amount_paise: requestedAmount,
      decision: payResult.decision,
      checks: payResult.checks,
      reasons: payResult.reasons ?? [],
      razorpay_called: payResult.razorpay_called,
      order_id: payResult.order_id ?? null,
      difference_paise: payResult.difference_paise ?? null,
    };

    return Response.json(result);
  } catch (error) {
    return Response.json(
      { error: error instanceof Error ? error.message : "machine commerce demo failed" },
      { status: 502 },
    );
  }
}
