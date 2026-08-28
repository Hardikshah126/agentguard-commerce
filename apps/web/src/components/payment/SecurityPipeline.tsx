/**
 * Payment UX task, section 5: a small visual pipeline showing where the
 * current payment attempt sits in the real request chain -- Customer /
 * Cart / Confirmation are always already-complete by the time this ever
 * renders (PaymentPanel only shows once a current confirmation exists),
 * so the meaningful, live-updating part is AgentGuard -> decision ->
 * Razorpay. Purely presentational: highlights whichever `stage` prop it's
 * given, never decides anything.
 */

export type PipelineStage = "confirmation" | "agentguard" | "decision" | "razorpay";

const STAGES: { key: PipelineStage; label: string }[] = [
  { key: "confirmation", label: "Confirmation" },
  { key: "agentguard", label: "AgentGuard" },
  { key: "decision", label: "Allow / Block" },
  { key: "razorpay", label: "Razorpay" },
];
const STAGE_ORDER: PipelineStage[] = STAGES.map((s) => s.key);

export function SecurityPipeline({
  stage, decision,
}: {
  stage: PipelineStage;
  /** Only meaningful once `stage` is "decision" or "razorpay" -- colors
   * the decision/razorpay nodes green (ALLOW) or red (BLOCK, razorpay
   * never reached). */
  decision: "ALLOW" | "BLOCK" | null;
}) {
  const currentIndex = STAGE_ORDER.indexOf(stage);

  return (
    <ol className="flex items-center gap-1 text-[11px] sm:gap-2 sm:text-xs">
      {STAGES.map((s, i) => {
        const isCurrent = i === currentIndex;
        const isPast = i < currentIndex;
        const isRazorpayUnreachable = decision === "BLOCK" && s.key === "razorpay";

        let dotClass = "border-neutral-300 text-neutral-400 dark:border-neutral-700 dark:text-neutral-600"; // upcoming
        if (isPast) {
          dotClass = "border-neutral-900 bg-neutral-900 text-white dark:border-white dark:bg-white dark:text-neutral-900";
        }
        if (isCurrent) {
          dotClass =
            decision === "BLOCK"
              ? "border-red-600 bg-red-600 text-white"
              : decision === "ALLOW"
                ? "border-green-600 bg-green-600 text-white"
                : "border-neutral-900 bg-neutral-900 text-white dark:border-white dark:bg-white dark:text-neutral-900";
        }
        if (isRazorpayUnreachable) {
          dotClass = "border-red-300 text-red-400 dark:border-red-900 dark:text-red-800";
        }

        return (
          <li key={s.key} className="flex items-center gap-1 sm:gap-2">
            {i > 0 && (
              <span
                className={
                  isPast || isCurrent
                    ? "h-px w-3 bg-neutral-900 sm:w-6 dark:bg-white"
                    : "h-px w-3 bg-neutral-300 sm:w-6 dark:bg-neutral-700"
                }
              />
            )}
            <span className="flex flex-col items-center gap-1">
              <span
                className={`flex h-5 w-5 items-center justify-center rounded-full border text-[10px] font-semibold sm:h-6 sm:w-6 ${dotClass}`}
              >
                {isPast ? "✓" : isRazorpayUnreachable ? "✕" : i + 1}
              </span>
              <span
                className={
                  isCurrent
                    ? "font-medium text-neutral-900 dark:text-white"
                    : "text-neutral-400 dark:text-neutral-600"
                }
              >
                {s.label}
              </span>
            </span>
          </li>
        );
      })}
    </ol>
  );
}
