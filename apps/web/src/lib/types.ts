/**
 * Mirrors apps/api/schemas/catalog.py's ProductOut / SearchResponse.
 * Kept as a plain type file, not generated -- Day 2 scope, two fields on
 * one endpoint pair. Revisit (e.g. openapi-typescript) if the API surface
 * grows enough that hand-syncing becomes a real maintenance cost.
 */

export interface ProductVariant {
  color?: string;
  size?: string[];
  [key: string]: unknown;
}

export interface Product {
  id: string;
  name: string;
  brand: string | null;
  description: string | null;
  category: string | null;
  /** Integer paise. Never format this directly -- use formatPaiseAsRupees. */
  price_paise: number;
  currency: string;
  stock: number;
  available: boolean;
  images: string[];
  variants: ProductVariant[];
  attributes: Record<string, unknown>;
}

export interface CatalogSearchResponse {
  count: number;
  results: Product[];
}
