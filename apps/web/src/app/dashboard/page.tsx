import { AgentGuardDecisionTable } from "@/components/dashboard/AgentGuardDecisionTable";
import { BlockedTransactionsPanel } from "@/components/dashboard/BlockedTransactionsPanel";
import { InventoryWidget } from "@/components/dashboard/InventoryWidget";
import { OverviewCards } from "@/components/dashboard/OverviewCards";
import { PaymentSecurityVisual } from "@/components/dashboard/PaymentSecurityVisual";
import { RevenueChart } from "@/components/dashboard/RevenueChart";
import {
  getAgentGuardSummary,
  getDashboardSummary,
  getDecisions,
  getInventory,
} from "@/lib/dashboardApi";

/**
 * Day 11: AgentGuard Command Center -- a read-only merchant dashboard over
 * the existing security architecture (docs/implementation-plan.md's Day 11
 * entry, apps/api/main.py's own "buildathon-appropriate substitute for
 * real structured logging/metrics" note). Nothing on this page writes
 * anything: every value below is a straight read from
 * services/analytics/service.py via GET /dashboard/* (apps/api/routes/
 * dashboard.py), gated by a merchant-only credential distinct from a
 * customer's session token (apps/api/auth.py's require_merchant).
 *
 * Server Component, same convention as app/page.tsx's catalog grid --
 * the four summary-shaped fetches below run once per page load, server
 * side, using DASHBOARD_TOKEN (never sent to the browser). The two
 * genuinely interactive pieces (the decision table's sort/pagination, the
 * revenue chart's Daily/Weekly/Monthly control) are Client Components that
 * re-fetch through same-origin proxy routes instead (api/dashboard/
 * decisions, api/dashboard/revenue) -- see those files for why.
 */
export default async function DashboardPage() {
  const [summary, agentGuardSummary, inventory, recentDecisions] = await Promise.all([
    getDashboardSummary(),
    getAgentGuardSummary(),
    getInventory(),
    getDecisions({ limit: 50, sort: "created_at_desc" }),
  ]);

  return (
    <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6 p-8">
      <header>
        <h1 className="text-2xl font-semibold">AgentGuard Command Center</h1>
        <p className="text-sm text-neutral-500">
          AI can request actions. AgentGuard independently evaluates them.
          Only authorized, validated transactions reach payment. Read-only.
        </p>
      </header>

      <OverviewCards summary={summary} agentGuardEvaluations={agentGuardSummary.total_evaluations} />

      <RevenueChart />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <BlockedTransactionsPanel decisions={recentDecisions.decisions} />
        <InventoryWidget inventory={inventory} />
      </div>

      <AgentGuardDecisionTable />

      <PaymentSecurityVisual />
    </main>
  );
}
