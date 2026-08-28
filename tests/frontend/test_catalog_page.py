"""Frontend integration tests: the real Next.js catalog page against the
real FastAPI backend and the real seeded database. See conftest.py for how
the two servers are started.
"""

import httpx


def test_catalog_page_renders_all_seeded_products(running_frontend):
    response = httpx.get(running_frontend, timeout=10)
    assert response.status_code == 200
    body = response.text
    for name in [
        "Nike Air Run", "Adidas Runner", "Puma Velocity",
        "Performance Socks", "Running Bottle",
    ]:
        assert name in body, f"{name} not found in rendered catalog page"
    assert "UrbanKicks" in body


def test_catalog_page_shows_formatted_rupee_prices_not_paise(running_frontend):
    response = httpx.get(running_frontend, timeout=10)
    body = response.text
    # Rendered price for Nike Air Run must be the rupee-formatted string,
    # never the raw paise integer leaking into the UI.
    assert "₹4,499" in body  # ₹ = Rs sign
    assert "449900" not in body


def test_catalog_page_filters_match_prd_demo_query(running_frontend):
    """Category=running_shoes, max Rs 5,000, not black -- PRD section 7."""
    response = httpx.get(
        running_frontend,
        params={"category": "running_shoes", "max_price": "5000", "exclude_color": "black"},
        timeout=10,
    )
    assert response.status_code == 200
    body = response.text
    for name in ["Nike Air Run", "Adidas Runner", "Puma Velocity"]:
        assert name in body
    for name in ["Performance Socks", "Running Bottle"]:
        assert name not in body


def test_catalog_page_shows_empty_state_for_no_matches(running_frontend):
    response = httpx.get(
        running_frontend, params={"category": "snowboards"}, timeout=10
    )
    assert response.status_code == 200
    assert "No products match these filters." in response.text


def test_catalog_page_uses_local_svg_placeholders_not_jpeg(running_frontend):
    """Upgrade task section 10 -- the Day 11.5 catalog-expansion products
    must render via a local /products/<name>.svg path, never the
    corrected-away .jpg placeholder filenames."""
    response = httpx.get(running_frontend, timeout=10)
    body = response.text
    assert "/products/ankle-compression-socks.svg" in body
    assert "/products/ankle-compression-socks.jpg" not in body


def test_svg_placeholder_asset_is_actually_served_and_is_real_svg(running_frontend):
    response = httpx.get(f"{running_frontend}/products/ankle-compression-socks.svg", timeout=10)
    assert response.status_code == 200
    assert "image/svg" in response.headers.get("content-type", "")
    assert response.text.strip().startswith("<svg")
    assert "Ankle" in response.text


def test_day1_real_product_photos_are_untouched(running_frontend):
    """Only the Day 11.5 placeholder JPEGs were corrected -- the original
    5 Day 1 products' real photography must still be referenced exactly
    as before."""
    response = httpx.get(running_frontend, timeout=10)
    body = response.text
    for real_photo in (
        "/products/nike_air_running_shoe.jpg", "/products/adidas_runner.jpg",
        "/products/puma_velocity2.jpg", "/products/socks.jpg", "/products/running_bottle.jpg",
    ):
        assert real_photo in body
