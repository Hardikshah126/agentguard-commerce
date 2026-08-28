/**
 * Day 11 spec section 13 -- explanatory only, describing the always-true
 * architecture (docs/architecture.md section 1, AD-01/AD-02): AgentGuard
 * sits in-process between "AI requests a payment" and "Razorpay is ever
 * called", and BLOCK is a hard stop before that call. This component
 * renders no per-transaction runtime state and makes no claim about any
 * specific request -- the real, recorded per-decision outcome (was
 * Razorpay actually called for THIS transaction) is shown by
 * BlockedTransactionsPanel/AgentGuardDecisionTable from real stored data,
 * never fabricated here.
 */
const STEPS = [
  "AI REQUEST",
  "UNTRUSTED REQUEST",
  "AGENTGUARD",
  "6 SECURITY CHECKS",
  "ALLOW / BLOCK",
  "PAYMENT SERVICE",
  "RAZORPAY",
];

export function PaymentSecurityVisual() {
  return (
    <section className="flex flex-col gap-4 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
      <div>
        <h2 className="font-semibold">How a Payment Is Authorized</h2>
        <p className="text-sm text-neutral-500">
          AI can request actions. AgentGuard independently evaluates them.
          Only authorized, validated transactions reach payment.
        </p>
      </div>

      <div className="flex flex-col items-center gap-1 font-mono text-sm">
        {STEPS.map((step, i) => (
          <div key={step} className="flex flex-col items-center gap-1">
            <span className="rounded border border-neutral-300 bg-neutral-50 px-3 py-1.5 dark:border-neutral-700 dark:bg-neutral-900">
              {step}
            </span>
            {i < STEPS.length - 1 && <span className="text-neutral-400">↓</span>}
          </div>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-2">
        <div className="rounded border border-red-300 bg-red-50 p-3 text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-300">
          <p className="font-medium">BLOCK</p>
          <p>Payment stops. Razorpay is not called.</p>
        </div>
        <div className="rounded border border-green-300 bg-green-50 p-3 text-green-800 dark:border-green-900 dark:bg-green-950 dark:text-green-300">
          <p className="font-medium">ALLOW</p>
          <p>Payment may proceed through the existing payment flow.</p>
        </div>
      </div>
    </section>
  );
}
