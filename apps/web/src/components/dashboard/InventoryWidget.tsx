import type { Inventory } from "@/lib/types";

/**
 * Day 11 spec section 12 -- low-stock products only, read-only, no edit
 * controls. Threshold is whatever the backend reports
 * (services/analytics/service.py's LOW_STOCK_THRESHOLD), never
 * hardcoded here, so the two never drift.
 */
export function InventoryWidget({ inventory }: { inventory: Inventory }) {
  const lowStock = inventory.items.filter((item) => item.low_stock);

  return (
    <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
      <h2 className="font-semibold">Low Stock</h2>
      <p className="text-xs text-neutral-500">
        Products at or below {inventory.low_stock_threshold} units in stock.
      </p>
      {lowStock.length === 0 ? (
        <p className="rounded border border-dashed border-neutral-300 p-4 text-center text-sm text-neutral-500 dark:border-neutral-700">
          No products are currently low on stock.
        </p>
      ) : (
        <ul className="flex flex-col gap-2">
          {lowStock.map((item) => (
            <li
              key={item.product_id}
              className="flex items-center justify-between gap-3 rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm dark:border-amber-900 dark:bg-amber-950"
            >
              <span className="text-amber-900 dark:text-amber-200">{item.name}</span>
              <span className="font-mono text-amber-800 dark:text-amber-300">
                {item.stock} remaining
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
