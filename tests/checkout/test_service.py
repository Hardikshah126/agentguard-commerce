"""services/checkout/service.py -- confirmation creation and checkout
initiation. Real Postgres, no mocks, same convention as
tests/cart/test_service.py.
"""

import inspect
from datetime import datetime, timedelta, timezone

import pytest

from services.cart import service as cart_service
from services.checkout import service as checkout_service


# --- Structural: no amount/price/currency parameter exists at all --------

def test_create_confirmation_has_no_amount_price_or_currency_parameter():
    params = set(inspect.signature(checkout_service.create_confirmation).parameters)
    for forbidden in ("amount", "amount_paise", "approved_amount_paise", "price",
                       "price_paise", "currency", "total_paise"):
        assert forbidden not in params


def test_initiate_checkout_has_no_amount_price_or_currency_parameter():
    params = set(inspect.signature(checkout_service.initiate_checkout).parameters)
    for forbidden in ("amount", "amount_paise", "approved_amount_paise", "price",
                       "price_paise", "currency", "total_paise"):
        assert forbidden not in params


# --- Confirmation creation -------------------------------------------------

def test_create_confirmation_reads_authoritative_amount_and_version(db_connection, cart_with_item, session_id):
    confirmation = checkout_service.create_confirmation(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    assert confirmation["status"] == "ACTIVE"
    assert confirmation["cart_id"] == cart_with_item["id"]
    assert confirmation["cart_version"] == cart_with_item["version"]
    assert confirmation["approved_amount_paise"] == cart_with_item["total_paise"]
    assert isinstance(confirmation["approved_amount_paise"], int)
    assert confirmation["currency"] == cart_with_item["currency"]


def test_create_confirmation_rejects_wrong_session(db_connection, cart_with_item, other_session_id):
    """A session that does not own this cart must be rejected -- same
    CartOwnershipError the cart endpoints already enforce, reused here
    rather than re-invented (AD-09 applied to confirmations)."""
    with pytest.raises(cart_service.CartOwnershipError):
        checkout_service.create_confirmation(
            db_connection, cart_id=cart_with_item["id"], session_id=other_session_id,
        )


def test_create_confirmation_rejects_nonexistent_cart(db_connection, session_id):
    with pytest.raises(cart_service.CartNotFoundError):
        checkout_service.create_confirmation(
            db_connection, cart_id="00000000-0000-0000-0000-000000000000", session_id=session_id,
        )


def test_create_confirmation_rejects_empty_cart(db_connection, session_id):
    empty_cart = cart_service.create_cart(db_connection, session_id)
    with pytest.raises(checkout_service.CartEmptyError):
        checkout_service.create_confirmation(
            db_connection, cart_id=empty_cart["id"], session_id=session_id,
        )


def test_create_confirmation_supersedes_prior_active_confirmation(db_connection, cart_with_item, session_id):
    first = checkout_service.create_confirmation(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    second = checkout_service.create_confirmation(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    assert second["id"] != first["id"]

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT status FROM customer_confirmations WHERE id = %s", (first["id"],)
        )
        assert cur.fetchone()[0] == "SUPERSEDED"
        cur.execute(
            "SELECT status FROM customer_confirmations WHERE id = %s", (second["id"],)
        )
        assert cur.fetchone()[0] == "ACTIVE"


def test_create_confirmation_sets_a_15_minute_ttl(db_connection, cart_with_item, session_id):
    before = datetime.now(timezone.utc)
    confirmation = checkout_service.create_confirmation(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    expected = before + checkout_service.CONFIRMATION_TTL
    delta = abs((confirmation["expires_at"] - expected).total_seconds())
    assert delta < 5, "expires_at should be ~15 minutes from confirmation time"
    assert checkout_service.CONFIRMATION_TTL == timedelta(minutes=15)


# --- AD-05: cart mutation invalidates the confirmation --------------------

def test_cart_mutation_supersedes_active_confirmation(db_connection, cart_with_item, session_id, nike_air_run_id):
    confirmation = checkout_service.create_confirmation(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    assert confirmation["status"] == "ACTIVE"

    cart_service.add_item(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=1,
    )

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT status FROM customer_confirmations WHERE id = %s", (confirmation["id"],)
        )
        assert cur.fetchone()[0] == "SUPERSEDED"
    assert get_active(db_connection, cart_with_item["id"]) is None


def test_removing_a_cart_item_also_supersedes_active_confirmation(db_connection, cart_with_item, session_id):
    confirmation = checkout_service.create_confirmation(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    item_id = cart_with_item["items"][0]["item_id"]

    cart_service.remove_item(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id, item_id=item_id,
    )

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT status FROM customer_confirmations WHERE id = %s", (confirmation["id"],)
        )
        assert cur.fetchone()[0] == "SUPERSEDED"


def get_active(conn, cart_id):
    return checkout_service.get_active_confirmation(conn, cart_id)


# --- Checkout initiation: the full precondition gate -----------------------

def test_initiate_checkout_succeeds_when_everything_is_valid(db_connection, cart_with_item, session_id):
    confirmation = checkout_service.create_confirmation(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    ready = checkout_service.initiate_checkout(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    assert ready["ready"] is True
    assert ready["confirmation_id"] == confirmation["id"]
    assert ready["approved_amount_paise"] == cart_with_item["total_paise"]


def test_initiate_checkout_is_repeatable_and_does_not_consume_the_confirmation(db_connection, cart_with_item, session_id):
    """docs/data-model.md defines CONSUMED as "the order it authorized
    reached PAID" -- a state this Day 5 module never writes, since no
    order/payment flow exists yet. initiate_checkout is pure validation:
    calling it twice must succeed both times, and the confirmation must
    still read ACTIVE afterward (not silently transitioned by a "single
    use" rule that data-model.md doesn't specify)."""
    confirmation = checkout_service.create_confirmation(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    first = checkout_service.initiate_checkout(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    second = checkout_service.initiate_checkout(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    assert first == second

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT status FROM customer_confirmations WHERE id = %s", (confirmation["id"],)
        )
        assert cur.fetchone()[0] == "ACTIVE"


def test_initiate_checkout_without_any_confirmation_is_rejected(db_connection, cart_with_item, session_id):
    with pytest.raises(checkout_service.ConfirmationNotFoundError):
        checkout_service.initiate_checkout(
            db_connection, cart_id=cart_with_item["id"], session_id=session_id,
        )


def test_initiate_checkout_rejects_expired_confirmation(db_connection, cart_with_item, session_id):
    confirmation = checkout_service.create_confirmation(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    with db_connection.cursor() as cur:
        cur.execute(
            "UPDATE customer_confirmations SET expires_at = now() - interval '1 minute' "
            "WHERE id = %s",
            (confirmation["id"],),
        )
    db_connection.commit()

    with pytest.raises(checkout_service.ConfirmationExpiredError):
        checkout_service.initiate_checkout(
            db_connection, cart_id=cart_with_item["id"], session_id=session_id,
        )


def test_initiate_checkout_rejects_after_cart_mutation_invalidates_confirmation(
    db_connection, cart_with_item, session_id, nike_air_run_id,
):
    checkout_service.create_confirmation(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    cart_service.add_item(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=1,
    )
    with pytest.raises(checkout_service.ConfirmationNotFoundError):
        checkout_service.initiate_checkout(
            db_connection, cart_id=cart_with_item["id"], session_id=session_id,
        )


def test_initiate_checkout_rejects_stale_cart_version_even_if_still_active(
    db_connection, cart_with_item, session_id,
):
    """Defense in depth: simulates a cart_version that moved WITHOUT the
    confirmation being superseded (bypassing services/cart/service.py's
    normal _bump_version path, which always does both together) -- proves
    the explicit version-equality check in initiate_checkout is real code,
    not just a comment, independent of the supersede-on-mutation path
    tested above."""
    checkout_service.create_confirmation(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    with db_connection.cursor() as cur:
        cur.execute("UPDATE carts SET version = version + 1 WHERE id = %s", (cart_with_item["id"],))
    db_connection.commit()

    with pytest.raises(checkout_service.ConfirmationStaleError):
        checkout_service.initiate_checkout(
            db_connection, cart_id=cart_with_item["id"], session_id=session_id,
        )


def test_initiate_checkout_rejects_another_customers_cart(db_connection, cart_with_item, other_session_id):
    with pytest.raises(cart_service.CartOwnershipError):
        checkout_service.initiate_checkout(
            db_connection, cart_id=cart_with_item["id"], session_id=other_session_id,
        )


def test_initiate_checkout_rejects_amount_mismatch_from_a_live_price_change(
    db_connection, cart_with_item, session_id, nike_air_run_id,
):
    checkout_service.create_confirmation(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    with db_connection.cursor() as cur:
        cur.execute("SELECT price_paise FROM products WHERE id = %s", (nike_air_run_id,))
        (original_price,) = cur.fetchone()
        cur.execute(
            "UPDATE products SET price_paise = price_paise + 100000 WHERE id = %s",
            (nike_air_run_id,),
        )
    db_connection.commit()

    try:
        with pytest.raises(checkout_service.AmountMismatchError):
            checkout_service.initiate_checkout(
                db_connection, cart_id=cart_with_item["id"], session_id=session_id,
            )
    finally:
        with db_connection.cursor() as cur:
            cur.execute(
                "UPDATE products SET price_paise = %s WHERE id = %s",
                (original_price, nike_air_run_id),
            )
        db_connection.commit()


def test_initiate_checkout_revalidates_stock(db_connection, cart_with_item, session_id, nike_air_run_id):
    checkout_service.create_confirmation(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        (original_stock,) = cur.fetchone()
        cur.execute("UPDATE products SET stock = 0 WHERE id = %s", (nike_air_run_id,))
    db_connection.commit()

    try:
        with pytest.raises(checkout_service.StockUnavailableError):
            checkout_service.initiate_checkout(
                db_connection, cart_id=cart_with_item["id"], session_id=session_id,
            )
    finally:
        with db_connection.cursor() as cur:
            cur.execute("UPDATE products SET stock = %s WHERE id = %s", (original_stock, nike_air_run_id))
        db_connection.commit()


def test_initiate_checkout_never_creates_an_order_or_calls_razorpay(db_connection, cart_with_item, session_id):
    """No orders table exists yet (Day 5 explicitly does not build it) --
    this just confirms initiate_checkout has no side effect on carts/
    confirmations beyond what create_confirmation itself already wrote."""
    checkout_service.create_confirmation(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )
    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM customer_confirmations WHERE cart_id = %s", (cart_with_item["id"],))
        before = cur.fetchone()[0]

    checkout_service.initiate_checkout(
        db_connection, cart_id=cart_with_item["id"], session_id=session_id,
    )

    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM customer_confirmations WHERE cart_id = %s", (cart_with_item["id"],))
        after = cur.fetchone()[0]
    assert before == after


# --- Security / architecture boundary -------------------------------------

def test_module_has_no_code_path_to_razorpay_or_agentguard():
    """Grep-based, same convention as tests/agent/test_tools.py's
    equivalent check: only concrete code patterns are forbidden. Prose
    mentioning "Razorpay"/"guard_decisions"/"AgentGuard" to explain the
    boundary (as this module's own docstring does) is fine and expected --
    an actual import or credential reference is not."""
    import pathlib

    forbidden_code_patterns = [
        "import razorpay",
        "from services.payments",
        "from services import payments",
        "from services.agentguard",
        "from services import agentguard",
        "razorpay_key_secret",
        "RAZORPAY_KEY_SECRET",
        "razorpay.Client",
    ]

    target_dir = pathlib.Path(__file__).resolve().parents[2] / "services" / "checkout"
    for path in target_dir.glob("*.py"):
        content = path.read_text(encoding="utf-8")
        for pattern in forbidden_code_patterns:
            assert pattern not in content, f"{path} contains forbidden pattern: {pattern}"
