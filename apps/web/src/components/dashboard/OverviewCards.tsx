import { formatPaiseAsRupees } from "@/lib/format";
import type { DashboardSummary } from "@/lib/types";

/**
 * Day 11 spec section 2's eight named overview cards, in the given order.
 * Pure display -- all values come from the backend's GET /dashboard/summary
 * and GET /dashboard/agentguard (agentGuardEvaluations is the only field
 * not on DashboardSummary itself). No hardcoded numbers anywhere.
 */
export function OverviewCards({
  summary,
  agentGuardEvaluations,
  averageEvaluationLatencyMs,
}: {
  summary: DashboardSummary;
  agentGuardEvaluations: number;
  averageEvaluationLatencyMs: number | null;
}) {
  const cards: { label: string; value: string; accent?: "blocked" }[] = [
    { label: "Total Revenue", value: formatPaiseAsRupees(summary.total_revenue_paise) },
    { label: "Total Orders", value: String(summary.total_orders) },
    { label: "Paid Orders", value: String(summary.paid_orders) },
    { label: "Failed Orders", value: String(summary.failed_orders) },
    { label: "Blocked Transactions", value: String(summary.blocked_transactions), accent: "blocked" },
    { label: "AgentGuard Evaluations", value: String(agentGuardEvaluations) },
    { label: "Active Carts", value: String(summary.active_carts) },
    { label: "Converted Carts", value: String(summary.converted_carts) },
  ];

  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      {cards.map((card) => (
        <div
          key={card.label}
          className="flex flex-col gap-1 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800"
        >
          <span className="text-xs text-neutral-500">{card.label}</span>
          <span
            className={
              card.accent === "blocked" && summary.blocked_transactions > 0
                ? "text-xl font-semibold text-red-600 dark:text-red-400"
                : "text-xl font-semibold"
            }
          >
            {card.value}
          </span>
        </div>
      ))}
      <div className="col-span-2 flex flex-col gap-1 rounded-lg border border-dashed border-neutral-200 p-4 text-sm text-neutral-500 dark:border-neutral-800 sm:col-span-4">
        Average order value: {formatPaiseAsRupees(summary.average_order_value_paise)} · Inventory:{" "}
        {summary.inventory_items} products, {summary.low_stock_items} low stock · Average AgentGuard
        evaluation latency:{" "}
        {averageEvaluationLatencyMs !== null ? `${averageEvaluationLatencyMs.toFixed(1)}ms` : "Not tracked"}
      </div>
    </div>
  );
}
