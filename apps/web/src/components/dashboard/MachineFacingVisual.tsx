import Link from "next/link";

/**
 * Storytelling upgrade task, "MACHINE-FACING STORY" section -- originally
 * explanatory-only ("no machine-facing commerce endpoint exists in this
 * build"). The machine-facing commerce API upgrade (apps/api/routes/
 * commerce.py) made that literally true: MACHINE COMMERCE API is no longer
 * hypothetical, so its box is drawn solid, like AGENTGUARD's, and links to
 * the real demo (app/dashboard/machine-commerce/page.tsx). This component
 * still renders no per-transaction runtime state of its own -- the real,
 * per-run result is shown by MachineCommerceRunner on that page, never
 * fabricated here.
 */
export function MachineFacingVisual() {
  return (
    <section className="flex flex-col gap-4 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="font-semibold">Beyond a Human Customer</h2>
          <p className="text-sm text-neutral-500">
            AgentGuard also gates an external AI buyer -- not just this store&apos;s own
            shopping agent.
          </p>
        </div>
        <Link
          href="/dashboard/machine-commerce"
          className="shrink-0 rounded border border-neutral-300 px-3 py-2 text-sm font-medium text-neutral-900 hover:bg-neutral-50 dark:border-neutral-700 dark:text-neutral-100 dark:hover:bg-neutral-900"
        >
          🤖 Machine Commerce →
        </Link>
      </div>

      <div className="flex flex-col items-center gap-1">
        <Box label="🤖 AI BUYER" detail="an external agent, not this store's shopping assistant" />
        <Arrow />
        <Box label="MACHINE COMMERCE API" detail="apps/api/routes/commerce.py -- a real endpoint" strong />
        <Arrow />
        <Box label="🛡 AGENTGUARD" detail="the same evaluate() path this page's data comes from" strong />
        <Arrow />
        <div className="grid w-full max-w-xs grid-cols-2 gap-2 text-center font-mono text-xs">
          <span className="rounded border border-red-300 bg-red-50 px-2 py-1.5 text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-300">
            BLOCK → 0 CALLS
          </span>
          <span className="rounded border border-green-300 bg-green-50 px-2 py-1.5 text-green-800 dark:border-green-900 dark:bg-green-950 dark:text-green-300">
            ALLOW → RAZORPAY
          </span>
        </div>
      </div>

      <p className="text-xs text-neutral-500">
        Whether a transaction originates from a human customer talking to this store&apos;s AI
        shopping agent, or from an external AI buyer, the authorization boundary is the same:
        AgentGuard, not the AI on either side, decides whether money moves.
      </p>
    </section>
  );
}

function Box({
  label, detail, dashed = false, strong = false,
}: {
  label: string;
  detail: string;
  dashed?: boolean;
  strong?: boolean;
}) {
  const border = dashed
    ? "border-dashed border-neutral-400 dark:border-neutral-600"
    : strong
      ? "border-neutral-900 dark:border-neutral-100"
      : "border-neutral-300 dark:border-neutral-700";
  const bg = strong ? "bg-neutral-950 text-neutral-100 dark:bg-neutral-950" : "bg-neutral-50 dark:bg-neutral-900";

  return (
    <div className={`w-full max-w-xs rounded border px-4 py-2.5 text-center ${border} ${bg}`}>
      <p className="font-mono text-sm font-semibold tracking-wide">{label}</p>
      <p className="mt-0.5 text-[11px] opacity-70">{detail}</p>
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
