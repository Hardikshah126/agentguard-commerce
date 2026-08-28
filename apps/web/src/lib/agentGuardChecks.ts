import type { AgentGuardCheckName } from "./types";

/**
 * The six checks AgentGuard.evaluate() always records, in its own
 * canonical order (services/agentguard/evaluate.py's CHECK_NAMES).
 * Extracted from components/dashboard/AgentGuardDecisionTable.tsx (Day
 * 11) so every merchant-facing surface that lists the six checks --
 * the decision table, the Security Lab, the future Order Investigation
 * page -- uses the exact same labels/order rather than each redeclaring
 * its own copy that could quietly drift.
 */
export const CHECK_LABELS: Record<AgentGuardCheckName, string> = {
  agent_permission: "Agent Permission",
  customer_consent: "Customer Consent",
  cart_integrity: "Cart Integrity",
  inventory: "Inventory",
  transaction_limit: "Transaction Limit",
  idempotency: "Idempotency",
};

export const CHECK_ORDER: AgentGuardCheckName[] = [
  "agent_permission", "customer_consent", "cart_integrity",
  "inventory", "transaction_limit", "idempotency",
];
