import { formatPaiseAsRupees } from "@/lib/format";
import type { AgentGuardDecision } from "@/lib/types";

/**
 * Day 11 spec section 11. `decisions` is a recent, already-fetched page
 * (apps/web/src/app/dashboard/page.tsx fetches decisions once, server-side,
 * for this panel) -- filtered to BLOCK here, never re-fetched or
 * recomputed. "Primary block reason" is reasons[0] exactly as
 * services/agentguard/evaluate.py recorded it, first-appended-first-shown
 * (see that module for the order reasons are appended in); no ranking
 * logic invented here.
 */
export function BlockedTransactionsPanel({ decisions }: { decisions: AgentGuardDecision[] }) {
  const blocked = decisions.filter((d) => d.decision === "BLOCK").slice(0, 5);

  return (
    <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
      <h2 className="font-semibold">Recent Blocked Transactions</h2>
      {blocked.length === 0 ? (
        <p className="rounded border border-dashed border-neutral-300 p-4 text-center text-sm text-neutral-500 dark:border-neutral-700">
          No blocked transactions recorded yet.
        </p>
      ) : (
        <ul className="flex flex-col gap-3">
          {blocked.map((decision) => (
            <li
              key={decision.id}
              className="rounded border border-red-300 bg-red-50 p-3 text-sm dark:border-red-900 dark:bg-red-950"
            >
              <div className="mb-2 flex items-center justify-between">
                <span className="font-medium text-red-800 dark:text-red-300">🔴 BLOCKED</span>
                <span className="text-xs text-neutral-500">
                  {new Date(decision.created_at).toLocaleString()}
                </span>
              </div>
              <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-red-900 dark:text-red-200">
                <span>Requested</span>
                <span className="text-right font-mono">
                  {decision.requested_amount_paise !== null
                    ? formatPaiseAsRupees(decision.requested_amount_paise)
                    : "—"}
                </span>
                <span>Expected</span>
                <span className="text-right font-mono">
                  {formatPaiseAsRupees(decision.authoritative_amount_paise)}
                </span>
              </div>
              {decision.reasons[0] && (
                <p className="mt-2 border-t border-red-200 pt-2 text-red-800 dark:border-red-900 dark:text-red-300">
                  Reason: {decision.reasons[0]}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
