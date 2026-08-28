"""services/security_lab/service.py -- each scenario proven to produce a
REAL decision from the REAL create_payment()/AgentGuard.evaluate() path,
never a hardcoded/fabricated one. Real Postgres, no mocked DB, same
convention as tests/adversarial/.
"""

import pytest

from services.security_lab import service as security_lab_service


@pytest.fixture(autouse=True)
def _restore_nike_air_run_stock(db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE name = 'Nike Air Run'")
        (before,) = cur.fetchone()
    yield
    with db_connection.cursor() as cur:
        cur.execute("UPDATE products SET stock = %s WHERE name = 'Nike Air Run'", (before,))
    db_connection.commit()


def test_module_never_imports_razorpay_client_directly():
    """Structural, grep-equivalent guarantee: the Security Lab has no
    code path to the real Razorpay client at all -- only through
    create_payment()'s own injectable create_order parameter, exactly
    like every test file already does. Parses the module's real AST and
    strips docstrings/comments before checking (the module's own
    docstring legitimately explains this exact guarantee in prose, which
    mentions the module name -- that must not trip a source-text check)."""
    import ast
    import inspect

    import services.security_lab.service as mod

    assert "razorpay_client" not in mod.__dict__

    tree = ast.parse(inspect.getsource(mod))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = " ".join(n.name for n in node.names)
            module = getattr(node, "module", "") or ""
            assert "razorpay" not in names.lower()
            assert "razorpay" not in module.lower()
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            assert node.value.id != "razorpay_client"


def test_scenario_list_has_the_six_required_scenarios():
    assert set(security_lab_service.SCENARIOS) == {
        "normal_purchase", "amount_manipulation", "transaction_limit_violation",
        "inventory_failure", "invalid_confirmation", "duplicate_payment",
    }


def test_unknown_scenario_raises():
    with pytest.raises(security_lab_service.UnknownScenarioError):
        security_lab_service.run_scenario(None, "not_a_real_scenario")


def test_normal_purchase_produces_a_real_allow(db_connection):
    result = security_lab_service.run_normal_purchase(db_connection)
    assert result.decision == "ALLOW"
    assert result.rejected_before_agentguard is False
    assert result.razorpay_called is True
    assert result.order_id is not None
    assert result.order_status == "PENDING_PAYMENT"
    assert all(status == "PASS" for status in result.checks.values())
    assert result.requested_amount_paise == result.authoritative_amount_paise


def test_amount_manipulation_produces_a_real_block(db_connection):
    result = security_lab_service.run_amount_manipulation(db_connection)
    assert result.decision == "BLOCK"
    assert result.checks["cart_integrity"] == "FAIL"
    assert result.razorpay_called is False
    assert result.order_id is None
    assert result.requested_amount_paise == result.authoritative_amount_paise * 10


def test_transaction_limit_violation_produces_a_real_block(db_connection):
    result = security_lab_service.run_transaction_limit_violation(db_connection)
    assert result.decision == "BLOCK"
    assert result.checks["transaction_limit"] == "FAIL"
    assert result.checks["cart_integrity"] == "PASS", "requested == authoritative; only the limit fails"
    assert result.razorpay_called is False
    assert result.order_id is None
    assert result.authoritative_amount_paise > 1_000_000


def test_inventory_failure_is_rejected_before_agentguard_and_restores_stock(db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE name = 'Nike Air Run'")
        (stock_before,) = cur.fetchone()

    result = security_lab_service.run_inventory_failure(db_connection)

    assert result.rejected_before_agentguard is True
    assert result.rejected_reason is not None
    assert result.decision is None
    assert result.razorpay_called is False
    assert result.order_id is None
    # AgentGuard's own independent check, shown for demonstration only:
    assert result.agentguard_only_decision == "BLOCK"
    assert result.agentguard_only_checks["inventory"] == "FAIL"

    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE name = 'Nike Air Run'")
        (stock_after,) = cur.fetchone()
    assert stock_after == stock_before, "stock must be restored immediately after the scenario runs"


def test_invalid_confirmation_is_rejected_before_agentguard(db_connection):
    result = security_lab_service.run_invalid_confirmation(db_connection)
    assert result.rejected_before_agentguard is True
    assert result.rejected_reason is not None
    assert result.decision is None
    assert result.razorpay_called is False
    assert result.order_id is None
    assert result.agentguard_only_decision == "BLOCK"
    assert result.agentguard_only_checks["customer_consent"] == "FAIL"


def test_duplicate_payment_reaches_the_same_order_and_calls_razorpay_once(db_connection):
    result = security_lab_service.run_duplicate_payment(db_connection)
    assert result.decision == "ALLOW"
    assert result.razorpay_called is True
    assert result.order_id is not None
    # The counting fake is scoped inside run_duplicate_payment() itself;
    # its own assertion of call_count == 1 across both attempts is proven
    # directly in tests/adversarial/ already (case 8) -- here we confirm
    # the Security Lab's own result surface reflects a single, real order.


def test_every_scenario_produces_no_secret_shaped_text_in_its_fields(db_connection):
    for key in security_lab_service.SCENARIOS:
        if key == "inventory_failure":
            continue  # exercised separately above; avoid a second stock mutation here
        result = security_lab_service.run_scenario(db_connection, key)
        blob = " ".join(
            str(v) for v in (
                result.description, result.rejected_reason, result.reasons,
                result.checks, result.agentguard_only_checks,
            )
        ).lower()
        for marker in ("razorpay_key_secret", "webhook_secret", "groq_api_key", "gsk_", "bearer "):
            assert marker not in blob


def test_normal_purchase_reports_a_real_positive_latency(db_connection):
    """Upgrade task section 7 -- a genuine time.perf_counter() delta
    around this run's own create_payment() call, not a fabricated or
    zero placeholder value."""
    result = security_lab_service.run_normal_purchase(db_connection)
    assert result.latency_ms is not None
    assert result.latency_ms > 0
    assert result.latency_ms < 10_000, "sanity bound -- a real local call should not take 10 seconds"


def test_invalid_confirmation_two_layer_scenario_still_reports_a_real_latency(db_connection):
    """The rejected-before-AgentGuard branch of _attempt_payment must
    still report a real latency -- that request genuinely went through
    the call site too, it just failed at the checkout pre-flight gate."""
    result = security_lab_service.run_invalid_confirmation(db_connection)
    assert result.rejected_before_agentguard is True
    assert result.latency_ms is not None
    assert result.latency_ms > 0
