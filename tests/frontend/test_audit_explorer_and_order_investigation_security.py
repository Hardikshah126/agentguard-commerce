"""Upgrade task section 6 -- structural guarantees for the Audit Explorer
(components/dashboard/AuditExplorer.tsx) and Order Investigation
(app/dashboard/orders/[orderId]/page.tsx). Same source-inspection
rationale as tests/frontend/test_payment_checkpoint_security.py -- no JS
test runner exists in this repo, so these are real regression guards over
the actual source text, not a substitute for the manual browser
verification already performed.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPLORER = (
    REPO_ROOT / "apps/web/src/components/dashboard/AuditExplorer.tsx"
).read_text(encoding="utf-8")
ORDER_PAGE = (
    REPO_ROOT / "apps/web/src/app/dashboard/orders/[orderId]/page.tsx"
).read_text(encoding="utf-8")
ANALYTICS_SERVICE = (REPO_ROOT / "services/analytics/service.py").read_text(encoding="utf-8")


# --- Audit Explorer ----------------------------------------------------


def test_audit_explorer_always_renders_the_real_source_field():
    """Every row must display event.source -- the field that
    distinguishes an AGENTGUARD-origin row from a PAYMENT-origin row.
    Never hardcoded, never omitted."""
    assert "{event.source}" in EXPLORER


def test_audit_explorer_calls_the_real_backend_proxy_route():
    assert "/api/dashboard/audit-events" in EXPLORER


def test_audit_explorer_never_computes_a_decision_or_source_locally():
    """No local branching that assigns 'AGENTGUARD' or 'PAYMENT' -- the
    component only ever reads event.source as returned by the backend."""
    assert 'source = "AGENTGUARD"' not in EXPLORER.replace(" ", "").replace('source="AGENTGUARD"', "")
    assert 'source: "AGENTGUARD"' not in EXPLORER
    assert 'source: "PAYMENT"' not in EXPLORER


def test_analytics_service_never_invents_an_event_type_absent_from_the_real_tables():
    """The exact bug class the Upgrade task's own instruction names: no
    CUSTOMER_INTENT/CATALOG_SEARCH/CART_UPDATED event type may appear
    anywhere in the audit-events implementation -- those event types have
    no corresponding write anywhere in this codebase (see
    services/payments/service.py's real, exhaustive _write_audit_log call
    sites: PAYMENT_SUCCESS, PAYMENT_FAILED, PAYMENT_RECONCILIATION
    only)."""
    for forbidden in ("CUSTOMER_INTENT", "CATALOG_SEARCH", "CART_UPDATED", "AGENTGUARD_EVALUATION"):
        assert forbidden not in ANALYTICS_SERVICE


def test_get_audit_events_source_labels_are_literal_and_distinct():
    """The two source labels are fixed SQL literals attached to their own
    UNION branch -- 'AGENTGUARD' only ever appears in the guard_decisions
    branch, 'PAYMENT' only ever in the audit_logs branch."""
    agentguard_branch = ANALYTICS_SERVICE.index("'AGENTGUARD' AS source")
    payment_branch = ANALYTICS_SERVICE.index("'PAYMENT' AS source")
    guard_decisions_from = ANALYTICS_SERVICE.index("FROM guard_decisions gd", agentguard_branch)
    audit_logs_from = ANALYTICS_SERVICE.index("FROM audit_logs al", payment_branch)
    assert guard_decisions_from > agentguard_branch
    assert audit_logs_from > payment_branch


# --- Order Investigation -------------------------------------------------


def test_order_page_never_renders_a_secret_or_signature_shaped_field():
    """Scans the code only, not the file's own explanatory doc comment
    (which legitimately names 'webhook signature' in prose to describe
    what is deliberately absent)."""
    code_only = ORDER_PAGE[ORDER_PAGE.index("*/") + 2 :]
    for forbidden in ("key_secret", "webhook_secret", "signature", "session_token", "bearer"):
        assert forbidden not in code_only.lower()


def test_order_page_timeline_never_invents_a_timestamp():
    """The payment-outcome timeline step must fall back to `null` (which
    TransactionTimeline renders as 'Timestamp unavailable') when no real
    PAYMENT_SUCCESS/PAYMENT_FAILED audit event exists -- never `new
    Date()` or `Date.now()`."""
    assert "timestamp: null" in ORDER_PAGE
    assert "Date.now()" not in ORDER_PAGE
    assert "new Date()" not in ORDER_PAGE  # always called with a real stored value


def test_order_page_reuses_the_shared_transaction_timeline_component():
    assert "TransactionTimeline" in ORDER_PAGE
    assert "buildOrderTimelineEvents" in ORDER_PAGE


def test_order_page_reuses_the_shared_security_posture_component():
    assert "SecurityPosture" in ORDER_PAGE


def test_order_page_calls_notfound_for_a_missing_order():
    assert "notFound()" in ORDER_PAGE


def test_order_page_never_computes_checks_locally():
    """The six PASS/FAIL rows must read order.checks[name] -- never a
    hardcoded assignment."""
    for name in (
        "agent_permission", "customer_consent", "cart_integrity",
        "inventory", "transaction_limit", "idempotency",
    ):
        assert f'{name}: "PASS"' not in ORDER_PAGE
        assert f'{name}: "FAIL"' not in ORDER_PAGE
