import Link from "next/link";

import { AgentGuardDecisionTable } from "@/components/dashboard/AgentGuardDecisionTable";
import { AgentPermissions } from "@/components/dashboard/AgentPermissions";
import { AgentVsAgentGuardVisual } from "@/components/dashboard/AgentVsAgentGuardVisual";
import { AuditExplorer } from "@/components/dashboard/AuditExplorer";
import { BlockedTransactionsPanel } from "@/components/dashboard/BlockedTransactionsPanel";
import { InventoryWidget } from "@/components/dashboard/InventoryWidget";
import { MachineFacingVisual } from "@/components/dashboard/MachineFacingVisual";
import { OverviewCards } from "@/components/dashboard/OverviewCards";
import { PaymentSecurityVisual } from "@/components/dashboard/PaymentSecurityVisual";
import { RevenueChart } from "@/components/dashboard/RevenueChart";
import { SecurityPosture } from "@/components/dashboard/SecurityPosture";
import {
  getAgentGuardSummary,
  getAgents,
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
  const [summary, agentGuardSummary, inventory, recentDecisions, agents] = await Promise.all([
    getDashboardSummary(),
    getAgentGuardSummary(),
    getInventory(),
    getDecisions({ limit: 50, sort: "created_at_desc" }),
    getAgents(),
  ]);

  const latestDecision = recentDecisions.decisions[0] ?? null;

  return (
    <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6 p-8">
      <header className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">AgentGuard Command Center</h1>
          <p className="text-sm text-neutral-500">
            The AI can request a transaction. It cannot authorize one. AI activity is
            observable, bounded and independently authorized. Read-only.
          </p>
        </div>
        <Link
          href="/dashboard/security-lab"
          className="shrink-0 rounded border border-neutral-300 px-3 py-2 text-sm font-medium text-neutral-900 hover:bg-neutral-50 dark:border-neutral-700 dark:text-neutral-100 dark:hover:bg-neutral-900"
        >
          🧪 Security Lab →
        </Link>
      </header>

      {/*
        Storytelling upgrade task, "COMMAND CENTER" section: security
        activity, ALLOW/BLOCK activity, block reasons, decisions, and the
        transaction timeline come first -- revenue/orders/inventory move
        into a clearly secondary "Business Metrics" section further down.
        Nothing below is removed, only reordered.
      */}
      <PaymentSecurityVisual />

      {latestDecision && (
        <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
          <div className="flex items-center justify-between gap-3">
            <div>
              <h2 className="font-semibold">Recent Security Activity</h2>
              <p className="text-xs text-neutral-500">
                The most recent real AgentGuard evaluation ({latestDecision.customer_label},{" "}
                {new Date(latestDecision.created_at).toLocaleString()}).
              </p>
            </div>
            {latestDecision.order_id && (
              <Link
                href={`/dashboard/orders/${latestDecision.order_id}`}
                className="shrink-0 text-xs text-neutral-500 underline"
              >
                View Order Investigation →
              </Link>
            )}
          </div>
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <AgentVsAgentGuardVisual
              requestedAmountPaise={latestDecision.requested_amount_paise}
              authoritativeAmountPaise={latestDecision.authoritative_amount_paise}
              decision={latestDecision.decision}
              razorpayCalled={latestDecision.decision === "ALLOW"}
              checks={latestDecision.checks}
            />
            <SecurityPosture checks={latestDecision.checks} decision={latestDecision.decision} />
          </div>
        </section>
      )}

      <BlockedTransactionsPanel decisions={recentDecisions.decisions} />

      <AgentGuardDecisionTable />

      <AuditExplorer />

      <AgentPermissions agents={agents} />

      <MachineFacingVisual />

      <div className="mt-2 flex flex-col gap-4 border-t border-neutral-200 pt-6 dark:border-neutral-800">
        <h2 className="text-sm font-semibold text-neutral-500">Business Metrics</h2>

        <OverviewCards
          summary={summary}
          agentGuardEvaluations={agentGuardSummary.total_evaluations}
          averageEvaluationLatencyMs={agentGuardSummary.average_evaluation_latency_ms}
        />

        <RevenueChart />

        <InventoryWidget inventory={inventory} />
      </div>
    </main>
  );
}
