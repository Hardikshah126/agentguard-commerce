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

/** Mirrors apps/api/schemas/cart.py. */
export interface CartItem {
  item_id: string;
  product_id: string;
  name: string;
  brand: string | null;
  images: string[];
  variant: Record<string, unknown>;
  quantity: number;
  /** Integer paise. Never format directly -- use formatPaiseAsRupees. */
  unit_price_paise: number;
  line_total_paise: number;
  attributes: Record<string, unknown>;
}

export interface UpsellCandidate {
  product_id: string;
  name: string;
  brand: string | null;
  price_paise: number;
  images: string[];
}

export interface Cart {
  id: string;
  status: string;
  version: number;
  currency: string;
  subtotal_paise: number;
  total_paise: number;
  items: CartItem[];
  upsell: UpsellCandidate[];
}

/** Mirrors apps/api/schemas/checkout.py's ConfirmationOut. */
export interface Confirmation {
  id: string;
  cart_id: string;
  cart_version: number;
  customer_id: string;
  session_id: string;
  /** Integer paise. Never format directly -- use formatPaiseAsRupees. */
  approved_amount_paise: number;
  currency: string;
  status: string;
  confirmed_at: string;
  expires_at: string;
}

/**
 * Mirrors apps/api/schemas/payments.py's PaymentAllowOut / PaymentBlockOut
 * -- a discriminated union on `decision`, matching the backend's own
 * "two shapes, not one" response for POST /payments/create.
 */
export interface PaymentAllow {
  decision: "ALLOW";
  order_id: string;
  razorpay_order_id: string;
  /** Integer paise. Never format directly -- use formatPaiseAsRupees. */
  amount_paise: number;
  currency: string;
  /** Publishable key only -- never the secret. */
  razorpay_key_id: string;
}

export interface PaymentBlock {
  decision: "BLOCK";
  checks: Record<string, string>;
  reasons: string[];
  /** Integer paise. Never format directly -- use formatPaiseAsRupees. */
  expected_amount_paise: number;
  requested_amount_paise: number | null;
}

export type PaymentResult = PaymentAllow | PaymentBlock;

/**
 * Mirrors apps/api/schemas/payments.py's PaymentVerifyOut -- the response
 * from POST /payments/{order_id}/verify (Day 8's synchronous checkout-
 * signature verification, distinct from the webhook path).
 */
export interface PaymentVerifyResult {
  order_id: string;
  status: "PAID" | "FAILED" | "PENDING_PAYMENT" | "PROCESSING" | "UNKNOWN" | "CANCELLED";
  changed: boolean;
}
