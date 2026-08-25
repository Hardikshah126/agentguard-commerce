"""Day 1 seed data: UrbanKicks merchant, its agent, and the canonical PRD catalog.

All prices are integer paise (AD-06) — e.g. Rs 4,499 is stored as 449900.
Idempotent: re-running this script clears and re-inserts the Day 1 tables
rather than accumulating duplicates, since Day 1 has no unique business key
on products to upsert against.

Usage:
    python database/seed/seed_day1.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from apps.api.config import get_settings  # noqa: E402

import psycopg  # noqa: E402

# PRD §7 canonical catalog. Prices in paise: Rs X = X * 100.
PRODUCTS = [
    {
        "name": "Nike Air Run",
        "brand": "Nike",
        "description": "Lightweight daily trainer with high-rebound cushioning, "
        "built for everyday road mileage.",
        "category": "running_shoes",
        "price_paise": 449_900,  # Rs 4,499
        "stock": 27,
        "images": ["/products/nike-air-run-white.svg"],
        "variants": [{"color": "White/Blue", "size": ["7", "8", "9", "10"]}],
        "metadata": {"use_case": "daily_training", "cushioning": "high"},
        "complements": ["performance-socks"],  # resolved to product ids after insert
        "slug": "nike-air-run",
    },
    {
        "name": "Adidas Runner",
        "brand": "Adidas",
        "description": "Grey daily trainer with a breathable knit upper, tuned "
        "for consistent training-block mileage.",
        "category": "running_shoes",
        "price_paise": 399_900,  # Rs 3,999
        "stock": 34,
        "images": ["/products/adidas-runner-grey.svg"],
        "variants": [{"color": "Grey", "size": ["7", "8", "9", "10", "11"]}],
        "metadata": {"use_case": "daily_training", "cushioning": "medium"},
        "complements": ["performance-socks"],
        "slug": "adidas-runner",
    },
    {
        "name": "Puma Velocity",
        "brand": "Puma",
        "description": "Road-running shoe with a firmer ride for tempo and "
        "race-pace sessions.",
        "category": "running_shoes",
        "price_paise": 479_900,  # Rs 4,799
        "stock": 19,
        "images": ["/products/puma-velocity-white-grey.svg"],
        "variants": [{"color": "White/Grey", "size": ["8", "9", "10"]}],
        "metadata": {"use_case": "road_running", "cushioning": "medium"},
        "complements": ["performance-socks", "running-bottle"],
        "slug": "puma-velocity",
    },
    {
        "name": "Performance Socks",
        "brand": "UrbanKicks Essentials",
        "description": "Moisture-wicking running socks, cushioned at heel and "
        "forefoot.",
        "category": "running_accessory",
        "price_paise": 59_900,  # Rs 599
        "stock": 120,
        "images": ["/products/performance-socks-white.svg"],
        "variants": [{"color": "White", "size": ["S", "M", "L"]}],
        "metadata": {"use_case": "daily_training"},
        "complements": [],
        "slug": "performance-socks",
    },
    {
        "name": "Running Bottle",
        "brand": "UrbanKicks Essentials",
        "description": "500ml insulated soft-flask bottle, fits standard "
        "running belts and vest pockets.",
        "category": "running_accessory",
        "price_paise": 79_900,  # Rs 799
        "stock": 80,
        "images": ["/products/running-bottle-black.svg"],
        "variants": [{"color": "Black", "size": ["500ml"]}],
        "metadata": {"use_case": "road_running"},
        "complements": [],
        "slug": "running-bottle",
    },
]


def seed() -> None:
    settings = get_settings()
    if not settings.database_url:
        print("DATABASE_URL is not set. Configure it in .env (see .env.example).")
        raise SystemExit(1)

    # Publishable Razorpay key id is not secret, but Day 1 may not have real
    # Razorpay credentials configured yet (that's fine — see docs/implementation-plan.md
    # Day 1 step 6). Fall back to a clearly-fake placeholder rather than
    # blocking the seed on an external dependency it doesn't actually need.
    razorpay_key_id = settings.razorpay_key_id or "rzp_test_UNSET_PLACEHOLDER"
    if razorpay_key_id == "rzp_test_UNSET_PLACEHOLDER":
        print(
            "WARNING: RAZORPAY_KEY_ID not set in environment - seeding "
            "merchants.razorpay_key_id with a placeholder. Update it once "
            "real Test Mode credentials exist."
        )

    conn = psycopg.connect(settings.database_url, autocommit=False)
    try:
        with conn.cursor() as cur:
            # Idempotent re-seed: wipe Day 1 tables in FK-safe order.
            cur.execute("DELETE FROM products")
            cur.execute("DELETE FROM agents")
            cur.execute("DELETE FROM customers")
            cur.execute("DELETE FROM merchants")

            cur.execute(
                """
                INSERT INTO merchants (name, currency, razorpay_key_id,
                                        max_autonomous_amount_paise)
                VALUES (%s, %s, %s, %s)
                RETURNING id
                """,
                ("UrbanKicks", "INR", razorpay_key_id, 1_000_000),  # Rs 10,000 limit
            )
            merchant_id = cur.fetchone()[0]

            cur.execute(
                """
                INSERT INTO agents (id, merchant_id, role, status)
                VALUES (%s, %s, %s, %s)
                """,
                ("urban-kicks-agent-001", merchant_id, "commerce_agent", "active"),
            )

            slug_to_id: dict[str, str] = {}
            for product in PRODUCTS:
                cur.execute(
                    """
                    INSERT INTO products (merchant_id, name, brand, description,
                                           category, price_paise, currency, stock,
                                           images, variants, metadata, active)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        merchant_id,
                        product["name"],
                        product["brand"],
                        product["description"],
                        product["category"],
                        product["price_paise"],
                        "INR",
                        product["stock"],
                        psycopg.types.json.Json(product["images"]),
                        psycopg.types.json.Json(product["variants"]),
                        psycopg.types.json.Json(product["metadata"]),
                        True,
                    ),
                )
                slug_to_id[product["slug"]] = cur.fetchone()[0]

            # Second pass: fold resolved complement product ids into metadata.
            # (products.metadata has no dedicated "complements" column in
            # docs/data-model.md's Day 1 schema — it's the PRD-shaped catalog
            # example field, stored as metadata for now; a first-class column
            # can be added if/when the upsell engine (Day 4) needs one.)
            for product in PRODUCTS:
                complement_ids = [
                    str(slug_to_id[slug])
                    for slug in product["complements"]
                    if slug in slug_to_id
                ]
                cur.execute(
                    """
                    UPDATE products
                    SET metadata = metadata || %s::jsonb
                    WHERE id = %s
                    """,
                    (
                        psycopg.types.json.Json({"complements": complement_ids}),
                        slug_to_id[product["slug"]],
                    ),
                )

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    print(f"Seeded merchant 'UrbanKicks' ({merchant_id}) with "
          f"{len(PRODUCTS)} products and 1 active agent.")


if __name__ == "__main__":
    seed()
