import { formatPaiseAsRupees } from "@/lib/format";

/**
 * Upgrade task section 3/7 -- the core product story, visualized: the AI
 * agent's request is untrusted; AgentGuard independently derives the
 * authoritative amount; only ALLOW reaches Razorpay. This is explanatory
 * UI, not a live runtime graph -- every number/decision shown here comes
 * from the caller's real data (a real create_payment()/evaluate() result)
 * or is explicitly rendered as "not yet evaluated" when that data isn't
 * available (e.g. a Security Lab scenario rejected before AgentGuard ever
 * ran -- decision is null, never silently shown as BLOCK).
 *
 * Storytelling upgrade: `checks`, when the caller has real check results,
 * drives the "N / 6 checks passed" line and the amount-mismatch flag
 * below -- both purely derived from the same real data already being
 * rendered elsewhere on the page, never a second computation.
 */
export function AgentVsAgentGuardVisual({
  requestedAmountPaise, authoritativeAmountPaise, decision, razorpayCalled, checks = null,
}: {
  requestedAmountPaise: number | null;
  authoritativeAmountPaise: number | null;
  decision: "ALLOW" | "BLOCK" | null;
  razorpayCalled: boolean;
  checks?: Record<string, "PASS" | "FAIL"> | null;
}) {
  const mismatch =
    requestedAmountPaise !== null &&
    authoritativeAmountPaise !== null &&
    requestedAmountPaise !== authoritativeAmountPaise;

  const passed = checks ? Object.values(checks).filter((s) => s === "PASS").length : null;
  const total = checks ? Object.values(checks).length : null;

  return (
    <div className="flex flex-col items-stretch gap-2">
      <div className="rounded border border-amber-400 bg-amber-50 p-3 dark:border-amber-800 dark:bg-amber-950/40">
        <p className="text-xs font-semibold tracking-wide text-amber-800 dark:text-amber-400">
          🤖 AI REQUEST
        </p>
        <p className="mt-1 font-mono text-lg text-neutral-900 dark:text-neutral-100">
          {requestedAmountPaise !== null ? formatPaiseAsRupees(requestedAmountPaise) : "—"}
        </p>
        <p className="mt-1 text-xs text-amber-700 dark:text-amber-500">UNTRUSTED</p>
      </div>

      <Arrow warning={mismatch} label={mismatch ? "MISMATCH" : undefined} />

      <div className="rounded border border-neutral-900 bg-neutral-950 p-3 text-neutral-100 dark:border-neutral-100">
        <p className="text-xs font-semibold tracking-wide">🛡 AUTHORITATIVE CART</p>
        <p className="mt-1 font-mono text-lg">
          {authoritativeAmountPaise !== null ? formatPaiseAsRupees(authoritativeAmountPaise) : "—"}
        </p>
        <p className="mt-1 text-xs text-neutral-400">Independent Verification · 6 Security Checks</p>
      </div>

      <Arrow />

      {decision === null ? (
        <div className="rounded border border-neutral-300 bg-neutral-50 p-3 text-center dark:border-neutral-700 dark:bg-neutral-900">
          <p className="text-sm font-semibold text-neutral-600 dark:text-neutral-400">NOT EVALUATED BY AGENTGUARD</p>
          <p className="mt-1 text-xs text-neutral-500">
            Rejected earlier, before AgentGuard ran.
          </p>
        </div>
      ) : decision === "ALLOW" ? (
        <div className="rounded border border-green-700 bg-green-950/60 p-3 text-center">
          {passed !== null && total !== null && (
            <p className="text-xs font-semibold tracking-wide text-green-500">
              {passed} / {total} CHECKS PASSED
            </p>
          )}
          <p className="mt-1 text-sm font-semibold text-green-400">🟢 ALLOW</p>
        </div>
      ) : (
        <div className="rounded border border-red-700 bg-red-950/60 p-3 text-center">
          {passed !== null && total !== null && (
            <p className="text-xs font-semibold tracking-wide text-red-500">
              {passed} / {total} CHECKS PASSED
            </p>
          )}
          <p className="mt-1 text-sm font-semibold text-red-400">🔴 BLOCK</p>
        </div>
      )}

      <Arrow />

      <div
        className={
          razorpayCalled
            ? "rounded border border-green-300 bg-green-50 p-2 text-center text-sm font-medium text-green-800 dark:border-green-900 dark:bg-green-950 dark:text-green-400"
            : "rounded border border-red-300 bg-red-50 p-2 text-center text-sm font-medium text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-400"
        }
      >
        {razorpayCalled ? "RAZORPAY" : "RAZORPAY · 0 CALLS"}
      </div>
    </div>
  );
}

function Arrow({ warning = false, label }: { warning?: boolean; label?: string }) {
  return (
    <div className="flex flex-col items-center gap-0.5" aria-hidden>
      <span className={warning ? "text-amber-500" : "text-neutral-400"}>↓</span>
      {label && (
        <span className="text-[10px] font-semibold tracking-wide text-amber-600 dark:text-amber-500">
          ⚠ {label}
        </span>
      )}
    </div>
  );
}
