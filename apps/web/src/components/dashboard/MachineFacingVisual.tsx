/**
 * Storytelling upgrade task, "MACHINE-FACING STORY" section -- explanatory
 * only, same contract as PaymentSecurityVisual: no per-transaction runtime
 * state, no claim about any specific request.
 *
 * Unlike PaymentSecurityVisual (which diagrams an architecture this
 * codebase actually runs today), this diagram is explicitly conceptual:
 * no machine-facing/agent-to-agent commerce endpoint exists in this build
 * -- there is no second API surface, no MCP server, no protocol
 * integration. The only thing this component asserts is architectural:
 * IF a merchant exposed one, it would sit in front of the same real
 * create_payment()/AgentGuard.evaluate() path everything else on this
 * page does, not a new authorization layer. That's why it's labeled
 * "Illustrative" rather than drawn identically to the real diagram above
 * -- never implying a feature that isn't built.
 */
export function MachineFacingVisual() {
  return (
    <section className="flex flex-col gap-4 rounded-lg border border-dashed border-neutral-300 p-4 dark:border-neutral-700">
      <div>
        <h2 className="font-semibold">Beyond a Human Customer</h2>
        <p className="text-sm text-neutral-500">
          Illustrative -- no machine-facing commerce endpoint exists in this build.
        </p>
      </div>

      <div className="flex flex-col items-center gap-1">
        <Box label="🤖 AI BUYER" detail="an external agent, not this store's shopping assistant" />
        <Arrow />
        <Box label="MACHINE COMMERCE API" detail="a hypothetical agent-facing surface" dashed />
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
