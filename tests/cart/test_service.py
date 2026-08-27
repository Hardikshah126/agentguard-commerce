"""services/cart/service.py tests -- real DB, no mocks.

Every price/stock assertion here is checked against a DB query done
independently in the test itself, not just trusted from the service's own
return value -- the same "verify against ground truth" discipline as
tests/api/test_catalog.py.
"""

import inspect

import pytest

from services.cart import service as cart_service


# --- Structural safety: no price/total/currency parameter exists at all --

@pytest.mark.parametrize("fn", [cart_service.add_item, cart_service.remove_item, cart_service.create_cart])
def test_service_functions_have_no_price_total_or_currency_parameter(fn):
    params = set(inspect.signature(fn).parameters.keys())
    assert not params & {"price", "price_paise", "total", "total_paise", "currency", "unit_price_paise"}


# --- create_cart -----------------------------------------------------------

def test_create_cart_creates_an_empty_active_cart(db_connection, session_id):
    cart = cart_service.create_cart(db_connection, session_id)
    assert cart["status"] == "ACTIVE"
    assert cart["version"] == 0
    assert cart["items"] == []
    assert cart["subtotal_paise"] == 0
    assert cart["total_paise"] == 0
    assert cart["currency"] == "INR"


def test_create_cart_is_get_or_create_not_create_always(db_connection, session_id):
    cart1 = cart_service.create_cart(db_connection, session_id)
    cart2 = cart_service.create_cart(db_connection, session_id)
    assert cart1["id"] == cart2["id"]

    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM carts WHERE session_id = %s", (session_id,))
        (count,) = cur.fetchone()
    assert count == 1


def test_get_active_cart_returns_none_when_no_cart_exists(db_connection, session_id):
    assert cart_service.get_active_cart(db_connection, session_id) is None


def test_get_active_cart_does_not_create_one(db_connection, session_id):
    cart_service.get_active_cart(db_connection, session_id)
    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM carts WHERE session_id = %s", (session_id,))
        (count,) = cur.fetchone()
    assert count == 0


# --- add_item: deterministic pricing, paise, quantity ----------------------

def test_add_item_resolves_price_from_database_not_from_caller(db_connection, session_id, nike_air_run_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT price_paise FROM products WHERE id = %s", (nike_air_run_id,))
        (real_price,) = cur.fetchone()

    cart = cart_service.create_cart(db_connection, session_id)
    updated = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, variant=None, quantity=1,
    )

    item = updated["items"][0]
    assert item["unit_price_paise"] == real_price == 449_900
    assert isinstance(item["unit_price_paise"], int)
    assert item["line_total_paise"] == real_price * 1


def test_add_item_default_quantity_is_one(db_connection, session_id, nike_air_run_id):
    cart = cart_service.create_cart(db_connection, session_id)
    updated = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, variant=None, quantity=None,
    )
    assert updated["items"][0]["quantity"] == 1


def test_add_item_calculates_line_total_deterministically(db_connection, session_id, nike_air_run_id):
    cart = cart_service.create_cart(db_connection, session_id)
    updated = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, variant=None, quantity=3,
    )
    item = updated["items"][0]
    assert item["line_total_paise"] == item["unit_price_paise"] * 3 == 449_900 * 3
    assert updated["subtotal_paise"] == 449_900 * 3
    assert updated["total_paise"] == 449_900 * 3


def test_add_item_twice_merges_quantity_not_duplicate_rows(db_connection, session_id, nike_air_run_id):
    cart = cart_service.create_cart(db_connection, session_id)
    cart_service.add_item(db_connection, cart_id=cart["id"], session_id=session_id,
                           product_id=nike_air_run_id, variant=None, quantity=2)
    updated = cart_service.add_item(db_connection, cart_id=cart["id"], session_id=session_id,
                                     product_id=nike_air_run_id, variant=None, quantity=1)

    assert len(updated["items"]) == 1
    assert updated["items"][0]["quantity"] == 3


def test_add_item_rejects_zero_quantity(db_connection, session_id, nike_air_run_id):
    cart = cart_service.create_cart(db_connection, session_id)
    with pytest.raises(cart_service.InvalidQuantityError):
        cart_service.add_item(db_connection, cart_id=cart["id"], session_id=session_id,
                               product_id=nike_air_run_id, variant=None, quantity=0)


def test_add_item_rejects_negative_quantity(db_connection, session_id, nike_air_run_id):
    cart = cart_service.create_cart(db_connection, session_id)
    with pytest.raises(cart_service.InvalidQuantityError):
        cart_service.add_item(db_connection, cart_id=cart["id"], session_id=session_id,
                               product_id=nike_air_run_id, variant=None, quantity=-1)


def test_add_item_rejects_nonexistent_product(db_connection, session_id):
    cart = cart_service.create_cart(db_connection, session_id)
    with pytest.raises(cart_service.ProductUnavailableError):
        cart_service.add_item(
            db_connection, cart_id=cart["id"], session_id=session_id,
            product_id="00000000-0000-0000-0000-000000000000", variant=None, quantity=1,
        )


def test_add_item_rejects_inactive_product(db_connection, session_id):
    with db_connection.cursor() as cur:
        cur.execute(
            """
            INSERT INTO products (merchant_id, name, brand, category,
                                   price_paise, stock, active)
            SELECT merchant_id, 'Temp Inactive Cart Test', 'TestBrand',
                   'test_category', 10000, 5, false
            FROM products LIMIT 1
            RETURNING id
            """
        )
        temp_id = cur.fetchone()[0]
    db_connection.commit()

    cart = cart_service.create_cart(db_connection, session_id)
    try:
        with pytest.raises(cart_service.ProductUnavailableError):
            cart_service.add_item(db_connection, cart_id=cart["id"], session_id=session_id,
                                   product_id=str(temp_id), variant=None, quantity=1)
    finally:
        with db_connection.cursor() as cur:
            cur.execute("DELETE FROM products WHERE id = %s", (temp_id,))
        db_connection.commit()


def test_add_item_rejects_quantity_exceeding_stock(db_connection, session_id, nike_air_run_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        (stock,) = cur.fetchone()

    cart = cart_service.create_cart(db_connection, session_id)
    with pytest.raises(cart_service.InsufficientStockError):
        cart_service.add_item(db_connection, cart_id=cart["id"], session_id=session_id,
                               product_id=nike_air_run_id, variant=None, quantity=stock + 1)


def test_add_item_does_not_modify_product_price_or_stock(db_connection, session_id, nike_air_run_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT price_paise, stock FROM products WHERE id = %s", (nike_air_run_id,))
        before = cur.fetchone()

    cart = cart_service.create_cart(db_connection, session_id)
    cart_service.add_item(db_connection, cart_id=cart["id"], session_id=session_id,
                           product_id=nike_air_run_id, variant=None, quantity=2)

    with db_connection.cursor() as cur:
        cur.execute("SELECT price_paise, stock FROM products WHERE id = %s", (nike_air_run_id,))
        after = cur.fetchone()
    assert before == after  # adding to a cart never touches the catalog row


# --- cart.version increments (AD-05) ---------------------------------------

def test_cart_version_increments_on_add(db_connection, session_id, nike_air_run_id):
    cart = cart_service.create_cart(db_connection, session_id)
    assert cart["version"] == 0
    updated = cart_service.add_item(db_connection, cart_id=cart["id"], session_id=session_id,
                                     product_id=nike_air_run_id, variant=None, quantity=1)
    assert updated["version"] == 1


def test_cart_version_increments_on_every_mutation_unconditionally(
    db_connection, session_id, nike_air_run_id, performance_socks_id,
):
    """AD-05: not conditional on the size or nature of the edit -- every
    single cart_items write bumps the version, full stop. This is the
    mechanism that will make customer_confirmations invalidation trivial
    once that table exists (Day 5); nothing to invalidate today, but the
    version bump itself must already be unconditional."""
    cart = cart_service.create_cart(db_connection, session_id)
    v0 = cart["version"]

    c1 = cart_service.add_item(db_connection, cart_id=cart["id"], session_id=session_id,
                                product_id=nike_air_run_id, variant=None, quantity=1)
    assert c1["version"] == v0 + 1

    c2 = cart_service.add_item(db_connection, cart_id=cart["id"], session_id=session_id,
                                product_id=performance_socks_id, variant=None, quantity=1)
    assert c2["version"] == v0 + 2

    item_id = c2["items"][0]["item_id"]
    c3 = cart_service.remove_item(db_connection, cart_id=cart["id"], session_id=session_id,
                                   item_id=item_id)
    assert c3["version"] == v0 + 3


# --- remove_item -------------------------------------------------------

def test_remove_item_removes_and_recomputes_total(db_connection, session_id, nike_air_run_id, performance_socks_id):
    cart = cart_service.create_cart(db_connection, session_id)
    cart_service.add_item(db_connection, cart_id=cart["id"], session_id=session_id,
                           product_id=nike_air_run_id, variant=None, quantity=1)
    with_socks = cart_service.add_item(db_connection, cart_id=cart["id"], session_id=session_id,
                                        product_id=performance_socks_id, variant=None, quantity=1)
    nike_item_id = next(i["item_id"] for i in with_socks["items"] if i["product_id"] == nike_air_run_id)

    updated = cart_service.remove_item(db_connection, cart_id=cart["id"], session_id=session_id,
                                        item_id=nike_item_id)

    assert len(updated["items"]) == 1
    assert updated["items"][0]["product_id"] == performance_socks_id
    assert updated["total_paise"] == 59_900


def test_remove_item_rejects_nonexistent_item(db_connection, session_id):
    cart = cart_service.create_cart(db_connection, session_id)
    with pytest.raises(cart_service.CartItemNotFoundError):
        cart_service.remove_item(db_connection, cart_id=cart["id"], session_id=session_id,
                                  item_id="00000000-0000-0000-0000-000000000000")


# --- ownership ---------------------------------------------------------

def test_get_cart_rejects_wrong_session(db_connection, session_id, other_session_id):
    cart = cart_service.create_cart(db_connection, session_id)
    with pytest.raises(cart_service.CartOwnershipError):
        cart_service.get_cart(db_connection, cart["id"], other_session_id)


def test_add_item_rejects_wrong_session(db_connection, session_id, other_session_id, nike_air_run_id):
    cart = cart_service.create_cart(db_connection, session_id)
    with pytest.raises(cart_service.CartOwnershipError):
        cart_service.add_item(db_connection, cart_id=cart["id"], session_id=other_session_id,
                               product_id=nike_air_run_id, variant=None, quantity=1)


def test_remove_item_rejects_wrong_session(db_connection, session_id, other_session_id, nike_air_run_id):
    cart = cart_service.create_cart(db_connection, session_id)
    updated = cart_service.add_item(db_connection, cart_id=cart["id"], session_id=session_id,
                                     product_id=nike_air_run_id, variant=None, quantity=1)
    item_id = updated["items"][0]["item_id"]
    with pytest.raises(cart_service.CartOwnershipError):
        cart_service.remove_item(db_connection, cart_id=cart["id"], session_id=other_session_id,
                                  item_id=item_id)


def test_get_cart_rejects_nonexistent_cart(db_connection, session_id):
    with pytest.raises(cart_service.CartNotFoundError):
        cart_service.get_cart(db_connection, "00000000-0000-0000-0000-000000000000", session_id)


# --- calculate_total: pure function -----------------------------------

def test_calculate_total_sums_line_totals():
    items = [{"line_total_paise": 449_900}, {"line_total_paise": 59_900}]
    totals = cart_service.calculate_total(items)
    assert totals == {
        "subtotal_paise": 509_800,
        "discount_paise": 0,
        "tax_paise": 0,
        "total_paise": 509_800,
    }


def test_calculate_total_of_empty_cart_is_zero():
    assert cart_service.calculate_total([]) == {
        "subtotal_paise": 0, "discount_paise": 0, "tax_paise": 0, "total_paise": 0,
    }


# --- Day 7 regression: LOCKED cart mutation protection (Day 6 behavior,
# added when carts.status first became meaningfully reachable) ---------

def test_add_item_rejects_a_locked_cart(db_connection, session_id, nike_air_run_id):
    cart = cart_service.create_cart(db_connection, session_id)
    cart = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=1,
    )
    version_before = cart["version"]
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        stock_before = cur.fetchone()[0]
        cur.execute("UPDATE carts SET status = 'LOCKED' WHERE id = %s", (cart["id"],))
    db_connection.commit()

    with pytest.raises(cart_service.CartNotMutableError):
        cart_service.add_item(
            db_connection, cart_id=cart["id"], session_id=session_id,
            product_id=nike_air_run_id, quantity=1,
        )

    with db_connection.cursor() as cur:
        cur.execute("SELECT version FROM carts WHERE id = %s", (cart["id"],))
        (version_after,) = cur.fetchone()
        cur.execute("SELECT count(*) FROM cart_items WHERE cart_id = %s", (cart["id"],))
        (item_count,) = cur.fetchone()
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        (stock_after,) = cur.fetchone()
    assert version_after == version_before, "a rejected mutation must not bump cart.version"
    assert item_count == 1, "cart contents must be unchanged"
    assert stock_after == stock_before, "stock must be unaffected by a rejected mutation"


def test_remove_item_rejects_a_locked_cart(db_connection, session_id, nike_air_run_id):
    cart = cart_service.create_cart(db_connection, session_id)
    cart = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=1,
    )
    item_id = cart["items"][0]["item_id"]
    version_before = cart["version"]
    with db_connection.cursor() as cur:
        cur.execute("UPDATE carts SET status = 'LOCKED' WHERE id = %s", (cart["id"],))
    db_connection.commit()

    with pytest.raises(cart_service.CartNotMutableError):
        cart_service.remove_item(
            db_connection, cart_id=cart["id"], session_id=session_id, item_id=item_id,
        )

    with db_connection.cursor() as cur:
        cur.execute("SELECT version FROM carts WHERE id = %s", (cart["id"],))
        (version_after,) = cur.fetchone()
        cur.execute("SELECT count(*) FROM cart_items WHERE cart_id = %s", (cart["id"],))
        (item_count,) = cur.fetchone()
    assert version_after == version_before
    assert item_count == 1, "the item must not have been removed"


def test_get_cart_still_works_on_a_locked_cart(db_connection, session_id, nike_air_run_id):
    """LOCKED blocks mutation, not viewing -- a customer can still see a
    cart with a payment in flight."""
    cart = cart_service.create_cart(db_connection, session_id)
    cart = cart_service.add_item(
        db_connection, cart_id=cart["id"], session_id=session_id,
        product_id=nike_air_run_id, quantity=1,
    )
    with db_connection.cursor() as cur:
        cur.execute("UPDATE carts SET status = 'LOCKED' WHERE id = %s", (cart["id"],))
    db_connection.commit()

    read_back = cart_service.get_cart(db_connection, cart["id"], session_id)
    assert read_back["status"] == "LOCKED"
    assert len(read_back["items"]) == 1
