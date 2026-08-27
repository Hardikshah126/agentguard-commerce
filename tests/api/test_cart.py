"""Cart API endpoint tests -- POST /cart, GET /cart/{id},
POST /cart/{id}/items, DELETE /cart/{id}/items/{item_id}.

Real HTTP through the real FastAPI app (tests/api/conftest.py's `client`),
real database. services/session/service.py and services/cart/service.py
commit internally, so (unlike most of this project's DB tests) rows created
here are durable and must be cleaned up explicitly -- see the
`auth_headers` fixture.
"""

import pytest

from services.session.service import create_session


@pytest.fixture
def auth_headers(db_connection):
    raw_token, context = create_session(db_connection)
    yield {"Authorization": f"Bearer {raw_token}"}
    with db_connection.cursor() as cur:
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


# --- auth gate ------------------------------------------------------------

def test_cart_endpoints_reject_missing_token(client, nike_air_run_id):
    assert client.post("/cart").status_code == 401
    assert client.get("/cart/00000000-0000-0000-0000-000000000000").status_code == 401
    assert client.post(
        "/cart/00000000-0000-0000-0000-000000000000/items",
        json={"product_id": nike_air_run_id},
    ).status_code == 401
    assert client.delete(
        "/cart/00000000-0000-0000-0000-000000000000/items/"
        "00000000-0000-0000-0000-000000000000"
    ).status_code == 401


def test_cart_endpoints_reject_garbage_token(client):
    headers = {"Authorization": "Bearer not-a-real-token"}
    assert client.post("/cart", headers=headers).status_code == 401


# --- happy path -------------------------------------------------------

def test_create_cart_returns_empty_cart(client, auth_headers):
    response = client.post("/cart", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["items"] == []
    assert body["total_paise"] == 0


def test_add_item_then_get_cart_shows_it(client, auth_headers, nike_air_run_id):
    cart_id = client.post("/cart", headers=auth_headers).json()["id"]

    add_response = client.post(
        f"/cart/{cart_id}/items", headers=auth_headers,
        json={"product_id": nike_air_run_id, "quantity": 2},
    )
    assert add_response.status_code == 200
    added = add_response.json()
    assert added["items"][0]["quantity"] == 2
    assert added["items"][0]["unit_price_paise"] == 449_900
    assert added["total_paise"] == 899_800

    get_response = client.get(f"/cart/{cart_id}", headers=auth_headers)
    assert get_response.status_code == 200
    assert get_response.json() == added


def test_remove_item(client, auth_headers, nike_air_run_id):
    cart_id = client.post("/cart", headers=auth_headers).json()["id"]
    added = client.post(
        f"/cart/{cart_id}/items", headers=auth_headers, json={"product_id": nike_air_run_id},
    ).json()
    item_id = added["items"][0]["item_id"]

    response = client.delete(f"/cart/{cart_id}/items/{item_id}", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["items"] == []


# --- ownership: the literal requirement ------------------------------------

def test_wrong_session_accessing_another_carts_cart_returns_403(
    client, auth_headers, db_connection,
):
    cart_id = client.post("/cart", headers=auth_headers).json()["id"]

    other_raw_token, other_context = create_session(db_connection)
    try:
        other_headers = {"Authorization": f"Bearer {other_raw_token}"}
        response = client.get(f"/cart/{cart_id}", headers=other_headers)
        assert response.status_code == 403
    finally:
        with db_connection.cursor() as cur:
            cur.execute("DELETE FROM sessions WHERE id = %s", (other_context.id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (other_context.customer_id,))
        db_connection.commit()


def test_wrong_session_cannot_add_item_to_another_carts_cart(
    client, auth_headers, nike_air_run_id, db_connection,
):
    cart_id = client.post("/cart", headers=auth_headers).json()["id"]

    other_raw_token, other_context = create_session(db_connection)
    try:
        other_headers = {"Authorization": f"Bearer {other_raw_token}"}
        response = client.post(
            f"/cart/{cart_id}/items", headers=other_headers,
            json={"product_id": nike_air_run_id},
        )
        assert response.status_code == 403
    finally:
        with db_connection.cursor() as cur:
            cur.execute("DELETE FROM sessions WHERE id = %s", (other_context.id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (other_context.customer_id,))
        db_connection.commit()


# --- client cannot inject authoritative financial values -------------------

def test_client_cannot_inject_price_or_total_via_add_item(client, auth_headers, nike_air_run_id):
    cart_id = client.post("/cart", headers=auth_headers).json()["id"]
    response = client.post(
        f"/cart/{cart_id}/items",
        headers=auth_headers,
        json={
            "product_id": nike_air_run_id,
            "quantity": 1,
            "price_paise": 1,
            "unit_price_paise": 1,
            "total_paise": 1,
            "currency": "USD",
        },
    )
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["unit_price_paise"] == 449_900  # the real price, injected value ignored


def test_add_item_request_schema_has_no_price_field():
    from apps.api.schemas.cart import AddCartItemRequest

    assert set(AddCartItemRequest.model_fields.keys()) == {"product_id", "variant", "quantity"}


# --- validation --------------------------------------------------------

def test_invalid_quantity_returns_422(client, auth_headers, nike_air_run_id):
    cart_id = client.post("/cart", headers=auth_headers).json()["id"]
    response = client.post(
        f"/cart/{cart_id}/items", headers=auth_headers,
        json={"product_id": nike_air_run_id, "quantity": 0},
    )
    assert response.status_code == 422


def test_nonexistent_product_returns_404(client, auth_headers):
    cart_id = client.post("/cart", headers=auth_headers).json()["id"]
    response = client.post(
        f"/cart/{cart_id}/items", headers=auth_headers,
        json={"product_id": "00000000-0000-0000-0000-000000000000"},
    )
    assert response.status_code == 404


# --- Day 7 regression: LOCKED cart mutation protection (API layer) ---------

def test_add_item_rejects_a_locked_cart_with_409(client, auth_headers, nike_air_run_id, db_connection):
    cart_id = client.post("/cart", headers=auth_headers).json()["id"]
    added = client.post(
        f"/cart/{cart_id}/items", headers=auth_headers, json={"product_id": nike_air_run_id, "quantity": 1},
    ).json()
    version_before = added["version"]
    with db_connection.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        stock_before = cur.fetchone()[0]
        cur.execute("UPDATE carts SET status = 'LOCKED' WHERE id = %s", (cart_id,))
    db_connection.commit()

    response = client.post(
        f"/cart/{cart_id}/items", headers=auth_headers, json={"product_id": nike_air_run_id, "quantity": 1},
    )
    assert response.status_code == 409

    with db_connection.cursor() as cur:
        cur.execute("SELECT version FROM carts WHERE id = %s", (cart_id,))
        (version_after,) = cur.fetchone()
        cur.execute("SELECT count(*) FROM cart_items WHERE cart_id = %s", (cart_id,))
        (item_count,) = cur.fetchone()
        cur.execute("SELECT stock FROM products WHERE id = %s", (nike_air_run_id,))
        (stock_after,) = cur.fetchone()
        # Restore ACTIVE so auth_headers' teardown can clean up normally.
        cur.execute("UPDATE carts SET status = 'ACTIVE' WHERE id = %s", (cart_id,))
    db_connection.commit()

    assert version_after == version_before
    assert item_count == 1
    assert stock_after == stock_before


def test_remove_item_rejects_a_locked_cart_with_409(client, auth_headers, nike_air_run_id, db_connection):
    cart_id = client.post("/cart", headers=auth_headers).json()["id"]
    added = client.post(
        f"/cart/{cart_id}/items", headers=auth_headers, json={"product_id": nike_air_run_id, "quantity": 1},
    ).json()
    item_id = added["items"][0]["item_id"]
    version_before = added["version"]
    with db_connection.cursor() as cur:
        cur.execute("UPDATE carts SET status = 'LOCKED' WHERE id = %s", (cart_id,))
    db_connection.commit()

    response = client.delete(f"/cart/{cart_id}/items/{item_id}", headers=auth_headers)
    assert response.status_code == 409

    with db_connection.cursor() as cur:
        cur.execute("SELECT version FROM carts WHERE id = %s", (cart_id,))
        (version_after,) = cur.fetchone()
        cur.execute("SELECT count(*) FROM cart_items WHERE cart_id = %s", (cart_id,))
        (item_count,) = cur.fetchone()
        cur.execute("UPDATE carts SET status = 'ACTIVE' WHERE id = %s", (cart_id,))
    db_connection.commit()

    assert version_after == version_before
    assert item_count == 1
