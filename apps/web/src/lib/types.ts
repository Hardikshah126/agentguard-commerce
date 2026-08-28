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
/** The six checks AgentGuard.evaluate() always records, in the fixed
 * order services/agentguard/evaluate.py's CHECK_NAMES defines them --
 * same type already used by the Day 11 merchant dashboard
 * (lib/types.ts's AgentGuardCheckName), reused here rather than
 * redeclared. */
export type PaymentCheckName =
  | "agent_permission"
  | "customer_consent"
  | "cart_integrity"
  | "inventory"
  | "transaction_limit"
  | "idempotency";

export interface PaymentAllow {
  decision: "ALLOW";
  order_id: string;
  razorpay_order_id: string;
  /** Integer paise. Never format directly -- use formatPaiseAsRupees. */
  amount_paise: number;
  currency: string;
  /** Publishable key only -- never the secret. */
  razorpay_key_id: string;
  /** Recorded exactly as AgentGuard evaluated them -- never recomputed
   * client-side. Added so the customer-facing AgentGuard checkpoint can
   * show real per-check results on ALLOW too, not just on BLOCK. */
  checks: Record<PaymentCheckName, "PASS" | "FAIL">;
  /** The SAME untrusted value from the request, echoed back for
   * comparison/display only -- never the amount charged (that's always
   * amount_paise above, AgentGuard's own authoritative recompute). */
  requested_amount_paise: number | null;
}

export interface PaymentBlock {
  decision: "BLOCK";
  checks: Record<PaymentCheckName, "PASS" | "FAIL">;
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

/**
 * Day 11 merchant dashboard. Mirrors apps/api/schemas/dashboard.py --
 * every *_paise field is an integer, never formatted here (use
 * formatPaiseAsRupees at the point of display, same rule as every other
 * type in this file).
 */
export interface DashboardSummary {
  total_orders: number;
  paid_orders: number;
  failed_orders: number;
  blocked_transactions: number;
  total_revenue_paise: number;
  average_order_value_paise: number;
  inventory_items: number;
  low_stock_items: number;
  active_carts: number;
  converted_carts: number;
}

export interface RevenuePeriod {
  period: string;
  revenue_paise: number;
}

export interface BlockReason {
  reason: string;
  count: number;
}

export interface AgentGuardSummary {
  total_evaluations: number;
  allow_count: number;
  block_count: number;
  top_block_reasons: BlockReason[];
  /** Not tracked anywhere in this codebase -- see services/analytics/
   * service.py's get_agentguard_summary docstring. Always null; render as
   * "not tracked", never as 0. */
  average_evaluation_latency_ms: number | null;
  transaction_limit_violations: number;
  cart_integrity_mismatches: number;
  inventory_failures: number;
  consent_failures: number;
  agent_permission_failures: number;
  idempotency_failures: number;
}

/** The six checks AgentGuard always records, in the fixed order
 * services/agentguard/evaluate.py's CHECK_NAMES defines them. */
export type AgentGuardCheckName =
  | "agent_permission"
  | "customer_consent"
  | "cart_integrity"
  | "inventory"
  | "transaction_limit"
  | "idempotency";

/** Mirrors apps/api/schemas/dashboard.py's DecisionOut -- a guard_decisions
 * row exactly as stored, never recomputed. `checks`/`reasons` come
 * straight from the DB; see that schema's own comment on why `reasons` is
 * a flat list rather than one-per-check (no such column exists). */
export interface AgentGuardDecision {
  id: string;
  created_at: string;
  customer_id: string;
  customer_label: string;
  decision: "ALLOW" | "BLOCK";
  authoritative_amount_paise: number;
  requested_amount_paise: number | null;
  difference_paise: number | null;
  cart_id: string;
  cart_version: number;
  idempotency_key: string;
  checks: Record<AgentGuardCheckName, "PASS" | "FAIL">;
  reasons: string[];
}

export interface DecisionsPage {
  decisions: AgentGuardDecision[];
  total_count: number;
}

export interface InventoryItem {
  product_id: string;
  name: string;
  stock: number;
  low_stock: boolean;
}

export interface Inventory {
  items: InventoryItem[];
  low_stock_threshold: number;
}
