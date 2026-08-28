/**
 * Upgrade task section 5 -- "Do NOT create an arbitrary risk score."
 * The only number this component ever shows is a plain count of real
 * PASS results out of the real six checks -- no percentage, no weighting,
 * no invented scale. Renders nothing (null) when `checks` isn't
 * available, rather than a fabricated "0/6" or a fake default. Reused by
 * both the customer checkpoint (components/payment/AgentGuardCheckpoint.tsx)
 * and merchant-facing surfaces (Security Lab, Command Center) -- loosely
 * typed over the check-status record so it works with either
 * lib/types.ts's PaymentCheckName or AgentGuardCheckName keys without
 * requiring those two (currently separately declared, identically
 * shaped) types to be unified first.
 */
export function SecurityPosture({
  checks, decision,
}: {
  checks: Record<string, "PASS" | "FAIL"> | null;
  decision: "ALLOW" | "BLOCK" | null;
}) {
  if (!checks) return null;

  const statuses = Object.values(checks);
  const passed = statuses.filter((s) => s === "PASS").length;
  const total = statuses.length;
  const failedNames = Object.entries(checks)
    .filter(([, status]) => status === "FAIL")
    .map(([name]) => name.replace(/_/g, " "));

  return (
    <div className="rounded border border-neutral-800 bg-neutral-900 p-3">
      <p className="text-[11px] font-semibold uppercase tracking-wide text-neutral-400">
        AgentGuard Security
      </p>
      <p className="mt-1 font-mono text-lg text-white">
        {passed} / {total} checks passed
      </p>
      {decision === "ALLOW" && (
        <p className="mt-1 text-sm font-medium text-green-400">🟢 TRANSACTION AUTHORIZED</p>
      )}
      {decision === "BLOCK" && (
        <p className="mt-1 text-sm font-medium text-red-400">🔴 TRANSACTION BLOCKED</p>
      )}
      {failedNames.length > 0 && (
        <p className="mt-1 text-xs text-neutral-400">
          Failed: {failedNames.join(", ")}
        </p>
      )}
    </div>
  );
}
