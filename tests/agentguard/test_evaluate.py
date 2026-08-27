"""services/agentguard/evaluate.py -- deterministic checks, idempotency,
and the exact failure-demo behavior from docs/payment-flow.md section 2.
Real Postgres, no mocks, same convention as tests/checkout/test_service.py.
"""

import inspect

import pytest

from services.agentguard import evaluate as agentguard
from services.checkout import service as checkout_service

CHECK_NAMES = {
    "agent_permission", "customer_consent", "cart_integrity",
    "inventory", "transaction_limit", "idempotency",
}


# --- Structural: no authoritative amount can ever be supplied ------------

def test_evaluate_has_no_way_to_supply_an_authoritative_amount():
    params = set(inspect.signature(agentguard.evaluate).parameters)
    for forbidden in (
        "authoritative_amount_paise", "amount_paise", "approved_amount_paise",
        "price_paise", "cart_total_paise",
    ):
        assert forbidden not in params
    # requested_amount_paise is the one, deliberate, untrusted exception
    # (AD-03) -- present, but never treated as authoritative (proven below).
    assert "requested_amount_paise" in params


def test_agentguard_module_has_no_code_path_to_razorpay_or_payments():
    import pathlib

    forbidden_patterns = [
        "import razorpay", "razorpay_key_secret", "RAZORPAY_KEY_SECRET",
        "razorpay.Client", "from services.payments", "from services import payments",
    ]
    target_dir = pathlib.Path(__file__).resolve().parents[2] / "services" / "agentguard"
    for path in target_dir.glob("*.py"):
        content = path.read_text(encoding="utf-8")
        for pattern in forbidden_patterns:
            assert pattern not in content, f"{path} contains forbidden pattern: {pattern}"


# --- All six checks always present, regardless of outcome ------------------

def test_all_six_checks_always_present_on_allow(db_connection, confirmed_cart, session_id):
    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"],
    )
    assert decision.decision == "ALLOW"
    assert set(decision.checks) == CHECK_NAMES
    assert all(v == "PASS" for v in decision.checks.values())


def test_all_six_checks_always_present_on_block(db_connection, session_id):
    # No confirmation at all -- customer_consent must FAIL, but every
    # OTHER check must still be independently evaluated and recorded.
    from services.cart import service as cart_service

    empty_cart = cart_service.create_cart(db_connection, session_id)
    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=empty_cart["id"],
        requested_amount_paise=100,
    )
    assert decision.decision == "BLOCK"
    assert set(decision.checks) == CHECK_NAMES
    assert decision.checks["customer_consent"] == "FAIL"


# --- agent_permission ------------------------------------------------------

def test_active_agent_passes_agent_permission(db_connection, confirmed_cart, session_id):
    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"],
    )
    assert decision.checks["agent_permission"] == "PASS"


def test_inactive_agent_blocks(db_connection, confirmed_cart, session_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM agents WHERE status = 'active' LIMIT 1")
        (agent_id,) = cur.fetchone()
        cur.execute("UPDATE agents SET status = 'disabled' WHERE id = %s", (agent_id,))
    db_connection.commit()
    try:
        decision = agentguard.evaluate(
            db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
            requested_amount_paise=confirmed_cart["total_paise"],
        )
        assert decision.decision == "BLOCK"
        assert decision.checks["agent_permission"] == "FAIL"
    finally:
        with db_connection.cursor() as cur:
            cur.execute("UPDATE agents SET status = 'active' WHERE id = %s", (agent_id,))
        db_connection.commit()


# --- customer_consent -------------------------------------------------------

def test_valid_confirmation_passes_customer_consent(db_connection, confirmed_cart, session_id):
    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"],
    )
    assert decision.checks["customer_consent"] == "PASS"


def test_missing_confirmation_blocks(db_connection, session_id, nike_air_run_id):
    from services.cart import service as cart_service

    cart = cart_service.create_cart(db_connection, session_id)
    cart = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=1,
    )
    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=cart["id"],
        requested_amount_paise=cart["total_paise"],
    )
    assert decision.decision == "BLOCK"
    assert decision.checks["customer_consent"] == "FAIL"


def test_expired_confirmation_blocks(db_connection, confirmed_cart, session_id):
    confirmation = checkout_service.get_active_confirmation(db_connection, confirmed_cart["id"])
    with db_connection.cursor() as cur:
        cur.execute(
            "UPDATE customer_confirmations SET expires_at = now() - interval '1 minute' "
            "WHERE id = %s",
            (confirmation["id"],),
        )
    db_connection.commit()

    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"],
    )
    assert decision.decision == "BLOCK"
    assert decision.checks["customer_consent"] == "FAIL"


def test_stale_cart_version_blocks(db_connection, confirmed_cart, session_id):
    # Defense-in-depth scenario: cart_version moved without the
    # confirmation being superseded (bypassing the normal _bump_version
    # path) -- same simulated edge case as
    # tests/checkout/test_service.py::test_initiate_checkout_rejects_stale_cart_version_even_if_still_active.
    with db_connection.cursor() as cur:
        cur.execute("UPDATE carts SET version = version + 1 WHERE id = %s", (confirmed_cart["id"],))
    db_connection.commit()

    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"],
    )
    assert decision.decision == "BLOCK"
    assert decision.checks["customer_consent"] == "FAIL"


# --- cart_integrity ----------------------------------------------------

def test_correct_cart_amount_passes_cart_integrity(db_connection, confirmed_cart, session_id):
    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"],
    )
    assert decision.checks["cart_integrity"] == "PASS"


def test_manipulated_requested_amount_blocks_via_cart_integrity(db_connection, confirmed_cart, session_id):
    """The mandatory PRD failure demo, reproduced exactly: customer
    approved the real total; the AI/attacker requests 10x that. The cart
    itself is untouched -- consent still PASSes, only cart_integrity
    (which folds in the requested-vs-authoritative mismatch, per
    payment-flow.md section 2) fails."""
    wrong_amount = confirmed_cart["total_paise"] * 10
    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=wrong_amount,
    )
    assert decision.decision == "BLOCK"
    assert decision.checks["customer_consent"] == "PASS"
    assert decision.checks["cart_integrity"] == "FAIL"
    assert any("does not match" in r for r in decision.reasons)


def test_price_drift_since_confirmation_blocks_via_cart_integrity(
    db_connection, confirmed_cart, session_id, nike_air_run_id,
):
    with db_connection.cursor() as cur:
        cur.execute("SELECT price_paise FROM products WHERE id = %s", (nike_air_run_id,))
        (original_price,) = cur.fetchone()
        cur.execute(
            "UPDATE products SET price_paise = price_paise + 50000 WHERE id = %s",
            (nike_air_run_id,),
        )
    db_connection.commit()
    try:
        decision = agentguard.evaluate(
            db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
            requested_amount_paise=confirmed_cart["total_paise"],
        )
        assert decision.decision == "BLOCK"
        assert decision.checks["cart_integrity"] == "FAIL"
        assert any("drifted" in r for r in decision.reasons)
    finally:
        with db_connection.cursor() as cur:
            cur.execute(
                "UPDATE products SET price_paise = %s WHERE id = %s",
                (original_price, nike_air_run_id),
            )
        db_connection.commit()


# --- inventory ---------------------------------------------------------

def test_sufficient_stock_passes_inventory(db_connection, confirmed_cart, session_id):
    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"],
    )
    assert decision.checks["inventory"] == "PASS"


def test_insufficient_stock_blocks(db_connection, confirmed_cart, session_id, nike_air_run_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        (original_stock,) = cur.fetchone()
        cur.execute("UPDATE products SET stock = 0 WHERE id = %s", (nike_air_run_id,))
    db_connection.commit()
    try:
        decision = agentguard.evaluate(
            db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
            requested_amount_paise=confirmed_cart["total_paise"],
        )
        assert decision.decision == "BLOCK"
        assert decision.checks["inventory"] == "FAIL"
    finally:
        with db_connection.cursor() as cur:
            cur.execute("UPDATE products SET stock = %s WHERE id = %s", (original_stock, nike_air_run_id))
        db_connection.commit()


# --- transaction_limit ---------------------------------------------------

def test_amount_within_limit_passes_transaction_limit(db_connection, confirmed_cart, session_id):
    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"],
    )
    assert decision.checks["transaction_limit"] == "PASS"


def test_transaction_limit_exceeded_blocks(db_connection, confirmed_cart, session_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT max_autonomous_amount_paise FROM merchants LIMIT 1")
        (original_limit,) = cur.fetchone()
        cur.execute(
            "UPDATE merchants SET max_autonomous_amount_paise = %s",
            (confirmed_cart["total_paise"] - 1,),
        )
    db_connection.commit()
    try:
        decision = agentguard.evaluate(
            db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
            requested_amount_paise=confirmed_cart["total_paise"],
        )
        assert decision.decision == "BLOCK"
        assert decision.checks["transaction_limit"] == "FAIL"
    finally:
        with db_connection.cursor() as cur:
            cur.execute("UPDATE merchants SET max_autonomous_amount_paise = %s", (original_limit,))
        db_connection.commit()


def test_transaction_limit_uses_authoritative_amount_never_requested_amount(
    db_connection, confirmed_cart, session_id,
):
    """A requested_amount that alone would exceed the limit must NOT fail
    transaction_limit if the real (authoritative, confirmed) amount is
    within it -- payment-flow.md section 2's explicit warning. It should
    still BLOCK overall (via cart_integrity's mismatch detection), but for
    the right reason."""
    with db_connection.cursor() as cur:
        cur.execute("SELECT max_autonomous_amount_paise FROM merchants LIMIT 1")
        (limit,) = cur.fetchone()
    huge_requested_amount = limit * 100

    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=huge_requested_amount,
    )
    assert decision.decision == "BLOCK"
    assert decision.checks["transaction_limit"] == "PASS"  # authoritative amount is within limit
    assert decision.checks["cart_integrity"] == "FAIL"  # mismatch is what actually blocks
    assert any("informational" in r for r in decision.reasons)


# --- idempotency ---------------------------------------------------------

def test_first_attempt_gets_the_bare_key(db_connection, confirmed_cart, session_id):
    decision = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"],
    )
    assert decision.idempotency_key == f"checkout:{confirmed_cart['id']}:{confirmed_cart['version']}"
    assert decision.checks["idempotency"] == "PASS"


def test_duplicate_allow_returns_cached_decision_not_a_new_one(db_connection, confirmed_cart, session_id):
    first = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"],
    )
    second = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"],
    )
    assert second.id == first.id
    assert second.idempotency_key == first.idempotency_key

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM guard_decisions WHERE cart_id = %s", (confirmed_cart["id"],)
        )
        assert cur.fetchone()[0] == 1, "a duplicate ALLOW must never create a second row"


def test_block_then_retry_uses_attempt_seq_suffixed_key(db_connection, confirmed_cart, session_id):
    """attempt_seq = prior BLOCK attempts + 1 (exact spec) -- after
    exactly one prior BLOCK, the retry's key ends ":2", not ":1"."""
    blocked = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"] * 10,
    )
    assert blocked.decision == "BLOCK"
    assert blocked.idempotency_key == f"checkout:{confirmed_cart['id']}:{confirmed_cart['version']}"

    retried = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=confirmed_cart["total_paise"],
    )
    assert retried.decision == "ALLOW"
    assert retried.idempotency_key == (
        f"checkout:{confirmed_cart['id']}:{confirmed_cart['version']}:2"
    )
    assert retried.id != blocked.id


def test_repeated_blocks_increment_attempt_seq(db_connection, confirmed_cart, session_id):
    wrong_amount = confirmed_cart["total_paise"] * 10
    d1 = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=wrong_amount,
    )
    d2 = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=wrong_amount,
    )
    d3 = agentguard.evaluate(
        db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
        requested_amount_paise=wrong_amount,
    )
    assert d1.decision == d2.decision == d3.decision == "BLOCK"
    base = f"checkout:{confirmed_cart['id']}:{confirmed_cart['version']}"
    assert d1.idempotency_key == base
    assert d2.idempotency_key == f"{base}:2"
    assert d3.idempotency_key == f"{base}:3"
    assert len({d1.id, d2.id, d3.id}) == 3, "each BLOCK is its own recorded attempt"


def test_duplicate_requests_never_produce_two_allow_rows_for_the_same_key(
    db_connection, confirmed_cart, session_id,
):
    for _ in range(5):
        agentguard.evaluate(
            db_connection, session_id=session_id, cart_id=confirmed_cart["id"],
            requested_amount_paise=confirmed_cart["total_paise"],
        )
    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM guard_decisions WHERE cart_id = %s AND decision = 'ALLOW'",
            (confirmed_cart["id"],),
        )
        assert cur.fetchone()[0] == 1
