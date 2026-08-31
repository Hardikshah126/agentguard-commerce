"use client";

import Script from "next/script";
import { useEffect, useRef, useState } from "react";

import { formatPaiseAsRupees } from "@/lib/format";
import type { Cart, Confirmation, PaymentResult, PaymentVerifyResult } from "@/lib/types";
import { AgentGuardCheckpoint, CHECK_SEQUENCE } from "@/components/payment/AgentGuardCheckpoint";
import { usePrefersReducedMotion } from "@/hooks/usePrefersReducedMotion";

// Payment UX task: timing constants for the AgentGuard checkpoint
// animation. Both are small, fixed, and exist purely for perceptibility
// -- neither ever adds delay beyond what the real request already takes:
// STEP_INTERVAL_MS paces the pre-response "Verifying..." step reveal
// (canceled the instant a real response arrives, per section 2: "If the
// backend response arrives before the visual sequence finishes,
// immediately complete the sequence"); MIN_CHECKING_DURATION_MS is a
// floor on how long the checking view stays visible, raced against the
// real fetch with Promise.all so it only ever waits for whichever is
// SHORTER to matter (the floor never adds time once the real response is
// already slower). Both are skipped entirely under prefers-reduced-motion.
const STEP_INTERVAL_MS = 220;
const MIN_CHECKING_DURATION_MS = 900;
const ALLOW_TRANSITION_MS = 700;

type CheckpointPhase = "idle" | "checking" | "allow" | "block";

/**
 * Day 6: AgentGuard decision UI + Razorpay Test Mode checkout. Day 8
 * adds the checkout `handler` callback Razorpay invokes on a completed
 * payment and the resulting synchronous verification call/states. Day 9
 * adds the mandatory failure-demonstration path: an optional demo
 * override for requested_amount_paise, explicit BLOCK messaging, and the
 * recovery flow (fresh confirmation, retry, ALLOW).
 *
 * Payment UX task: "Pay Now" no longer opens Razorpay immediately on an
 * ALLOW response. It now shows an AgentGuardCheckpoint (components/
 * payment/AgentGuardCheckpoint.tsx) between the click and the Razorpay
 * modal -- an animated "verifying" sequence while the real
 * POST /payments/create request is in flight, then the REAL ALLOW/BLOCK
 * result (checks, amounts, reasons) exactly as the backend returned it.
 * Razorpay is still only ever opened from openRazorpayCheckout below,
 * still only ever called after a real ALLOW response with a real
 * order_id/razorpay_order_id -- this task changes presentation timing,
 * not the trust boundary: the frontend never decides ALLOW/BLOCK, never
 * computes a check result, and never opens Razorpay before the backend
 * says to.
 *
 * "Pay Now" sends the CONFIRMED amount as requested_amount_paise. The
 * demo override field is the ONLY way to send a different value -- and
 * even then, it only ever changes what number this component puts in the
 * SAME existing request body field the real flow already uses;
 * requested_amount_paise was already untrusted/comparison-only end to end
 * (AD-03), so exposing a way to edit it here does not create a new trust
 * boundary, it just makes an already-safe input editable for the demo.
 */
export function PaymentPanel({
  cart,
  confirmation,
  sessionToken,
  onReconfirmed,
}: {
  cart: Cart;
  confirmation: Confirmation | null;
  sessionToken: string | null;
  /** Called with a freshly-created confirmation after a BLOCK's recovery
   * flow re-confirms the cart (payment-flow.md section 3) -- pushes the
   * new confirmation up to the shared parent state ConfirmationPanel
   * also reads, the same way ConfirmationPanel's own onConfirmed does. */
  onReconfirmed: (confirmation: Confirmation) => void;
}) {
  const reducedMotion = usePrefersReducedMotion();

  const [checkpointPhase, setCheckpointPhase] = useState<CheckpointPhase>("idle");
  const [visibleStepIndex, setVisibleStepIndex] = useState(-1);
  const [result, setResult] = useState<PaymentResult | null>(null);
  const [razorpayOpened, setRazorpayOpened] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [verifying, setVerifying] = useState(false);
  const [verifyResult, setVerifyResult] = useState<PaymentVerifyResult | null>(null);
  const [verifyError, setVerifyError] = useState<string | null>(null);
  const [checkoutDismissed, setCheckoutDismissed] = useState(false);
  const [demoAmountRupees, setDemoAmountRupees] = useState("");
  const [reconfirming, setReconfirming] = useState(false);
  const [reconfirmError, setReconfirmError] = useState<string | null>(null);

  const stepTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    return () => {
      if (stepTimerRef.current) clearInterval(stepTimerRef.current);
    };
  }, []);

  const isCurrent = confirmation !== null && confirmation.cart_version === cart.version;
  if (!isCurrent || !confirmation) {
    return null;
  }

  /** Empty/blank field -> the real, safe amount (the normal path). A
   * filled-in field -> that value instead, in paise -- this is the ONLY
   * place a value other than confirmation.approved_amount_paise can enter
   * requested_amount_paise, and it still goes through the exact same
   * request field, the exact same AgentGuard evaluation, the exact same
   * "never becomes the Razorpay charge amount" guarantee (AD-03/AD-04) as
   * every other call to this endpoint. */
  function resolveRequestedAmountPaise(): number {
    const trimmed = demoAmountRupees.trim();
    if (!trimmed) return confirmation!.approved_amount_paise;
    const rupees = Number(trimmed);
    if (!Number.isFinite(rupees) || rupees < 0) return confirmation!.approved_amount_paise;
    return Math.round(rupees * 100);
  }

  async function handlePay() {
    if (!sessionToken || !confirmation) return;
    setError(null);
    setResult(null);
    setRazorpayOpened(false);
    setCheckpointPhase("checking");
    setVisibleStepIndex(-1);

    if (stepTimerRef.current) clearInterval(stepTimerRef.current);
    if (!reducedMotion) {
      let step = -1;
      stepTimerRef.current = setInterval(() => {
        step += 1;
        if (step >= CHECK_SEQUENCE.length) {
          if (stepTimerRef.current) clearInterval(stepTimerRef.current);
          return;
        }
        setVisibleStepIndex(step);
      }, STEP_INTERVAL_MS);
    }

    try {
      const fetchPromise = fetch("/api/payments/create", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${sessionToken}` },
        body: JSON.stringify({ requested_amount_paise: resolveRequestedAmountPaise() }),
      });

      // Race the real request against a short, fixed floor -- purely so
      // the checkpoint is actually perceivable rather than flashing by
      // (localhost round trips are often under 100ms). Never adds delay
      // beyond whichever of the two is already longer, and is skipped
      // entirely under reduced motion (section 2/10: "Respect
      // prefers-reduced-motion").
      const [response] = await Promise.all([
        fetchPromise,
        reducedMotion ? Promise.resolve() : new Promise((r) => setTimeout(r, MIN_CHECKING_DURATION_MS)),
      ]);

      if (stepTimerRef.current) clearInterval(stepTimerRef.current);

      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(body?.detail ?? `Request failed (${response.status})`);
      }
      const data: PaymentResult = await response.json();
      setResult(data);
      setCheckpointPhase(data.decision === "ALLOW" ? "allow" : "block");

      if (data.decision === "ALLOW") {
        // Brief, bounded pause so "TRANSACTION AUTHORIZED" is actually
        // visible before Razorpay's modal appears (section 3) -- purely
        // presentational: the backend has ALREADY returned ALLOW with a
        // real order_id/razorpay_order_id by this point, and
        // openRazorpayCheckout below is the ONLY place this component
        // ever opens Razorpay, always strictly after that real response.
        if (!reducedMotion) {
          await new Promise((r) => setTimeout(r, ALLOW_TRANSITION_MS));
        }
        openRazorpayCheckout(data);
      }
    } catch (err) {
      if (stepTimerRef.current) clearInterval(stepTimerRef.current);
      setCheckpointPhase("idle");
      setError(err instanceof Error ? err.message : "Could not start payment.");
    }
  }

  function openRazorpayCheckout(allow: Extract<PaymentResult, { decision: "ALLOW" }>) {
    type RazorpayCheckoutSuccess = {
      razorpay_payment_id: string;
      razorpay_order_id: string;
      razorpay_signature: string;
    };
    const RazorpayCtor = (
      window as unknown as {
        Razorpay?: new (options: unknown) => { open: () => void };
      }
    ).Razorpay;
    if (!RazorpayCtor) {
      setError("Razorpay checkout hasn't finished loading yet -- please try again in a moment.");
      return;
    }
    setCheckoutDismissed(false);
    setRazorpayOpened(true);
    const checkout = new RazorpayCtor({
      key: allow.razorpay_key_id,
      amount: allow.amount_paise,
      currency: allow.currency,
      order_id: allow.razorpay_order_id,
      name: "UrbanKicks",
      description: "AgentGuard Commerce -- Test Mode payment",
      theme: { color: "#111111" },
      handler: (response: RazorpayCheckoutSuccess) => {
        void handleVerify(allow.order_id, response);
      },
      modal: {
        ondismiss: () => {
          setCheckoutDismissed(true);
        },
      },
    });
    checkout.open();
  }

  async function handleVerify(
    orderId: string,
    checkoutResponse: {
      razorpay_payment_id: string;
      razorpay_signature: string;
    },
  ) {
    if (!sessionToken) return;
    setVerifying(true);
    setVerifyError(null);
    try {
      const response = await fetch(`/api/payments/${encodeURIComponent(orderId)}/verify`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${sessionToken}` },
        body: JSON.stringify({
          razorpay_payment_id: checkoutResponse.razorpay_payment_id,
          razorpay_signature: checkoutResponse.razorpay_signature,
        }),
      });
      if (!response.ok) {
        // Never surface the backend's detail text verbatim here beyond
        // its own already-safe message (docs/security.md: "reject, not
        // explain why") -- a non-2xx from /verify always means "not
        // verified", regardless of status code.
        setVerifyError("We couldn't verify this payment. If you were charged, please contact support.");
        return;
      }
      const data: PaymentVerifyResult = await response.json();
      setVerifyResult(data);
    } catch {
      setVerifyError("We couldn't verify this payment. If you were charged, please contact support.");
    } finally {
      setVerifying(false);
    }
  }

  /** Recovery flow after a BLOCK (payment-flow.md section 3, PRD section
   * 25): re-confirms the cart -- a genuinely NEW customer_confirmations
   * row via the same POST /checkout/{cart_id}/confirm ConfirmationPanel
   * itself uses, even though cart.version hasn't changed -- then resets
   * this panel back to its starting ("idle") state so "Pay Now" reappears
   * bound to the fresh confirmation's (correct) approved_amount_paise.
   * Does not call AgentGuard, does not call /payments/create itself, and
   * does not introduce a second recovery path -- the actual retry is
   * still an ordinary "Pay Now" click through the exact same checkpoint
   * flow as the happy path. */
  async function handleReconfirmAndRetry() {
    if (!sessionToken) return;
    setReconfirming(true);
    setReconfirmError(null);
    try {
      const response = await fetch(`/api/checkout/${cart.id}/confirm`, {
        method: "POST",
        headers: { Authorization: `Bearer ${sessionToken}` },
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(body?.detail ?? `Request failed (${response.status})`);
      }
      const fresh: Confirmation = await response.json();
      onReconfirmed(fresh);
      setDemoAmountRupees("");
      setCheckpointPhase("idle");
      setResult(null);
      setRazorpayOpened(false);
      setError(null);
      setVerifyResult(null);
      setVerifyError(null);
      setCheckoutDismissed(false);
    } catch (err) {
      setReconfirmError(err instanceof Error ? err.message : "Could not reconfirm your order.");
    } finally {
      setReconfirming(false);
    }
  }

  return (
    <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
      <Script src="https://checkout.razorpay.com/v1/checkout.js" strategy="lazyOnload" />
      <h2 className="font-semibold">Payment</h2>

      {checkpointPhase === "idle" && (
        <>
          <p className="text-sm text-neutral-500">
            Ready to pay {formatPaiseAsRupees(confirmation.approved_amount_paise)}. This
            is checked against your confirmed order before anything is
            charged.
          </p>
          <details className="rounded border border-neutral-200 p-3 text-sm dark:border-neutral-800">
            <summary className="cursor-pointer text-neutral-500">
              Demo: simulate a mismatched request
            </summary>
            <div className="mt-2 flex flex-col gap-2">
              <p className="text-neutral-500">
                Leave blank to pay the confirmed amount. Enter a different
                rupee amount to simulate an unreliable/compromised agent
                requesting the wrong amount -- AgentGuard still derives the
                real charge independently, so this can only ever produce a
                block, never a wrong charge.
              </p>
              <input
                type="number"
                inputMode="decimal"
                min={0}
                step="0.01"
                value={demoAmountRupees}
                onChange={(event) => setDemoAmountRupees(event.target.value)}
                placeholder={String(confirmation.approved_amount_paise / 100)}
                className="w-40 rounded border border-neutral-300 bg-transparent px-3 py-2 text-sm dark:border-neutral-700"
              />
            </div>
          </details>
          <button
            type="button"
            onClick={handlePay}
            disabled={!sessionToken}
            className="self-start rounded bg-neutral-900 px-4 py-2 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-neutral-900"
          >
            Pay Now
          </button>
        </>
      )}

      {checkpointPhase !== "idle" && (
        <AgentGuardCheckpoint
          phase={checkpointPhase}
          visibleStepIndex={visibleStepIndex}
          result={result}
          reducedMotion={reducedMotion}
          razorpayOpened={razorpayOpened}
        />
      )}

      {checkpointPhase === "allow" && (
        <div className="flex flex-col gap-2">
          {verifying && <p className="text-sm text-neutral-500">Verifying payment…</p>}

          {verifyResult && (
            <div
              className={
                verifyResult.status === "PAID"
                  ? "flex flex-col gap-1 rounded border border-green-300 bg-green-50 px-3 py-2 text-green-800 dark:border-green-900 dark:bg-green-950 dark:text-green-400"
                  : "rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-400"
              }
            >
              {verifyResult.status === "PAID" && result?.decision === "ALLOW" ? (
                <>
                  <p className="text-sm">✓ AgentGuard Authorized</p>
                  <p className="text-sm">✓ Payment Successful</p>
                  <p className="font-mono text-base">{formatPaiseAsRupees(result.amount_paise)} paid</p>
                </>
              ) : (
                <p className="text-sm">Payment not completed (status: {verifyResult.status}).</p>
              )}
            </div>
          )}

          {verifyError && (
            <p className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-400">
              {verifyError}
            </p>
          )}

          {checkoutDismissed && !verifying && !verifyResult && !verifyError && (
            <div className="flex flex-col gap-2">
              <p className="text-sm text-neutral-500">Checkout was closed before payment completed.</p>
              <button
                type="button"
                onClick={() => {
                  // The cart is already LOCKED and this ALLOW already
                  // carries a real order_id/razorpay_order_id -- "try
                  // again" means finish paying THAT order, so just re-open
                  // its Razorpay checkout. It must NOT reset back to the
                  // "idle" Pay-Now form: from an already-decided cart+
                  // version a fresh POST /payments/create can only ever
                  // return this same decision idempotently (AD-07), so
                  // re-showing the demo mismatch field there would let a
                  // customer/demo re-enter a different requested amount
                  // and still see this cached ALLOW -- AgentGuard never
                  // re-runs cart_integrity against it. Recovering to a
                  // state where a new amount CAN be evaluated needs a
                  // fresh confirmation (the BLOCK path's Reconfirm & Try
                  // Again), not this button.
                  if (result?.decision === "ALLOW") openRazorpayCheckout(result);
                }}
                className="self-start rounded border border-neutral-300 px-4 py-2 text-sm dark:border-neutral-700"
              >
                Try again
              </button>
            </div>
          )}
        </div>
      )}

      {checkpointPhase === "block" && (
        <div className="flex flex-col gap-2">
          <p className="text-sm text-neutral-500">
            Your cart is unchanged. Reconfirm the correct amount to try
            again.
          </p>
          <button
            type="button"
            onClick={handleReconfirmAndRetry}
            disabled={reconfirming || !sessionToken}
            className="self-start rounded bg-neutral-900 px-4 py-2 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-neutral-900"
          >
            {reconfirming ? "Reconfirming…" : "Reconfirm & Try Again"}
          </button>
          {reconfirmError && (
            <p className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-400">
              {reconfirmError}
            </p>
          )}
        </div>
      )}

      {error && (
        <p className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-400">
          {error}
        </p>
      )}
    </section>
  );
}
