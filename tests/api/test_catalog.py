"""Day 2 catalog tests: GET /catalog/search and GET /products/{id}.

Requires the local dev Postgres (migrated + seeded via database/seed/seed_day1.py)
to be running -- these hit the real database through the real API, not
mocks, per this project's convention (see tests/database/test_day1_schema.py).
"""

import uuid

import pytest

MERCHANT_PRODUCT_NAMES = {
    "Nike Air Run",
    "Adidas Runner",
    "Puma Velocity",
    "Performance Socks",
    "Running Bottle",
}


def _names(response_json: dict) -> set[str]:
    return {p["name"] for p in response_json["results"]}


@pytest.fixture
def temp_product(db_connection):
    """Insert a throwaway product (for inactive/out-of-stock scenarios)
    scoped to the seeded merchant, and delete it on teardown regardless of
    test outcome -- never mutates the real seeded catalog rows."""
    created_ids: list[str] = []

    def make(*, active: bool = True, stock: int = 10, name: str = "Temp Test Product"):
        with db_connection.cursor() as cur:
            cur.execute("SELECT id FROM merchants ORDER BY created_at LIMIT 1")
            merchant_id = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO products (merchant_id, name, brand, category,
                                       price_paise, stock, active)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (merchant_id, name, "TestBrand", "test_category", 100_00, stock, active),
            )
            product_id = cur.fetchone()[0]
        db_connection.commit()
        created_ids.append(str(product_id))
        return str(product_id)

    yield make

    for product_id in created_ids:
        with db_connection.cursor() as cur:
            cur.execute("DELETE FROM products WHERE id = %s", (product_id,))
    db_connection.commit()


# --- Search: individual filters ---------------------------------------

def test_search_with_no_filters_returns_all_active_seeded_products(client):
    response = client.get("/catalog/search")
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 5
    assert _names(body) == MERCHANT_PRODUCT_NAMES


def test_search_filters_by_category(client):
    response = client.get("/catalog/search", params={"category": "running_shoes"})
    body = response.json()
    assert body["count"] == 3
    assert _names(body) == {"Nike Air Run", "Adidas Runner", "Puma Velocity"}


def test_search_filters_by_brand(client):
    response = client.get("/catalog/search", params={"brand": "Nike"})
    body = response.json()
    assert body["count"] == 1
    assert _names(body) == {"Nike Air Run"}


def test_search_filters_by_max_price_paise(client):
    response = client.get("/catalog/search", params={"max_price_paise": 449_900})
    body = response.json()
    assert body["count"] == 4
    assert _names(body) == {
        "Adidas Runner", "Nike Air Run", "Performance Socks", "Running Bottle",
    }
    for product in body["results"]:
        assert product["price_paise"] <= 449_900


def test_search_excludes_color(client):
    """Running Bottle is the only seeded product with a Black variant."""
    response = client.get("/catalog/search", params={"exclude_color": "black"})
    body = response.json()
    assert body["count"] == 4
    assert "Running Bottle" not in _names(body)


def test_search_includes_color(client):
    response = client.get("/catalog/search", params={"color": "grey"})
    body = response.json()
    assert body["count"] == 2
    assert _names(body) == {"Adidas Runner", "Puma Velocity"}


def test_search_availability_filter_excludes_out_of_stock(client, temp_product):
    temp_product(stock=0, name="Sold Out Test Product")

    response_all = client.get("/catalog/search")
    assert "Sold Out Test Product" in _names(response_all.json())

    response_available = client.get("/catalog/search", params={"available_only": True})
    assert "Sold Out Test Product" not in _names(response_available.json())
    # every seeded product is in stock, so the real catalog is unaffected
    assert MERCHANT_PRODUCT_NAMES.issubset(_names(response_available.json()))


# --- Search: combinations and empty results -----------------------------

def test_search_combination_of_filters(client):
    response = client.get(
        "/catalog/search",
        params={"category": "running_shoes", "brand": "Adidas"},
    )
    body = response.json()
    assert body["count"] == 1
    assert _names(body) == {"Adidas Runner"}


def test_search_prd_demo_query_running_shoes_under_5000_not_black(client):
    """The exact PRD section 7 canonical query: running shoes, under Rs 5,000,
    not black."""
    response = client.get(
        "/catalog/search",
        params={
            "category": "running_shoes",
            "max_price_paise": 500_000,
            "exclude_color": "black",
        },
    )
    body = response.json()
    assert body["count"] == 3
    assert _names(body) == {"Nike Air Run", "Adidas Runner", "Puma Velocity"}


def test_search_returns_empty_results_for_nonexistent_category(client):
    response = client.get("/catalog/search", params={"category": "snowboards"})
    assert response.status_code == 200
    body = response.json()
    assert body == {"count": 0, "results": []}


def test_search_never_returns_inactive_products(client, temp_product):
    temp_product(active=False, name="Delisted Test Product")
    response = client.get("/catalog/search")
    assert "Delisted Test Product" not in _names(response.json())


# --- GET /products/{id} --------------------------------------------------

def test_get_product_valid(client, db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, price_paise FROM products WHERE name = %s", ("Nike Air Run",))
        product_id, price_paise = cur.fetchone()

    response = client.get(f"/products/{product_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(product_id)
    assert body["name"] == "Nike Air Run"
    assert body["brand"] == "Nike"
    assert body["price_paise"] == price_paise == 449_900
    assert body["available"] is True
    assert isinstance(body["variants"], list)
    assert body["variants"][0]["color"] == "White/Blue"


def test_get_product_nonexistent_returns_404(client):
    random_id = str(uuid.uuid4())
    response = client.get(f"/products/{random_id}")
    assert response.status_code == 404


def test_get_product_malformed_id_returns_404_not_500(client):
    response = client.get("/products/this-is-not-a-uuid")
    assert response.status_code == 404


def test_get_product_inactive_returns_404(client, temp_product):
    product_id = temp_product(active=False, name="Inactive Detail Test Product")
    response = client.get(f"/products/{product_id}")
    assert response.status_code == 404


# --- Financial correctness -----------------------------------------------

def test_all_seeded_product_prices_match_database_and_are_integer_paise(client, db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, price_paise FROM products WHERE active = true")
        db_prices = {str(row[0]): row[1] for row in cur.fetchall()}

    response = client.get("/catalog/search")
    for product in response.json()["results"]:
        db_price = db_prices[product["id"]]
        assert product["price_paise"] == db_price
        assert isinstance(product["price_paise"], int), (
            f"{product['name']}.price_paise came back as "
            f"{type(product['price_paise'])}, not int -- money must never "
            "be a float (AD-06)"
        )


def test_search_ignores_client_supplied_price_override_attempts(client, db_connection):
    """The API must never let a caller inject/override an authoritative
    price -- there is no price-accepting parameter on this endpoint at all,
    and extraneous query params are simply ignored by FastAPI, not bound to
    anything that reaches the query."""
    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT price_paise FROM products WHERE name = %s", ("Nike Air Run",)
        )
        (real_price_paise,) = cur.fetchone()

    response = client.get(
        "/catalog/search",
        params={"brand": "Nike", "price_paise": 1, "price": 1, "amount": 1},
    )
    body = response.json()
    assert body["count"] == 1
    assert body["results"][0]["price_paise"] == real_price_paise
