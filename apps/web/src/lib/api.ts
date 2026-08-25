import type { CatalogSearchResponse } from "./types";

// Server-only env var (no NEXT_PUBLIC_ prefix) -- catalog fetches happen in
// Server Components, never in the browser, so the API base URL never needs
// to reach the client bundle.
const API_BASE_URL = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";

export interface CatalogSearchParams {
  category?: string;
  brand?: string;
  max_price_paise?: number;
  color?: string;
  exclude_color?: string;
  available_only?: boolean;
}

export async function searchCatalog(
  params: CatalogSearchParams = {},
): Promise<CatalogSearchResponse> {
  const query = new URLSearchParams();
  if (params.category) query.set("category", params.category);
  if (params.brand) query.set("brand", params.brand);
  if (params.max_price_paise !== undefined) {
    query.set("max_price_paise", String(params.max_price_paise));
  }
  if (params.color) query.set("color", params.color);
  if (params.exclude_color) query.set("exclude_color", params.exclude_color);
  if (params.available_only) query.set("available_only", "true");

  const response = await fetch(
    `${API_BASE_URL}/catalog/search?${query.toString()}`,
    { cache: "no-store" },
  );
  if (!response.ok) {
    throw new Error(`Catalog search failed: ${response.status}`);
  }
  return response.json();
}
