import { SecurityPosture } from "@/components/dashboard/SecurityPosture";
import { formatPaiseAsRupees } from "@/lib/format";
import type { PaymentCheckName, PaymentResult } from "@/lib/types";
import { SecurityPipeline } from "./SecurityPipeline";

/**
 * Payment UX task: the visible AgentGuard security checkpoint shown
 * between "Pay Now" and Razorpay Checkout. Pure presentation -- every
 * ✓/✕ rendered here comes from `result.checks` (services/agentguard/
 * evaluate.py's own decision, exposed unchanged by services/payments/
 * service.py's create_payment() and apps/api/schemas/payments.py's
 * PaymentAllowOut/PaymentBlockOut). This component never computes a
 * decision, never re-derives a check result, and never opens Razorpay
 * itself -- PaymentPanel.tsx owns that, strictly after the real backend
 * response says ALLOW.
 *
 * Display order (customer-facing narrative, not evaluate.py's internal
 * check order) matches this task's own worked examples: customer
 * confirmation first, agent permission and idempotency last -- the
 * underlying data is an unordered PASS/FAIL dict either way, so this is
 * a presentation choice, not a data change.
 */
export const CHECK_SEQUENCE: PaymentCheckName[] = [
  "customer_consent",
  "cart_integrity",
  "inventory",
  "transaction_limit",
  "agent_permission",
  "idempotency",
];

const CHECK_LABEL: Record<PaymentCheckName, string> = {
  customer_consent: "Customer confirmation",
  cart_integrity: "Cart integrity",
  inventory: "Inventory",
  transaction_limit: "Transaction limit",
  agent_permission: "Agent permission",
  idempotency: "Idempotency",
};

// Shown on a PASSing check -- matches this task's own worked example
// text exactly. Never shown for a FAILing check (see FAIL_FALLBACK_TEXT).
const PASS_DESCRIPTION: Record<PaymentCheckName, string> = {
  customer_consent: "Purchase confirmation is valid",
  cart_integrity: "Cart total verified",
  inventory: "All items are available",
  transaction_limit: "Transaction is within your limit",
  agent_permission: "Shopping agent is authorized",
  idempotency: "No duplicate payment attempt",
};

const FAIL_FALLBACK_TEXT = "Did not pass verification.";

// A plain-English headline, DERIVED from which real check(s) actually
// failed -- never a generic hardcoded sentence unconditionally shown for
// every BLOCK. Different scenarios fail different checks (a stale/
// expired confirmation, an out-of-stock item, an over-limit cart, an
// amount mismatch); showing the wrong explanation would itself be a
// small dishonesty this component otherwise goes out of its way to
// avoid. Falls back to a generic line only when multiple checks failed
// at once (rare) and no single explanation is more correct than another.
const BLOCK_HEADLINE: Record<PaymentCheckName, string> = {
  cart_integrity: "The requested payment amount does not match your confirmed cart.",
  customer_consent: "Your purchase confirmation is no longer valid.",
  inventory: "One or more items in your cart are no longer available.",
  transaction_limit: "This purchase exceeds the store's automatic approval limit.",
  agent_permission: "The shopping assistant is not currently authorized.",
  idempotency: "This payment attempt was already processed.",
};

function blockHeadline(checks: Record<PaymentCheckName, "PASS" | "FAIL">): string {
  const failed = CHECK_SEQUENCE.filter((name) => checks[name] === "FAIL");
  if (failed.length === 1) return BLOCK_HEADLINE[failed[0]];
  return "AgentGuard found a problem with this payment before it reached Razorpay.";
}

// Verifying-phase label for each step, in CHECK_SEQUENCE order -- the
// exact suggested sequence text from this task's section 2 (adapted to
// the customer-facing check order above).
const VERIFYING_LABEL: Record<PaymentCheckName, string> = {
  customer_consent: "Verifying customer confirmation",
  cart_integrity: "Checking cart integrity",
  inventory: "Checking inventory",
  transaction_limit: "Checking transaction limit",
  agent_permission: "Checking agent permission",
  idempotency: "Checking idempotency",
};

export interface AgentGuardCheckpointProps {
  phase: "checking" | "allow" | "block";
  /** -1 = lead-in ("Starting AgentGuard..."); 0..CHECK_SEQUENCE.length-1 =
   * which step is the current "pending" one. Only meaningful while
   * phase === "checking" and reducedMotion is false -- PaymentPanel.tsx
   * drives this on a timer, racing it against the real fetch. */
  visibleStepIndex: number;
  /** The real backend response. Present once phase is "allow" or
   * "block" -- always null during "checking". */
  result: PaymentResult | null;
  reducedMotion: boolean;
  razorpayOpened: boolean;
}

export function AgentGuardCheckpoint({
  phase, visibleStepIndex, result, reducedMotion, razorpayOpened,
}: AgentGuardCheckpointProps) {
  const decision = result?.decision ?? null;
  const pipelineStage = razorpayOpened ? "razorpay" : phase === "checking" ? "agentguard" : "decision";

  return (
    <section className="flex flex-col gap-4 rounded-lg border border-neutral-900 bg-neutral-950 p-4 text-neutral-100 shadow-sm dark:border-neutral-100">
      <div className="flex flex-col gap-3 border-b border-neutral-800 pb-3">
        <div className="flex items-center gap-2">
          <span aria-hidden className="text-lg">🛡</span>
          <div>
            <p className="text-sm font-semibold">AgentGuard Security Checkpoint</p>
            <p className="text-xs text-neutral-400">
              {phase === "checking"
                ? "Before money moves: is this transaction actually safe?"
                : "Independent security checkpoint -- not Razorpay"}
            </p>
          </div>
        </div>
        <SecurityPipeline stage={pipelineStage} decision={decision} />
      </div>

      {phase === "checking" && (
        <CheckingView visibleStepIndex={visibleStepIndex} reducedMotion={reducedMotion} />
      )}

      {phase === "allow" && result?.decision === "ALLOW" && <AllowView result={result} razorpayOpened={razorpayOpened} />}

      {phase === "block" && result?.decision === "BLOCK" && <BlockView result={result} />}
    </section>
  );
}

function CheckingView({
  visibleStepIndex, reducedMotion,
}: {
  visibleStepIndex: number;
  reducedMotion: boolean;
}) {
  if (reducedMotion) {
    return (
      <p className="flex items-center gap-2 text-sm text-neutral-300">
        <Spinner /> Verifying transaction with AgentGuard…
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-2">
      <p className="text-sm text-neutral-300">
        {visibleStepIndex < 0 ? "Starting AgentGuard…" : VERIFYING_LABEL[CHECK_SEQUENCE[visibleStepIndex]]}
      </p>
      <ul className="flex flex-col gap-1.5">
        {CHECK_SEQUENCE.map((name, i) => {
          const state = i < visibleStepIndex ? "seen" : i === visibleStepIndex ? "active" : "pending";
          return (
            <li key={name} className="flex items-center gap-2 text-sm transition-opacity duration-200">
              {state === "active" ? (
                <Spinner />
              ) : state === "seen" ? (
                <span className="text-neutral-500" aria-hidden>○</span>
              ) : (
                <span className="text-neutral-700" aria-hidden>·</span>
              )}
              <span className={state === "pending" ? "text-neutral-600" : "text-neutral-300"}>
                {CHECK_LABEL[name]}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function Spinner() {
  return (
    <span
      aria-hidden
      className="h-3.5 w-3.5 shrink-0 animate-spin rounded-full border-2 border-neutral-600 border-t-neutral-100 motion-reduce:animate-none"
    />
  );
}

function CheckList({ checks, reasons }: { checks: Record<PaymentCheckName, "PASS" | "FAIL">; reasons: string[] }) {
  const failedNames = CHECK_SEQUENCE.filter((name) => checks[name] === "FAIL");
  // A real per-check reason is only ever shown when exactly one check
  // failed -- with a single failure every string in `reasons` is
  // unambiguously about that one check. guard_decisions.reasons is a
  // flat, unlabeled list (no per-check column exists -- same data shape
  // noted in the Day 11 merchant dashboard's decision detail view), so
  // attributing specific reasons to specific checks when MULTIPLE checks
  // fail would mean guessing an association the backend never recorded.
  // In that rarer case the full reasons list is shown once, below the
  // checklist, instead of fabricating a per-row mapping.
  const attributeReasonsPerCheck = failedNames.length === 1;

  return (
    <div className="flex flex-col gap-2">
      <ul className="flex flex-col gap-2">
        {CHECK_SEQUENCE.map((name) => {
          const status = checks[name];
          const pass = status === "PASS";
          return (
            <li key={name} className="flex flex-col gap-0.5">
              <div className="flex items-center gap-2 text-sm">
                <span className={pass ? "text-green-400" : "text-red-400"} aria-hidden>
                  {pass ? "✓" : "✕"}
                </span>
                <span className="font-medium">{CHECK_LABEL[name]}</span>
              </div>
              <p className="pl-5 text-xs text-neutral-400">
                {pass
                  ? PASS_DESCRIPTION[name]
                  : attributeReasonsPerCheck && reasons.length > 0
                    ? reasons.join(" ")
                    : FAIL_FALLBACK_TEXT}
              </p>
            </li>
          );
        })}
      </ul>
      {!attributeReasonsPerCheck && reasons.length > 0 && (
        <div className="rounded border border-neutral-800 bg-neutral-900 p-2 text-xs text-neutral-400">
          {reasons.map((reason, i) => (
            <p key={i}>{reason}</p>
          ))}
        </div>
      )}
    </div>
  );
}

function AllowView({
  result, razorpayOpened,
}: {
  result: Extract<PaymentResult, { decision: "ALLOW" }>;
  razorpayOpened: boolean;
}) {
  const matches = result.requested_amount_paise === null || result.requested_amount_paise === result.amount_paise;
  const passedCount = Object.values(result.checks).filter((s) => s === "PASS").length;
  const totalChecks = Object.values(result.checks).length;

  return (
    <div className="flex flex-col gap-3">
      <div className="rounded border border-green-700 bg-green-950/60 px-3 py-3 text-center">
        <p className="text-xs font-semibold tracking-wide text-green-400">
          {passedCount} / {totalChecks} SECURITY CHECKS PASSED
        </p>
        <p className="mt-2 text-sm font-semibold tracking-wide text-green-400">🟢 TRANSACTION AUTHORIZED</p>
        <p className="mt-1 text-2xl font-semibold text-white">{formatPaiseAsRupees(result.amount_paise)}</p>
        <p className="mt-1 text-xs text-green-300">AgentGuard verified the transaction independently of the AI.</p>
      </div>

      <SecurityPosture checks={result.checks} decision="ALLOW" />

      {!matches && result.requested_amount_paise !== null && (
        <AmountComparison
          expectedPaise={result.amount_paise}
          requestedPaise={result.requested_amount_paise}
        />
      )}

      <CheckList checks={result.checks} reasons={[]} />

      <p className="text-center text-xs text-neutral-500">
        This decision is recorded in AgentGuard&apos;s audit trail.
      </p>

      <p className="text-center text-xs text-neutral-400">
        {razorpayOpened
          ? "Payment execution unlocked -- opening secure payment…"
          : "Payment execution unlocked -- proceeding to secure payment…"}
      </p>
    </div>
  );
}

function BlockView({ result }: { result: Extract<PaymentResult, { decision: "BLOCK" }> }) {
  return (
    <div className="flex flex-col gap-3">
      <div className="rounded border border-red-700 bg-red-950/60 px-3 py-3 text-center">
        <p className="text-base font-semibold tracking-wide text-red-400">🔴 TRANSACTION BLOCKED</p>
        <p className="mt-1 text-sm text-red-200">{blockHeadline(result.checks)}</p>
      </div>

      <SecurityPosture checks={result.checks} decision="BLOCK" />

      {result.requested_amount_paise !== null && (
        <AmountComparison
          expectedPaise={result.expected_amount_paise}
          requestedPaise={result.requested_amount_paise}
        />
      )}

      <CheckList checks={result.checks} reasons={result.reasons} />

      <div className="rounded border border-red-800 bg-red-950/40 p-4">
        <p className="text-center text-[11px] font-semibold uppercase tracking-wide text-red-400">
          Payment Execution
        </p>
        <div className="mt-3 grid grid-cols-2 gap-3 border-t border-red-900 pt-3 text-center">
          <div>
            <p className="text-lg font-semibold text-red-300">🚫 NOT CALLED</p>
            <p className="mt-0.5 text-[11px] text-red-400">Razorpay</p>
          </div>
          <div>
            <p className="text-lg font-semibold text-red-300">₹0 CHARGED</p>
            <p className="mt-0.5 text-[11px] text-red-400">Your cart</p>
          </div>
        </div>
      </div>

      <p className="text-center text-xs text-neutral-500">
        This decision is recorded in AgentGuard&apos;s audit trail.
      </p>

      <a
        href="#cart"
        className="self-start rounded border border-neutral-700 px-4 py-2 text-sm text-neutral-200 hover:bg-neutral-900"
      >
        Review Cart
      </a>
    </div>
  );
}

function AmountComparison({ expectedPaise, requestedPaise }: { expectedPaise: number; requestedPaise: number }) {
  const differencePaise = Math.abs(requestedPaise - expectedPaise);
  return (
    <div className="rounded border border-neutral-800 bg-neutral-900 p-3">
      <div className="grid grid-cols-2 gap-3 text-center">
        <div>
          <p className="text-[11px] uppercase tracking-wide text-neutral-500">Confirmed Cart</p>
          <p className="font-mono text-lg text-white">{formatPaiseAsRupees(expectedPaise)}</p>
        </div>
        <div>
          <p className="text-[11px] uppercase tracking-wide text-neutral-500">Requested</p>
          <p className="font-mono text-lg text-white">{formatPaiseAsRupees(requestedPaise)}</p>
        </div>
      </div>
      {differencePaise > 0 && (
        <p className="mt-2 text-center text-xs text-neutral-400">
          Difference: <span className="font-mono text-amber-400">+{formatPaiseAsRupees(differencePaise)}</span>
        </p>
      )}
      <p className="mt-2 text-center text-[11px] text-neutral-500">
        The requested amount is untrusted and is never used as the payment amount.
      </p>
    </div>
  );
}
