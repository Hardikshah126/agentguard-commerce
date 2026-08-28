"""Day 11: merchant dashboard response shapes.

Mirrors services/analytics/service.py's dataclasses field-for-field --
this file only adds response-shape validation (same "services return
plain data, the API layer validates it into typed responses" convention
as apps/api/schemas/payments.py), no logic of its own. Every money field
stays integer paise (AD-06); the frontend is the only place that becomes
a rupee string.
"""

from pydantic import BaseModel


class SummaryOut(BaseModel):
    total_orders: int
    paid_orders: int
    failed_orders: int
    blocked_transactions: int
    total_revenue_paise: int
    average_order_value_paise: int
    inventory_items: int
    low_stock_items: int
    active_carts: int
    converted_carts: int


class RevenuePeriodOut(BaseModel):
    period: str
    revenue_paise: int


class BlockReasonOut(BaseModel):
    reason: str
    count: int


class AgentGuardSummaryOut(BaseModel):
    total_evaluations: int
    allow_count: int
    block_count: int
    top_block_reasons: list[BlockReasonOut]
    # Not tracked -- see services/analytics/service.py's
    # get_agentguard_summary docstring. Always null, never fabricated.
    average_evaluation_latency_ms: float | None
    transaction_limit_violations: int
    cart_integrity_mismatches: int
    inventory_failures: int
    consent_failures: int
    agent_permission_failures: int
    idempotency_failures: int


class DecisionOut(BaseModel):
    id: str
    created_at: str
    customer_id: str
    customer_label: str
    decision: str
    authoritative_amount_paise: int
    requested_amount_paise: int | None
    difference_paise: int | None
    cart_id: str
    cart_version: int
    idempotency_key: str
    # Recorded exactly as services/agentguard/evaluate.py wrote them --
    # never recomputed. checks: {check_name: "PASS"|"FAIL"}, six fixed
    # keys. reasons: a flat list of human-readable strings (not a
    # per-check mapping -- guard_decisions has no such column; see the
    # Day 11 final report for why the decision-details UI shows reasons
    # as a list rather than attaching one to each check row).
    checks: dict[str, str]
    reasons: list[str]
    # The real orders.id this ALLOW decision produced (null for BLOCK,
    # which never creates an order) -- see services/analytics/service.py's
    # Decision.order_id docstring.
    order_id: str | None


class DecisionsPageOut(BaseModel):
    decisions: list[DecisionOut]
    total_count: int


class InventoryItemOut(BaseModel):
    product_id: str
    name: str
    stock: int
    low_stock: bool


class InventoryOut(BaseModel):
    items: list[InventoryItemOut]
    low_stock_threshold: int


class AgentInfoOut(BaseModel):
    agent_id: str
    role: str
    status: str
    created_at: str
    max_autonomous_amount_paise: int


class AuditEventOut(BaseModel):
    id: str
    timestamp: str
    # Which real table this row came from -- "AGENTGUARD" (guard_decisions)
    # or "PAYMENT" (audit_logs), never blurred or relabeled.
    source: str
    event_type: str
    decision: str | None
    reason: str | None
    session_id: str
    customer_id: str
    customer_label: str


class AuditEventsPageOut(BaseModel):
    events: list[AuditEventOut]
    total_count: int


class OrderLineItemOut(BaseModel):
    product_id: str
    name: str
    quantity: int
    unit_price_paise: int
    line_total_paise: int


class OrderAuditEventOut(BaseModel):
    id: str
    timestamp: str
    actor: str
    action: str
    decision: str | None
    reason: str | None


class OrderDetailOut(BaseModel):
    order_id: str
    status: str
    amount_paise: int
    currency: str
    # Razorpay's own opaque reference ids -- never a key, secret, or
    # webhook signature (docs/security.md).
    razorpay_order_id: str | None
    razorpay_payment_id: str | None
    created_at: str
    updated_at: str
    customer_id: str
    customer_label: str
    cart_id: str
    items: list[OrderLineItemOut]
    guard_decision_id: str
    decision: str
    checks: dict[str, str]
    reasons: list[str]
    requested_amount_paise: int | None
    authoritative_amount_paise: int
    idempotency_key: str
    guard_decision_at: str
    confirmed_at: str | None
    audit_events: list[OrderAuditEventOut]
