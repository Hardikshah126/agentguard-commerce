import { formatPaiseAsRupees } from "@/lib/format";
import type { AgentInfo } from "@/lib/types";

/**
 * Upgrade task section 9 -- a read-only visualization of the existing
 * agent authorization architecture. No new permission-management backend:
 * every field here is a straight read of the agents/merchants tables
 * (services/analytics/service.py's get_agents), and nothing in this
 * component can modify agent status or the transaction limit -- there is
 * no form, no mutation call, no local override of any field below.
 *
 * CAPABILITIES lists the real tool names services/agent/tools.py exposes
 * to the agent (search_products/get_product/recommend_products,
 * add_to_cart/remove_from_cart/get_cart, confirm_purchase/request_payment)
 * grouped into the three categories the Upgrade task's mockup names --
 * not a database-backed permission list (the agents table has no
 * capabilities column), but a description of the actual, current tool
 * surface, not an invented one.
 *
 * PAYMENT AUTHORITY is always "Direct payment authorization: not granted"
 * -- request_payment only ever reaches services/payments/service.py's
 * create_payment(), which always routes through AgentGuard.evaluate()
 * before any Razorpay call (AD-01/AD-02, the "one door" property). The
 * agent itself has no code path that authorizes a charge directly, so
 * this line is a fixed statement of that real architectural invariant,
 * not a per-agent toggle.
 */
const CAPABILITY_GROUPS = [
  { label: "Search products", tools: "search_products, get_product, recommend_products" },
  { label: "Modify cart", tools: "add_to_cart, remove_from_cart, get_cart" },
  { label: "Request payment", tools: "confirm_purchase, request_payment" },
] as const;

export function AgentPermissions({ agents }: { agents: AgentInfo[] }) {
  return (
    <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
      <div>
        <h2 className="font-semibold">Agent Permissions</h2>
        <p className="text-xs text-neutral-500">
          Read-only view of the existing agent authorization architecture.
        </p>
      </div>

      {agents.length === 0 ? (
        <p className="rounded border border-dashed border-neutral-300 p-4 text-center text-sm text-neutral-500 dark:border-neutral-700">
          No agents found.
        </p>
      ) : (
        <ul className="flex flex-col gap-4">
          {agents.map((agent) => (
            <li
              key={agent.agent_id}
              className="rounded border border-neutral-800 bg-neutral-900 p-4"
            >
              <div className="flex items-center justify-between gap-3">
                <div>
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-neutral-400">
                    Agent
                  </p>
                  <p className="font-mono text-sm text-white">{agent.agent_id}</p>
                </div>
                <span
                  className={
                    agent.status === "active"
                      ? "flex items-center gap-1.5 rounded border border-green-800 bg-green-950/50 px-2 py-1 text-xs font-medium text-green-400"
                      : "flex items-center gap-1.5 rounded border border-neutral-700 bg-neutral-950 px-2 py-1 text-xs font-medium text-neutral-400"
                  }
                >
                  <span aria-hidden>{agent.status === "active" ? "●" : "○"}</span>
                  {agent.status.toUpperCase()}
                </span>
              </div>

              <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-neutral-400">
                    Capabilities
                  </p>
                  <ul className="mt-1 flex flex-col gap-0.5 text-xs text-neutral-300">
                    {CAPABILITY_GROUPS.map((group) => (
                      <li key={group.label} className="flex items-start gap-1.5">
                        <span aria-hidden className="text-green-400">✓</span>
                        <span>
                          {group.label}
                          <span className="text-neutral-500"> ({group.tools})</span>
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>

                <div>
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-neutral-400">
                    Payment Authority
                  </p>
                  <p className="mt-1 flex items-start gap-1.5 text-xs text-neutral-300">
                    <span aria-hidden className="text-red-400">✕</span>
                    <span>
                      Direct payment authorization
                      <span className="text-neutral-500"> (every request_payment call is independently evaluated by AgentGuard)</span>
                    </span>
                  </p>

                  <p className="mt-3 text-[11px] font-semibold uppercase tracking-wide text-neutral-400">
                    Autonomous Transaction Limit
                  </p>
                  <p className="mt-1 font-mono text-lg text-white">
                    {formatPaiseAsRupees(agent.max_autonomous_amount_paise)}
                  </p>
                </div>
              </div>

              <p className="mt-3 text-[11px] text-neutral-500">
                Role: {agent.role} · Registered {new Date(agent.created_at).toLocaleDateString()}
              </p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
