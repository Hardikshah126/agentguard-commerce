/**
 * Day 11 spec section 13, restyled by the storytelling upgrade task's
 * "VISUAL ARCHITECTURE" section -- explanatory only, describing the
 * always-true architecture (docs/architecture.md section 1, AD-01/AD-02):
 * AgentGuard sits in-process between "AI requests a payment" and
 * "Razorpay is ever called", and BLOCK is a hard stop before that call.
 * This component renders no per-transaction runtime state and makes no
 * claim about any specific request -- the real, recorded per-decision
 * outcome (was Razorpay actually called for THIS transaction) is shown by
 * BlockedTransactionsPanel/AgentGuardDecisionTable from real stored data,
 * never fabricated here.
 *
 * The three boxes are deliberately three distinct visual layers (amber =
 * untrusted intelligence, dark = independent authorization, blue = money
 * execution) so the AI ≠ Authorization / AgentGuard = Authorization /
 * Razorpay = Execution distinction reads without any caption.
 */
export function PaymentSecurityVisual() {
  return (
    <section className="flex flex-col gap-4 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
      <div>
        <h2 className="font-semibold">How a Payment Is Authorized</h2>
        <p className="text-sm text-neutral-500">
          The AI can request a transaction. It cannot authorize one.
        </p>
      </div>

      <div className="flex flex-col items-center gap-1">
        <Layer
          tone="amber"
          title="🤖 AI"
          subtitle="Intelligence · Untrusted Request"
        />
        <Arrow />
        <Layer
          tone="dark"
          title="🛡 AGENTGUARD"
          subtitle="Independent Authorization · 6 Security Checks"
        />
        <Arrow />
        <div className="grid w-full max-w-xs grid-cols-2 gap-2 text-center font-mono text-xs">
          <span className="rounded border border-red-300 bg-red-50 px-2 py-1.5 text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-300">
            BLOCK
          </span>
          <span className="rounded border border-green-300 bg-green-50 px-2 py-1.5 text-green-800 dark:border-green-900 dark:bg-green-950 dark:text-green-300">
            ALLOW
          </span>
        </div>
        <Arrow />
        <Layer
          tone="blue"
          title="RAZORPAY"
          subtitle="Financial Execution"
        />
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

function Layer({
  tone, title, subtitle,
}: {
  tone: "amber" | "dark" | "blue";
  title: string;
  subtitle: string;
}) {
  const toneClass = {
    amber:
      "border-amber-400 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-300",
    dark: "border-neutral-900 bg-neutral-950 text-neutral-100 dark:border-neutral-100",
    blue: "border-blue-300 bg-blue-50 text-blue-900 dark:border-blue-900 dark:bg-blue-950/40 dark:text-blue-300",
  }[tone];

  return (
    <div className={`w-full max-w-xs rounded border px-4 py-2.5 text-center ${toneClass}`}>
      <p className="font-mono text-sm font-semibold tracking-wide">{title}</p>
      <p className="mt-0.5 text-[11px] opacity-80">{subtitle}</p>
    </div>
  );
}

function Arrow() {
  return (
    <span className="text-neutral-400" aria-hidden>
      ↓
    </span>
  );
}
