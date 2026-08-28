"""services/analytics/service.py -- Day 11 dashboard analytics.

Real Postgres, no mocked DB, same convention as tests/payments/. Every
aggregate function reads across the WHOLE orders/carts/guard_decisions/
products tables (no per-test tenant isolation exists in this single-
merchant MVP -- services/analytics/service.py's own module docstring),
and earlier tests in the same suite run commit real rows that persist.
So every assertion here is a BEFORE/AFTER DELTA around exactly the rows
this test itself creates, never an absolute count -- the same discipline
tests/payments/test_reconciliation.py already applies to stock levels,
applied here to dashboard aggregates instead.

Money and amounts stay integer paise throughout (AD-06).
"""

import uuid
from datetime import datetime, timezone

import pytest

from services.agentguard import evaluate as agentguard
from services.analytics import service as analytics_service
from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.payments import service as payments_service
from services.session.service import create_session


def _fake_create_order(order_id: str | None = None):
    order_id = order_id or f"order_FAKE_{uuid.uuid4().hex[:12]}"

    def _create(*, amount_paise, currency, receipt):
        return {"id": order_id, "amount": amount_paise, "currency": currency, "status": "created"}

    return _create


def _make_session(db_connection):
    _, context = create_session(db_connection)
    yield context.id
    with db_connection.cursor() as cur:
        cur.execute(
            "DELETE FROM orders WHERE cart_id IN (SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute(
            "DELETE FROM guard_decisions WHERE cart_id IN (SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute(
            "DELETE FROM customer_confirmations WHERE cart_id IN (SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute(
            "DELETE FROM cart_items WHERE cart_id IN (SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute("DELETE FROM carts WHERE session_id = %s", (context.id,))
        cur.execute("DELETE FROM audit_logs WHERE session_id = %s", (context.id,))
        cur.execute("DELETE FROM sessions WHERE id = %s", (context.id,))
        cur.execute("DELETE FROM customers WHERE id = %s", (context.id,))
    db_connection.commit()


@pytest.fixture
def session_id(db_connection):
    yield from _make_session(db_connection)


@pytest.fixture
def nike_air_run_id(db_connection) -> str:
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        return str(cur.fetchone()[0])


@pytest.fixture(autouse=True)
def _restore_nike_air_run_stock(db_connection, nike_air_run_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        before = cur.fetchone()[0]
    yield
    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = %s WHERE id = %s", (before, nike_air_run_id))
    db_connection.commit()


def _make_allowed_order(db_connection, session_id, nike_air_run_id, *, quantity=1):
    """Cart -> confirm -> ALLOW, via the exact production call path
    (services/payments/service.py's create_payment). Returns (order_id,
    amount_paise, cart_id)."""
    cart = cart_service.create_cart(db_connection, session_id)
    cart = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=quantity,
    )
    checkout_service.create_confirmation(db_connection, cart_id=cart["id"], session_id=session_id)
    result = payments_service.create_payment(
        db_connection, session_id=session_id, requested_amount_paise=cart["total_paise"],
        create_order=_fake_create_order(),
    )
    assert result["decision"] == "ALLOW"
    return result["order_id"], cart["total_paise"], cart["id"]


def _make_blocked_decision(db_connection, session_id, nike_air_run_id):
    """Cart -> confirm -> BLOCK via a wrong requested_amount (the exact
    failure-demo mechanism, payment-flow.md section 2). Returns
    (authoritative_amount_paise, requested_amount_paise)."""
    cart = cart_service.create_cart(db_connection, session_id)
    cart = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=1,
    )
    checkout_service.create_confirmation(db_connection, cart_id=cart["id"], session_id=session_id)
    wrong_amount = cart["total_paise"] * 10
    result = payments_service.create_payment(
        db_connection, session_id=session_id, requested_amount_paise=wrong_amount,
    )
    assert result["decision"] == "BLOCK"
    return cart["total_paise"], wrong_amount


# --- summary --------------------------------------------------------------

def test_summary_total_and_paid_orders_reflect_a_new_paid_order(
    db_connection, session_id, nike_air_run_id,
):
    before = analytics_service.get_summary(db_connection)
    order_id, amount_paise, _cart_id = _make_allowed_order(db_connection, session_id, nike_air_run_id)
    payments_service.mark_order_paid(db_connection, order_id)

    after = analytics_service.get_summary(db_connection)
    assert after.total_orders == before.total_orders + 1
    assert after.paid_orders == before.paid_orders + 1
    assert after.failed_orders == before.failed_orders
    assert after.total_revenue_paise == before.total_revenue_paise + amount_paise


def test_summary_failed_orders_increments_without_touching_revenue(
    db_connection, session_id, nike_air_run_id,
):
    before = analytics_service.get_summary(db_connection)
    order_id, _amount_paise, _cart_id = _make_allowed_order(db_connection, session_id, nike_air_run_id)
    payments_service.mark_order_failed(db_connection, order_id)

    after = analytics_service.get_summary(db_connection)
    assert after.total_orders == before.total_orders + 1
    assert after.failed_orders == before.failed_orders + 1
    assert after.paid_orders == before.paid_orders
    assert after.total_revenue_paise == before.total_revenue_paise, (
        "a FAILED order must never contribute to revenue"
    )


def test_summary_blocked_transactions_counts_guard_decisions_not_orders(
    db_connection, session_id, nike_air_run_id,
):
    before = analytics_service.get_summary(db_connection)
    _make_blocked_decision(db_connection, session_id, nike_air_run_id)

    after = analytics_service.get_summary(db_connection)
    assert after.blocked_transactions == before.blocked_transactions + 1
    assert after.total_orders == before.total_orders, "a BLOCK must never create an orders row"


def test_summary_average_order_value_matches_the_stated_formula(
    db_connection, session_id, nike_air_run_id,
):
    before = analytics_service.get_summary(db_connection)
    order_id, amount_paise, _cart_id = _make_allowed_order(
        db_connection, session_id, nike_air_run_id, quantity=2,
    )
    payments_service.mark_order_paid(db_connection, order_id)

    after = analytics_service.get_summary(db_connection)
    expected_average = round(
        (before.total_revenue_paise + amount_paise) / (before.paid_orders + 1)
    )
    assert after.average_order_value_paise == expected_average


def test_summary_active_and_converted_carts_reflect_cart_status(
    db_connection, session_id, nike_air_run_id,
):
    before = analytics_service.get_summary(db_connection)
    cart = cart_service.create_cart(db_connection, session_id)
    after_create = analytics_service.get_summary(db_connection)
    assert after_create.active_carts == before.active_carts + 1

    cart = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=1,
    )
    checkout_service.create_confirmation(db_connection, cart_id=cart["id"], session_id=session_id)
    result = payments_service.create_payment(
        db_connection, session_id=session_id, requested_amount_paise=cart["total_paise"],
        create_order=_fake_create_order(),
    )
    payments_service.mark_order_paid(db_connection, result["order_id"])

    after_paid = analytics_service.get_summary(db_connection)
    assert after_paid.converted_carts == before.converted_carts + 1
    assert after_paid.active_carts == before.active_carts, (
        "the cart moved ACTIVE -> LOCKED -> CONVERTED, net zero change to the active count"
    )


def test_summary_low_stock_items_reflects_the_documented_threshold(db_connection, nike_air_run_id):
    assert analytics_service.LOW_STOCK_THRESHOLD == 5, (
        "this test and services/analytics/service.py's own docstring both "
        "assert the exact documented threshold -- if this changes, update both"
    )
    before = analytics_service.get_summary(db_connection)
    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = 3 WHERE id = %s", (nike_air_run_id,))
    db_connection.commit()
    try:
        after = analytics_service.get_summary(db_connection)
        assert after.low_stock_items == before.low_stock_items + 1
        assert after.inventory_items == before.inventory_items, "inventory_items counts all products, not just low-stock ones"
    finally:
        with db_connection.cursor() as cur:
            cur.execute("UPDATE products SET stock = 27 WHERE id = %s", (nike_air_run_id,))
        db_connection.commit()


# --- revenue ----------------------------------------------------------------

def test_revenue_daily_bucket_reflects_a_new_paid_order_today(
    db_connection, session_id, nike_air_run_id,
):
    today = datetime.now(timezone.utc).date().isoformat()

    def _revenue_for_today(series):
        return next((p.revenue_paise for p in series if p.period == today), 0)

    before = _revenue_for_today(analytics_service.get_revenue_series(db_connection, group_by="day"))
    order_id, amount_paise, _cart_id = _make_allowed_order(db_connection, session_id, nike_air_run_id)
    payments_service.mark_order_paid(db_connection, order_id)

    after = _revenue_for_today(analytics_service.get_revenue_series(db_connection, group_by="day"))
    assert after == before + amount_paise


def test_revenue_weekly_and_monthly_grouping_both_execute_and_include_today(
    db_connection, session_id, nike_air_run_id,
):
    order_id, amount_paise, _cart_id = _make_allowed_order(db_connection, session_id, nike_air_run_id)
    payments_service.mark_order_paid(db_connection, order_id)

    for group_by in ("week", "month"):
        series = analytics_service.get_revenue_series(db_connection, group_by=group_by)
        assert sum(p.revenue_paise for p in series) >= amount_paise
        assert all(isinstance(p.period, str) and p.period for p in series)


def test_revenue_only_counts_paid_orders_not_failed(db_connection, session_id, nike_air_run_id):
    today = datetime.now(timezone.utc).date().isoformat()

    def _revenue_for_today(series):
        return next((p.revenue_paise for p in series if p.period == today), 0)

    before = _revenue_for_today(analytics_service.get_revenue_series(db_connection, group_by="day"))
    order_id, _amount_paise, _cart_id = _make_allowed_order(db_connection, session_id, nike_air_run_id)
    payments_service.mark_order_failed(db_connection, order_id)

    after = _revenue_for_today(analytics_service.get_revenue_series(db_connection, group_by="day"))
    assert after == before, "a FAILED order's amount must not appear in the revenue series"


def test_revenue_rejects_an_unknown_group_by(db_connection):
    with pytest.raises(ValueError):
        analytics_service.get_revenue_series(db_connection, group_by="century")


# --- agentguard ---------------------------------------------------------

def test_agentguard_summary_allow_count_reflects_a_new_allow(
    db_connection, session_id, nike_air_run_id,
):
    before = analytics_service.get_agentguard_summary(db_connection)
    _make_allowed_order(db_connection, session_id, nike_air_run_id)

    after = analytics_service.get_agentguard_summary(db_connection)
    assert after.allow_count == before.allow_count + 1
    assert after.total_evaluations == before.total_evaluations + 1
    assert after.block_count == before.block_count


def test_agentguard_summary_block_count_and_cart_integrity_mismatch_reflect_a_new_block(
    db_connection, session_id, nike_air_run_id,
):
    before = analytics_service.get_agentguard_summary(db_connection)
    _make_blocked_decision(db_connection, session_id, nike_air_run_id)

    after = analytics_service.get_agentguard_summary(db_connection)
    assert after.block_count == before.block_count + 1
    assert after.total_evaluations == before.total_evaluations + 1
    assert after.cart_integrity_mismatches == before.cart_integrity_mismatches + 1
    # The failure-demo mismatch never touches any other check.
    assert after.agent_permission_failures == before.agent_permission_failures
    assert after.consent_failures == before.consent_failures
    assert after.inventory_failures == before.inventory_failures
    assert after.idempotency_failures == before.idempotency_failures


def test_agentguard_summary_top_block_reasons_includes_the_new_reason(
    db_connection, session_id, nike_air_run_id,
):
    _make_blocked_decision(db_connection, session_id, nike_air_run_id)
    after = analytics_service.get_agentguard_summary(db_connection)
    all_reasons = {row["reason"] for row in after.top_block_reasons}
    assert any("does not match customer-approved amount" in reason for reason in all_reasons)


def test_agentguard_summary_average_latency_is_explicitly_null_not_fabricated(db_connection):
    summary = analytics_service.get_agentguard_summary(db_connection)
    assert summary.average_evaluation_latency_ms is None


def test_agentguard_summary_never_calls_evaluate(db_connection, session_id, nike_air_run_id, monkeypatch):
    """Day 11 spec section 6: 'DO NOT re-run AgentGuard... derived from
    recorded decisions'. Create one real decision first (via the real
    evaluate()), THEN patch evaluate() to explode, and confirm the summary
    function still succeeds -- proving it never calls evaluate() itself."""
    _make_allowed_order(db_connection, session_id, nike_air_run_id)

    def _explode(*args, **kwargs):
        raise AssertionError("get_agentguard_summary must never call AgentGuard.evaluate()")

    monkeypatch.setattr(agentguard, "evaluate", _explode)
    analytics_service.get_agentguard_summary(db_connection)  # must not raise


# --- decisions --------------------------------------------------------------

def test_decisions_are_returned_exactly_as_stored_and_never_recomputed(
    db_connection, session_id, nike_air_run_id, monkeypatch,
):
    expected_amount, requested_amount = _make_blocked_decision(db_connection, session_id, nike_air_run_id)

    def _explode(*args, **kwargs):
        raise AssertionError("get_decisions must never call AgentGuard.evaluate()")

    monkeypatch.setattr(agentguard, "evaluate", _explode)

    page = analytics_service.get_decisions(db_connection, limit=1, sort="created_at_desc")
    latest = page.decisions[0]

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT checks, reasons, decision, authoritative_amount_paise, "
            "requested_amount_paise, cart_version, idempotency_key FROM guard_decisions "
            "WHERE id = %s",
            (latest.id,),
        )
        row = cur.fetchone()

    assert latest.checks == row[0], "checks must be the stored dict, byte-for-byte"
    assert latest.reasons == row[1]
    assert latest.decision == row[2] == "BLOCK"
    assert latest.authoritative_amount_paise == row[3] == expected_amount
    assert latest.requested_amount_paise == row[4] == requested_amount
    assert latest.cart_version == row[5]
    assert latest.idempotency_key == row[6]
    assert latest.difference_paise == abs(requested_amount - expected_amount)


def test_decisions_expected_and_requested_amounts_stay_separated_on_allow(
    db_connection, session_id, nike_air_run_id,
):
    order_id, amount_paise, _cart_id = _make_allowed_order(db_connection, session_id, nike_air_run_id)
    page = analytics_service.get_decisions(db_connection, limit=1, sort="created_at_desc")
    latest = page.decisions[0]
    assert latest.decision == "ALLOW"
    assert latest.authoritative_amount_paise == amount_paise
    assert latest.requested_amount_paise == amount_paise
    assert latest.difference_paise == 0


def test_decisions_newest_first_by_default(db_connection, session_id, nike_air_run_id):
    _make_allowed_order(db_connection, session_id, nike_air_run_id)
    import time

    time.sleep(0.01)
    _make_blocked_decision(db_connection, session_id, nike_air_run_id)

    page = analytics_service.get_decisions(db_connection, limit=2, sort="created_at_desc")
    assert page.decisions[0].created_at >= page.decisions[1].created_at


def test_decisions_pagination_offset_does_not_repeat_rows(db_connection, session_id, nike_air_run_id):
    _make_allowed_order(db_connection, session_id, nike_air_run_id)
    _make_allowed_order(db_connection, session_id, nike_air_run_id)

    page_1 = analytics_service.get_decisions(db_connection, limit=1, offset=0)
    page_2 = analytics_service.get_decisions(db_connection, limit=1, offset=1)
    assert page_1.decisions[0].id != page_2.decisions[0].id
    assert page_1.total_count == page_2.total_count


def test_decisions_rejects_an_unknown_sort(db_connection):
    with pytest.raises(ValueError):
        analytics_service.get_decisions(db_connection, sort="amount_desc")


def test_decisions_customer_label_falls_back_to_short_guest_id_when_name_is_null(
    db_connection, session_id, nike_air_run_id,
):
    _make_allowed_order(db_connection, session_id, nike_air_run_id)
    page = analytics_service.get_decisions(db_connection, limit=1, sort="created_at_desc")
    latest = page.decisions[0]
    assert latest.customer_label == f"Guest {latest.customer_id[:8]}", (
        "database/seed/... and services/session/service.py's create_session leave "
        "customers.name NULL for guest checkout -- no name must be invented"
    )


# --- inventory ------------------------------------------------------------

def test_inventory_reflects_live_stock_and_the_documented_threshold(db_connection, nike_air_run_id):
    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = 2 WHERE id = %s", (nike_air_run_id,))
    db_connection.commit()
    try:
        inventory = analytics_service.get_inventory(db_connection)
        nike = next(item for item in inventory.items if item.product_id == nike_air_run_id)
        assert nike.stock == 2
        assert nike.low_stock is True
        assert inventory.low_stock_threshold == analytics_service.LOW_STOCK_THRESHOLD
    finally:
        with db_connection.cursor() as cur:
            cur.execute("UPDATE products SET stock = 27 WHERE id = %s", (nike_air_run_id,))
        db_connection.commit()


def test_inventory_never_mutates_stock(db_connection, nike_air_run_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        before = cur.fetchone()[0]
    analytics_service.get_inventory(db_connection)
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        after = cur.fetchone()[0]
    assert after == before
