"use client";

import { formatPaiseAsRupees } from "@/lib/format";
import type { Cart } from "@/lib/types";

/**
 * Day 4 minimal cart display: items, quantities, deterministic prices
 * (formatPaiseAsRupees -- the same single formatting point as
 * ProductCard, never computed here), total, and a remove action per item.
 * No redesign of the existing page -- same card/border/spacing style as
 * ChatPanel and ProductCard.
 */
export function CartPanel({
  cart,
  onRemoveItem,
  removingItemId,
}: {
  cart: Cart;
  onRemoveItem: (itemId: string) => void;
  removingItemId: string | null;
}) {
  return (
    <section
      id="cart"
      className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800"
    >
      <h2 className="font-semibold">Your Cart</h2>

      {cart.items.length === 0 ? (
        <p className="text-sm text-neutral-500">Your cart is empty.</p>
      ) : (
        <>
          <ul className="flex flex-col gap-2">
            {cart.items.map((item) => (
              <li
                key={item.item_id}
                className="flex items-center justify-between gap-3 border-b border-neutral-100 pb-2 text-sm last:border-none dark:border-neutral-900"
              >
                <div>
                  <span className="font-medium">{item.name}</span>
                  <span className="text-neutral-500"> &times; {item.quantity}</span>
                  {typeof item.variant?.size === "string" && (
                    <span className="text-neutral-500"> (size {item.variant.size})</span>
                  )}
                </div>
                <div className="flex items-center gap-3">
                  <span className="font-mono whitespace-nowrap">
                    {formatPaiseAsRupees(item.line_total_paise)}
                  </span>
                  <button
                    type="button"
                    onClick={() => onRemoveItem(item.item_id)}
                    disabled={removingItemId === item.item_id}
                    className="text-xs text-red-600 underline disabled:opacity-50 dark:text-red-400"
                  >
                    {removingItemId === item.item_id ? "Removing…" : "Remove"}
                  </button>
                </div>
              </li>
            ))}
          </ul>

          <div className="flex items-center justify-between pt-1 text-sm font-semibold">
            <span>Total</span>
            <span className="font-mono">{formatPaiseAsRupees(cart.total_paise)}</span>
          </div>
        </>
      )}
    </section>
  );
}
