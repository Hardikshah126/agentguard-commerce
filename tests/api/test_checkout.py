"""Checkout API endpoint tests -- POST /checkout/{cart_id}/confirm,
POST /checkout/{cart_id}/initiate.

Real HTTP through the real FastAPI app, real database, same convention as
tests/api/test_cart.py.
"""

import pytest

from services.session.service import create_session


@pytest.fixture
def auth_headers(db_connection):
    raw_token, context = create_session(db_connection)
    yield {"Authorization": f"Bearer {raw_token}"}
    with db_connection.cursor() as cur:
        cur.execute(
            "DELETE FROM customer_confirmations WHERE cart_id IN "
            "(SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute(
            "DELETE FROM cart_items WHERE cart_id IN "
            "(SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute("DELETE FROM carts WHERE session_id = %s", (context.id,))
        cur.execute("DELETE FROM sessions WHERE id = %s", (context.id,))
        cur.execute("DELETE FROM customers WHERE id = %s", (context.customer_id,))
    db_connection.commit()


@pytest.fixture
def nike_air_run_id(db_connection) -> str:
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        return str(cur.fetchone()[0])


def _make_cart_with_item(client, auth_headers, nike_air_run_id, quantity=2):
    cart_id = client.post("/cart", headers=auth_headers).json()["id"]
    added = client.post(
        f"/cart/{cart_id}/items", headers=auth_headers,
        json={"product_id": nike_air_run_id, "quantity": quantity},
    ).json()
    return cart_id, added


# --- auth gate --------------------------------------------------------

def test_checkout_endpoints_reject_missing_token(client):
    fake_cart = "00000000-0000-0000-0000-000000000000"
    assert client.post(f"/checkout/{fake_cart}/confirm").status_code == 401
    assert client.post(f"/checkout/{fake_cart}/initiate").status_code == 401


def test_checkout_endpoints_reject_garbage_token(client):
    headers = {"Authorization": "Bearer not-a-real-token"}
    fake_cart = "00000000-0000-0000-0000-000000000000"
    assert client.post(f"/checkout/{fake_cart}/confirm", headers=headers).status_code == 401


# --- confirm: happy path + authoritative amount ----------------------------

def test_confirm_returns_authoritative_amount_and_version(client, auth_headers, nike_air_run_id):
    cart_id, cart = _make_cart_with_item(client, auth_headers, nike_air_run_id, quantity=2)

    response = client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ACTIVE"
    assert body["cart_id"] == cart_id
    assert body["cart_version"] == cart["version"]
    assert body["approved_amount_paise"] == cart["total_paise"] == 899_800


def test_confirm_response_schema_has_no_client_settable_amount_field():
    from apps.api.schemas.checkout import ConfirmationOut

    # ConfirmationOut is a response model, not a request model -- there is
    # no POST body schema for /confirm at all (see apps/api/routes/checkout.py's
    # docstring), so the only thing to check here is that the response
    # itself carries the server-computed amount, not an echo of anything
    # a client sent (there is nothing a client could have sent).
    assert "approved_amount_paise" in ConfirmationOut.model_fields


def test_confirm_ignores_any_body_a_client_sends(client, auth_headers, nike_air_run_id):
    """The endpoint takes no request body at all -- POSTing one (as an
    attacker might, hoping an amount field gets picked up) must have zero
    effect; the confirmed amount is still the real cart total."""
    cart_id, cart = _make_cart_with_item(client, auth_headers, nike_air_run_id, quantity=1)

    response = client.post(
        f"/checkout/{cart_id}/confirm", headers=auth_headers,
        json={"approved_amount_paise": 1, "total_paise": 1, "cart_version": 999},
    )
    assert response.status_code == 200
    assert response.json()["approved_amount_paise"] == cart["total_paise"] == 449_900


def test_confirm_rejects_empty_cart(client, auth_headers):
    cart_id = client.post("/cart", headers=auth_headers).json()["id"]
    response = client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers)
    assert response.status_code == 422


def test_confirm_rejects_wrong_session(client, auth_headers, nike_air_run_id, db_connection):
    cart_id, _ = _make_cart_with_item(client, auth_headers, nike_air_run_id)

    other_raw_token, other_context = create_session(db_connection)
    try:
        other_headers = {"Authorization": f"Bearer {other_raw_token}"}
        response = client.post(f"/checkout/{cart_id}/confirm", headers=other_headers)
        assert response.status_code == 403
    finally:
        with db_connection.cursor() as cur:
            cur.execute("DELETE FROM sessions WHERE id = %s", (other_context.id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (other_context.customer_id,))
        db_connection.commit()


# --- initiate: the full precondition gate -----------------------------

def test_initiate_without_confirmation_returns_404(client, auth_headers, nike_air_run_id):
    cart_id, _ = _make_cart_with_item(client, auth_headers, nike_air_run_id)
    response = client.post(f"/checkout/{cart_id}/initiate", headers=auth_headers)
    assert response.status_code == 404


def test_initiate_after_confirm_succeeds(client, auth_headers, nike_air_run_id):
    cart_id, cart = _make_cart_with_item(client, auth_headers, nike_air_run_id)
    confirmed = client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers).json()

    response = client.post(f"/checkout/{cart_id}/initiate", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is True
    assert body["confirmation_id"] == confirmed["id"]
    assert body["approved_amount_paise"] == cart["total_paise"]


def test_initiate_with_stale_cart_version_after_mutation_returns_404(
    client, auth_headers, nike_air_run_id,
):
    cart_id, _ = _make_cart_with_item(client, auth_headers, nike_air_run_id)
    client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers)

    # Any cart mutation (AD-05) supersedes the confirmation -> no ACTIVE
    # confirmation left -> 404, not a payment attempt.
    client.post(
        f"/cart/{cart_id}/items", headers=auth_headers,
        json={"product_id": nike_air_run_id, "quantity": 1},
    )

    response = client.post(f"/checkout/{cart_id}/initiate", headers=auth_headers)
    assert response.status_code == 404


def test_initiate_rejects_another_customers_cart(client, auth_headers, nike_air_run_id, db_connection):
    cart_id, _ = _make_cart_with_item(client, auth_headers, nike_air_run_id)
    client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers)

    other_raw_token, other_context = create_session(db_connection)
    try:
        other_headers = {"Authorization": f"Bearer {other_raw_token}"}
        response = client.post(f"/checkout/{cart_id}/initiate", headers=other_headers)
        assert response.status_code == 403
    finally:
        with db_connection.cursor() as cur:
            cur.execute("DELETE FROM sessions WHERE id = %s", (other_context.id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (other_context.customer_id,))
        db_connection.commit()


def test_initiate_rejects_expired_confirmation(client, auth_headers, nike_air_run_id, db_connection):
    cart_id, _ = _make_cart_with_item(client, auth_headers, nike_air_run_id)
    confirmed = client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers).json()

    with db_connection.cursor() as cur:
        cur.execute(
            "UPDATE customer_confirmations SET expires_at = now() - interval '1 minute' "
            "WHERE id = %s",
            (confirmed["id"],),
        )
    db_connection.commit()

    response = client.post(f"/checkout/{cart_id}/initiate", headers=auth_headers)
    assert response.status_code == 409


def test_initiate_rejects_amount_mismatch(client, auth_headers, nike_air_run_id, db_connection):
    cart_id, _ = _make_cart_with_item(client, auth_headers, nike_air_run_id)
    client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers)

    with db_connection.cursor() as cur:
        cur.execute("SELECT price_paise FROM products WHERE id = %s", (nike_air_run_id,))
        (original_price,) = cur.fetchone()
        cur.execute(
            "UPDATE products SET price_paise = price_paise + 50000 WHERE id = %s",
            (nike_air_run_id,),
        )
    db_connection.commit()

    try:
        response = client.post(f"/checkout/{cart_id}/initiate", headers=auth_headers)
        assert response.status_code == 409
    finally:
        with db_connection.cursor() as cur:
            cur.execute(
                "UPDATE products SET price_paise = %s WHERE id = %s",
                (original_price, nike_air_run_id),
            )
        db_connection.commit()


def test_initiate_revalidates_stock(client, auth_headers, nike_air_run_id, db_connection):
    cart_id, _ = _make_cart_with_item(client, auth_headers, nike_air_run_id)
    client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers)

    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        (original_stock,) = cur.fetchone()
        cur.execute("UPDATE products SET stock = 0 WHERE id = %s", (nike_air_run_id,))
    db_connection.commit()

    try:
        response = client.post(f"/checkout/{cart_id}/initiate", headers=auth_headers)
        assert response.status_code == 409
    finally:
        with db_connection.cursor() as cur:
            cur.execute("UPDATE products SET stock = %s WHERE id = %s", (original_stock, nike_air_run_id))
        db_connection.commit()


# --- no Razorpay call, no order/payment side effect ------------------------

def test_no_razorpay_related_response_field_ever_appears(client, auth_headers, nike_air_run_id):
    cart_id, _ = _make_cart_with_item(client, auth_headers, nike_air_run_id)
    confirm_body = client.post(f"/checkout/{cart_id}/confirm", headers=auth_headers).json()
    initiate_body = client.post(f"/checkout/{cart_id}/initiate", headers=auth_headers).json()

    for body in (confirm_body, initiate_body):
        for forbidden_key in ("razorpay_order_id", "razorpay_key_id", "razorpay_payment_id", "order_id"):
            assert forbidden_key not in body
