import { formatPaiseAsRupees } from "@/lib/format";
import type { Product } from "@/lib/types";

function distinctColors(product: Product): string[] {
  const colors = product.variants
    .map((variant) => (typeof variant.color === "string" ? variant.color : null))
    .filter((color): color is string => Boolean(color));
  return Array.from(new Set(colors));
}

function distinctSizes(product: Product): string[] {
  const sizes = product.variants.flatMap((variant) =>
    Array.isArray(variant.size) ? variant.size : [],
  );
  return Array.from(new Set(sizes));
}

export function ProductCard({ product }: { product: Product }) {
  const colors = distinctColors(product);
  const sizes = distinctSizes(product);
  const useCase = product.attributes?.use_case;
  const image = product.images[0];

  return (
    <div className="flex flex-col overflow-hidden rounded-lg border border-neutral-200 bg-white dark:border-neutral-800 dark:bg-neutral-900">
      {image ? (
        // Local, static /public SVG placeholders (see
        // database/seed/seed_day1.py) -- plain <img>, not next/image,
        // because next/image blocks SVG by default and enabling it needs
        // extra config (dangerouslyAllowSVG) this doesn't warrant yet.
        // Real photography can replace these files later
        // (implementation-plan.md Day 12) with no code change here --
        // revisit next/image then, when there's an actual optimization
        // case (JPEG/PNG, real bandwidth) to make it worth the config.
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={image}
          alt={product.name}
          className="aspect-square w-full object-cover"
        />
      ) : (
        // Only reachable if a product is ever seeded with no image at all
        // -- not the current catalog, but kept as a graceful fallback
        // rather than an empty box.
        <div className="flex aspect-square items-center justify-center bg-gradient-to-br from-neutral-100 to-neutral-200 dark:from-neutral-800 dark:to-neutral-900">
          <span className="text-5xl font-bold text-neutral-300 dark:text-neutral-700">
            {product.name.charAt(0)}
          </span>
        </div>
      )}

      <div className="flex flex-1 flex-col gap-1 p-4">
        <div className="flex items-baseline justify-between gap-2">
          <h3 className="font-semibold">{product.name}</h3>
          <span className="font-mono text-sm whitespace-nowrap">
            {formatPaiseAsRupees(product.price_paise)}
          </span>
        </div>

        {product.brand && (
          <p className="text-sm text-neutral-500">{product.brand}</p>
        )}

        {colors.length > 0 && (
          <p className="text-sm">
            <span className="text-neutral-500">Color: </span>
            {colors.join(", ")}
          </p>
        )}

        {sizes.length > 0 && (
          <p className="text-sm">
            <span className="text-neutral-500">Size: </span>
            {sizes.join(", ")}
          </p>
        )}

        {typeof useCase === "string" && (
          <p className="text-xs text-neutral-500 capitalize">
            {useCase.replace(/_/g, " ")}
          </p>
        )}

        <p
          className={`mt-auto pt-2 text-xs font-medium ${
            product.available
              ? "text-green-700 dark:text-green-500"
              : "text-red-700 dark:text-red-500"
          }`}
        >
          {product.available ? `In stock (${product.stock})` : "Out of stock"}
        </p>
      </div>
    </div>
  );
}
