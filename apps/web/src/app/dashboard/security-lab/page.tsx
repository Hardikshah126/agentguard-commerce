import Link from "next/link";

import { SecurityLabRunner } from "@/components/dashboard/SecurityLabRunner";
import { getSecurityLabScenarios } from "@/lib/dashboardApi";

/**
 * Upgrade task section 1: AgentGuard Security Lab -- a merchant-facing
 * tool to run controlled scenarios against the REAL AgentGuard/payment
 * path. See services/security_lab/service.py's module docstring for the
 * full security model (narrow, named fixtures only; no generic state-
 * injection endpoint; never calls Razorpay directly).
 */
export default async function SecurityLabPage() {
  const { scenarios } = await getSecurityLabScenarios();

  return (
    <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6 p-8">
      <header>
        <Link href="/dashboard" className="text-sm text-neutral-500 underline">
          ← Command Center
        </Link>
        <h1 className="mt-2 text-2xl font-semibold">🛡 AgentGuard Security Lab</h1>
        <p className="text-sm text-neutral-500">
          See what happens when an AI tries something it shouldn&apos;t.
        </p>
        <p className="mt-1 text-xs text-neutral-500">
          Every scenario runs the real create_payment() / AgentGuard.evaluate() path against
          fresh, real fixture data. AgentGuard remains authoritative -- results are never
          hardcoded.
        </p>
      </header>

      <SecurityLabRunner scenarios={scenarios} />
    </main>
  );
}
