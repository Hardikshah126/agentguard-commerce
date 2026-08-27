"use client";

import { useState } from "react";

import { formatPaiseAsRupees } from "@/lib/format";
import type { Cart, Confirmation } from "@/lib/types";

/**
 * Day 5 final-review/confirmation step. Shown below CartPanel when the
 * cart has items -- same card/border/spacing style as CartPanel/ChatPanel,
 * no redesign. This is the one explicit "yes, I authorize this" action in
 * the app: clicking the button is what creates a real
 * customer_confirmations row server-side (services/checkout/service.py),
 * not just a chat message -- see AI integration notes in
 * services/agent/orchestrator.py's SYSTEM_PROMPT for the same principle
 * applied to the chat path.
 *
 * If the cart changes after a confirmation was shown (AD-05: any
 * add/remove/quantity mutation supersedes it server-side), this panel
 * reverts to the unconfirmed state rather than continuing to show a
 * confirmation that the backend has already invalidated -- confirmation
 * is tracked per cart.version, not as a one-way "confirmed" flag.
 *
 * Day 6: `confirmation` is now owned by the parent (ChatPanel), not this
 * component -- PaymentPanel, rendered alongside this one, needs to know
 * the current confirmation too (to know what amount to pay and whether a
 * "Pay Now" step should show at all), so the state moved up rather than
 * being duplicated in two places.
 */
export function ConfirmationPanel({
  cart,
  sessionToken,
  confirmation,
  onConfirmed,
}: {
  cart: Cart;
  sessionToken: string | null;
  confirmation: Confirmation | null;
  onConfirmed: (confirmation: Confirmation) => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Derived: a confirmation only counts as "current" while cart.version
  // still matches what it was recorded against. If the cart mutates
  // afterward (AD-05 supersedes it server-side), this simply stops being
  // true on the next render -- no state needs to be cleared for that to
  // happen correctly.
  const isCurrent = confirmation !== null && confirmation.cart_version === cart.version;

  async function handleConfirm() {
    if (!sessionToken) return;
    setConfirming(true);
    setError(null);
    try {
      const response = await fetch(`/api/checkout/${cart.id}/confirm`, {
        method: "POST",
        headers: { Authorization: `Bearer ${sessionToken}` },
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(body?.detail ?? `Request failed (${response.status})`);
      }
      const data: Confirmation = await response.json();
      onConfirmed(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not confirm your order.");
    } finally {
      setConfirming(false);
    }
  }

  return (
    <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
      <h2 className="font-semibold">Review &amp; Confirm</h2>

      <div className="flex items-center justify-between text-sm font-semibold">
        <span>Total to authorize</span>
        <span className="font-mono">{formatPaiseAsRupees(cart.total_paise)}</span>
      </div>

      {isCurrent && confirmation ? (
        <p className="rounded border border-green-300 bg-green-50 px-3 py-2 text-sm text-green-800 dark:border-green-900 dark:bg-green-950 dark:text-green-400">
          Order confirmed for {formatPaiseAsRupees(confirmation.approved_amount_paise)}.
          This authorizes the purchase -- confirmation expires at{" "}
          {new Date(confirmation.expires_at).toLocaleTimeString()}.
        </p>
      ) : (
        <>
          <p className="text-sm text-neutral-500">
            Clicking Confirm Purchase authorizes this order for the total
            shown above. This step cannot be undone by editing the cart
            afterward -- any change requires reconfirming.
          </p>
          <button
            type="button"
            onClick={handleConfirm}
            disabled={confirming || !sessionToken}
            className="self-start rounded bg-neutral-900 px-4 py-2 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-neutral-900"
          >
            {confirming ? "Confirming…" : "Confirm Purchase"}
          </button>
        </>
      )}

      {error && (
        <p className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-400">
          {error}
        </p>
      )}
    </section>
  );
}
