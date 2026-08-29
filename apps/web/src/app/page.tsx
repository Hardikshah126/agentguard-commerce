import Link from "next/link";

import { ChatPanel } from "@/components/ChatPanel";
import { ProductCard } from "@/components/ProductCard";
import { searchCatalog } from "@/lib/api";
import type { Product } from "@/lib/types";

/**
 * Catalog + conversational shopping page. The catalog grid/filters below
 * are still the Day 2 Server Component (no client JS needed for browsing);
 * ChatPanel is the Day 3 addition and is the only Client Component on this
 * page, since it needs message-list state (docs/implementation-plan.md
 * Day 3 -- "extend the existing catalog page", not replace it). The
 * backend is the only source of product data in both paths; the one place
 * a rupee number from a human becomes paise is the max-price conversion
 * below -- money is paise everywhere past that point, per AD-06.
 */

type SearchParams = { [key: string]: string | string[] | undefined };

function first(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

function distinctValues(
  products: Product[],
  pick: (product: Product) => (string | null | undefined)[],
): string[] {
  const values = products.flatMap(pick).filter((v): v is string => Boolean(v));
  return Array.from(new Set(values)).sort();
}

export default async function Home({
  searchParams,
}: {
  searchParams: Promise<SearchParams>;
}) {
  const params = await searchParams;

  const category = first(params.category);
  const brand = first(params.brand);
  const color = first(params.color);
  const excludeColor = first(params.exclude_color);
  const availableOnly = first(params.available_only) === "true";
  const maxPriceRupeesRaw = first(params.max_price);
  const maxPricePaise =
    maxPriceRupeesRaw && !Number.isNaN(Number(maxPriceRupeesRaw))
      ? Math.round(Number(maxPriceRupeesRaw) * 100)
      : undefined;

  const [allProducts, filtered] = await Promise.all([
    searchCatalog(),
    searchCatalog({
      category,
      brand,
      color,
      exclude_color: excludeColor,
      available_only: availableOnly || undefined,
      max_price_paise: maxPricePaise,
    }),
  ]);

  const categories = distinctValues(allProducts.results, (p) => [p.category]);
  const brands = distinctValues(allProducts.results, (p) => [p.brand]);
  const colors = distinctValues(allProducts.results, (p) =>
    p.variants.map((v) => (typeof v.color === "string" ? v.color : null)),
  );

  const hasActiveFilters = Boolean(
    category || brand || color || excludeColor || availableOnly || maxPriceRupeesRaw,
  );

  return (
    <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6 p-8">
      <header>
        <h1 className="text-2xl font-semibold">UrbanKicks</h1>
        <p className="text-sm text-neutral-500">
          AgentGuard Commerce. Test Mode payments only.
        </p>
        <p className="mt-1 text-xs italic text-neutral-400">
          The AI can request a transaction. It cannot authorize one.
        </p>
      </header>

      <ChatPanel />

      <form
        method="get"
        className="flex flex-wrap items-end gap-4 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800"
      >
        <label className="flex flex-col text-sm">
          Category
          <select
            name="category"
            defaultValue={category ?? ""}
            className="rounded border border-neutral-300 bg-transparent px-2 py-1 dark:border-neutral-700"
          >
            <option value="">Any</option>
            {categories.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </label>

        <label className="flex flex-col text-sm">
          Brand
          <select
            name="brand"
            defaultValue={brand ?? ""}
            className="rounded border border-neutral-300 bg-transparent px-2 py-1 dark:border-neutral-700"
          >
            <option value="">Any</option>
            {brands.map((b) => (
              <option key={b} value={b}>
                {b}
              </option>
            ))}
          </select>
        </label>

        <label className="flex flex-col text-sm">
          Color
          <select
            name="color"
            defaultValue={color ?? ""}
            className="rounded border border-neutral-300 bg-transparent px-2 py-1 dark:border-neutral-700"
          >
            <option value="">Any</option>
            {colors.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </label>

        <label className="flex flex-col text-sm">
          Exclude color
          <select
            name="exclude_color"
            defaultValue={excludeColor ?? ""}
            className="rounded border border-neutral-300 bg-transparent px-2 py-1 dark:border-neutral-700"
          >
            <option value="">None</option>
            {colors.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </label>

        <label className="flex flex-col text-sm">
          Max price (Rs)
          <input
            type="number"
            name="max_price"
            min={0}
            defaultValue={maxPriceRupeesRaw ?? ""}
            className="w-28 rounded border border-neutral-300 bg-transparent px-2 py-1 dark:border-neutral-700"
          />
        </label>

        <label className="flex items-center gap-2 pb-1.5 text-sm">
          <input
            type="checkbox"
            name="available_only"
            value="true"
            defaultChecked={availableOnly}
          />
          In stock only
        </label>

        <button
          type="submit"
          className="rounded bg-neutral-900 px-4 py-1.5 text-sm text-white dark:bg-white dark:text-neutral-900"
        >
          Apply
        </button>

        {hasActiveFilters && (
          <Link href="/" className="text-sm text-neutral-500 underline">
            Clear
          </Link>
        )}
      </form>

      <p className="text-sm text-neutral-500">
        {filtered.count} product{filtered.count === 1 ? "" : "s"}
      </p>

      {filtered.count === 0 ? (
        <p className="rounded-lg border border-dashed border-neutral-300 p-8 text-center text-neutral-500 dark:border-neutral-700">
          No products match these filters.
        </p>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {filtered.results.map((product) => (
            <ProductCard key={product.id} product={product} />
          ))}
        </div>
      )}
    </main>
  );
}
