"use client";

import Script from "next/script";
import { useState } from "react";

import { formatPaiseAsRupees } from "@/lib/format";
import type { Cart, Confirmation, PaymentResult, PaymentVerifyResult } from "@/lib/types";

/**
 * Day 6: AgentGuard decision UI + Razorpay Test Mode checkout. Day 8
 * adds the checkout `handler` callback Razorpay invokes on a completed
 * payment (previously missing entirely -- flagged in the Day 6 -> Day 7
 * audit, where the modal closed with the UI never learning the outcome)
 * and the resulting synchronous verification call/states. Shown below
 * ConfirmationPanel only once a confirmation exists and is still current
 * for the cart's version (paying without a current confirmation is
 * meaningless -- the backend would reject it anyway; this just avoids
 * showing a "Pay Now" button that can't succeed). Same card/border/
 * spacing style as the rest of this app, no redesign.
 *
 * Clicking "Pay Now" always sends the CONFIRMED amount as
 * requested_amount_paise -- there is no UI here to deliberately submit a
 * different amount (the mandatory PRD failure demo is proven at the
 * backend/test level; this component's job is the real, correct flow).
 * Every check result AgentGuard produced is shown regardless of ALLOW or
 * BLOCK, exactly as the backend returns it -- this panel never
 * recomputes, reorders, or reinterprets a decision.
 *
 * Once Razorpay Checkout reports success, this component sends exactly
 * what checkout.js hands back (razorpay_payment_id/razorpay_signature)
 * to POST /payments/{order_id}/verify -- it never claims "payment
 * succeeded" on its own, and never marks anything paid client-side; the
 * displayed outcome is always whatever the backend's verified response
 * says. verifying/verifyResult/verifyError are a separate state machine
 * from paying/result/error (the ALLOW/BLOCK decision) -- a verification
 * failure never rewrites what AgentGuard originally decided.
 */
export function PaymentPanel({
  cart,
  confirmation,
  sessionToken,
}: {
  cart: Cart;
  confirmation: Confirmation | null;
  sessionToken: string | null;
}) {
  const [paying, setPaying] = useState(false);
  const [result, setResult] = useState<PaymentResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [verifying, setVerifying] = useState(false);
  const [verifyResult, setVerifyResult] = useState<PaymentVerifyResult | null>(null);
  const [verifyError, setVerifyError] = useState<string | null>(null);
  const [checkoutDismissed, setCheckoutDismissed] = useState(false);

  const isCurrent = confirmation !== null && confirmation.cart_version === cart.version;
  if (!isCurrent || !confirmation) {
    return null;
  }

  async function handlePay() {
    if (!sessionToken || !confirmation) return;
    setPaying(true);
    setError(null);
    try {
      const response = await fetch("/api/payments/create", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${sessionToken}` },
        body: JSON.stringify({ requested_amount_paise: confirmation.approved_amount_paise }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(body?.detail ?? `Request failed (${response.status})`);
      }
      const data: PaymentResult = await response.json();
      setResult(data);
      if (data.decision === "ALLOW") {
        openRazorpayCheckout(data);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start payment.");
    } finally {
      setPaying(false);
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

  return (
    <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
      <Script src="https://checkout.razorpay.com/v1/checkout.js" strategy="lazyOnload" />
      <h2 className="font-semibold">Payment</h2>

      {!result && (
        <>
          <p className="text-sm text-neutral-500">
            Ready to pay {formatPaiseAsRupees(confirmation.approved_amount_paise)}. This
            is checked against your confirmed order before anything is
            charged.
          </p>
          <button
            type="button"
            onClick={handlePay}
            disabled={paying || !sessionToken}
            className="self-start rounded bg-neutral-900 px-4 py-2 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-neutral-900"
          >
            {paying ? "Checking…" : "Pay Now"}
          </button>
        </>
      )}

      {result && (
        <div className="flex flex-col gap-2 text-sm">
          <p
            className={
              result.decision === "ALLOW"
                ? "rounded border border-green-300 bg-green-50 px-3 py-2 text-green-800 dark:border-green-900 dark:bg-green-950 dark:text-green-400"
                : "rounded border border-red-300 bg-red-50 px-3 py-2 text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-400"
            }
          >
            {result.decision === "ALLOW"
              ? `Approved -- opening checkout for ${formatPaiseAsRupees(result.amount_paise)}.`
              : "Blocked -- this payment attempt was not approved."}
          </p>

          <div className="rounded border border-neutral-200 p-3 dark:border-neutral-800">
            <p className="mb-2 font-medium">AgentGuard checks</p>
            <ul className="flex flex-col gap-1">
              {(result.decision === "ALLOW"
                ? []
                : Object.entries(result.checks)
              ).map(([name, status]) => (
                <li key={name} className="flex items-center justify-between gap-3">
                  <span className="text-neutral-500">{name.replace(/_/g, " ")}</span>
                  <span
                    className={
                      status === "PASS"
                        ? "font-mono text-green-700 dark:text-green-400"
                        : "font-mono text-red-700 dark:text-red-400"
                    }
                  >
                    {status === "PASS" ? "✓ PASS" : "✗ FAIL"}
                  </span>
                </li>
              ))}
            </ul>
            {result.decision === "BLOCK" && (
              <div className="mt-2 flex flex-col gap-1 border-t border-neutral-200 pt-2 text-neutral-600 dark:border-neutral-800 dark:text-neutral-400">
                <div className="flex items-center justify-between">
                  <span>Expected</span>
                  <span className="font-mono">{formatPaiseAsRupees(result.expected_amount_paise)}</span>
                </div>
                <div className="flex items-center justify-between">
                  <span>Requested</span>
                  <span className="font-mono">
                    {result.requested_amount_paise !== null
                      ? formatPaiseAsRupees(result.requested_amount_paise)
                      : "—"}
                  </span>
                </div>
                {result.reasons.length > 0 && (
                  <ul className="mt-1 list-inside list-disc">
                    {result.reasons.map((reason, i) => (
                      <li key={i}>{reason}</li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>

          {result.decision === "ALLOW" && (
            <div className="flex flex-col gap-2">
              {verifying && <p className="text-sm text-neutral-500">Verifying payment…</p>}

              {verifyResult && (
                <p
                  className={
                    verifyResult.status === "PAID"
                      ? "rounded border border-green-300 bg-green-50 px-3 py-2 text-green-800 dark:border-green-900 dark:bg-green-950 dark:text-green-400"
                      : "rounded border border-amber-300 bg-amber-50 px-3 py-2 text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-400"
                  }
                >
                  {verifyResult.status === "PAID"
                    ? "Payment verified -- your order is confirmed."
                    : `Payment not completed (status: ${verifyResult.status}).`}
                </p>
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
                      setResult(null);
                      setCheckoutDismissed(false);
                    }}
                    className="self-start rounded border border-neutral-300 px-4 py-2 text-sm dark:border-neutral-700"
                  >
                    Try again
                  </button>
                </div>
              )}
            </div>
          )}

          {result.decision === "BLOCK" && (
            <button
              type="button"
              onClick={() => setResult(null)}
              className="self-start rounded border border-neutral-300 px-4 py-2 text-sm dark:border-neutral-700"
            >
              Try again
            </button>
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
