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
