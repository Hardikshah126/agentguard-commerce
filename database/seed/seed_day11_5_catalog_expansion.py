"""Day 11.5: catalog expansion -- adds 10 new products to the existing
UrbanKicks catalog seeded by seed_day1.py.

Deliberately NOT built the way seed_day1.py works: that script wipes and
re-inserts merchants/agents/customers/products on every run (fine for a
Day 1 script when nothing else references those rows yet), which is unsafe
to reuse or imitate now -- by Day 11 the live database has real
accumulated sessions/carts/orders/guard_decisions/audit_logs, and product
ids are foreign-keyed from cart_items/orders/guard_decisions. Deleting and
re-inserting products would assign new random ids to the existing 5
products (products.id defaults to gen_random_uuid(), re-rolled on every
INSERT) and orphan every historical row that references the old ids. This
script only ever INSERTs new rows and never touches merchants, agents,
customers, or the existing 5 products.

Idempotent by product NAME (products has no unique constraint on name, so
this script enforces its own "insert only if a product with this exact
name doesn't already exist for this merchant" check before each insert --
safe to re-run without creating duplicates).

Usage:
    python database/seed/seed_day11_5_catalog_expansion.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from apps.api.config import get_settings  # noqa: E402

import psycopg  # noqa: E402

# Images: local SVG placeholders under apps/web/public/products/ (Upgrade
# task section 10 -- corrected from Day 11.5's original JPEG placeholders,
# generated once via a local, offline script (not committed) and
# referenced here the exact same way seed_day1.py's PRODUCTS list
# references its own images -- a root-relative "/products/<file>.svg"
# path, served by Next.js's static file serving, rendered by
# apps/web/src/components/ProductCard.tsx's plain <img> tag (SVG, not
# next/image -- see that component's own comment for why). These are
# honest flat-design placeholder graphics (product name + category as
# vector text on a solid background), not real product photography --
# documented as such in the Day 11.5 report; see that report for why (no
# real photography or licensed stock imagery is available in this
# environment, and inserting unlicensed third-party image URLs was
# explicitly avoided rather than risked).
PRODUCTS = [
    {
        "name": "Nike Pegasus Trainer",
        "brand": "Nike",
        "description": "Responsive daily trainer built for structured training "
        "blocks -- firmer underfoot feel than the Air Run for tempo days.",
        "category": "training_shoes",
        "price_paise": 549_900,  # Rs 5,499
        "stock": 22,
        "images": ["/products/nike-pegasus-trainer.svg"],
        "variants": [{"color": "Black/White", "size": ["7", "8", "9", "10", "11"]}],
        "metadata": {"use_case": "daily_training"},
    },
    {
        "name": "Reebok Street Sneaker",
        "brand": "Reebok",
        "description": "Low-profile black sneaker for everyday wear off the "
        "track -- casual styling, all-day comfort.",
        "category": "casual_sneakers",
        "price_paise": 299_900,  # Rs 2,999
        "stock": 30,
        "images": ["/products/reebok-street-sneaker.svg"],
        "variants": [{"color": "Black", "size": ["7", "8", "9", "10"]}],
        "metadata": {"use_case": "casual"},
    },
    {
        "name": "Nike Downshifter Walker",
        "brand": "Nike",
        "description": "Cushioned walking shoe with a wide, stable base -- built "
        "for comfortable daily mileage on foot, not for running pace.",
        "category": "walking_shoes",
        "price_paise": 379_900,  # Rs 3,799
        "stock": 25,
        "images": ["/products/nike-downshifter-walker.svg"],
        "variants": [{"color": "Grey/White", "size": ["6", "7", "8", "9", "10"]}],
        "metadata": {"use_case": "walking"},
    },
    {
        "name": "Puma Flex Walker",
        "brand": "Puma",
        "description": "Flexible-sole walking shoe with breathable mesh -- "
        "lightweight comfort for long days on your feet.",
        "category": "walking_shoes",
        "price_paise": 349_900,  # Rs 3,499
        "stock": 18,
        "images": ["/products/puma-flex-walker.svg"],
        "variants": [{"color": "Black", "size": ["7", "8", "9", "10"]}],
        "metadata": {"use_case": "walking"},
    },
    {
        "name": "Adidas Gym Trainer",
        "brand": "Adidas",
        "description": "Stable cross-trainer built for lifting and short "
        "sprints in the gym -- flat, firm sole for a solid base under load.",
        "category": "gym_training",
        "price_paise": 429_900,  # Rs 4,299
        "stock": 12,
        "images": ["/products/adidas-gym-trainer.svg"],
        "variants": [{"color": "Black/Red", "size": ["7", "8", "9", "10", "11"]}],
        "metadata": {"use_case": "gym"},
    },
    {
        "name": "Under Armour Core Trainer",
        "brand": "Under Armour",
        "description": "All-purpose gym training shoe for lifting, HIIT, and "
        "general strength work -- durable upper, grippy outsole.",
        "category": "gym_training",
        "price_paise": 499_900,  # Rs 4,999
        "stock": 8,
        "images": ["/products/under-armour-core-trainer.svg"],
        "variants": [{"color": "Black", "size": ["8", "9", "10", "11"]}],
        "metadata": {"use_case": "gym"},
    },
    {
        "name": "Casual Canvas Sneaker",
        "brand": "UrbanKicks Essentials",
        "description": "Simple canvas sneaker for everyday, non-athletic wear "
        "-- an affordable, comfortable option under Rs 2,000.",
        "category": "casual_sneakers",
        "price_paise": 199_900,  # Rs 1,999
        "stock": 40,
        "images": ["/products/casual-canvas-sneaker.svg"],
        "variants": [{"color": "White", "size": ["6", "7", "8", "9", "10"]}],
        "metadata": {"use_case": "casual"},
    },
    {
        "name": "Ankle Compression Socks",
        "brand": "UrbanKicks Essentials",
        "description": "Compression-fit ankle socks for recovery and daily "
        "training -- reduces fatigue on longer sessions.",
        "category": "running_accessory",
        "price_paise": 44_900,  # Rs 449
        "stock": 35,
        "images": ["/products/ankle-compression-socks.svg"],
        "variants": [{"color": "Black/White", "size": ["S", "M", "L"]}],
        "metadata": {"use_case": "daily_training"},
    },
    {
        "name": "Gym Duffel Bag",
        "brand": "UrbanKicks Essentials",
        "description": "Water-resistant gym duffel with a separate shoe "
        "compartment -- fits a full change of kit.",
        "category": "gym_accessory",
        "price_paise": 149_900,  # Rs 1,499
        "stock": 4,  # intentionally low stock -- see Day 11.5 report
        "images": ["/products/gym-duffel-bag.svg"],
        "variants": [{"color": "Black", "size": ["One Size"]}],
        "metadata": {"use_case": "gym"},
    },
    {
        "name": "Adjustable Dumbbell Set 5kg",
        "brand": "UrbanKicks Essentials",
        "description": "Pair of 5kg adjustable dumbbells for home or gym "
        "strength training -- compact, knurled grip.",
        "category": "gym_equipment",
        "price_paise": 249_900,  # Rs 2,499
        "stock": 3,  # intentionally low stock -- see Day 11.5 report
        "images": ["/products/adjustable-dumbbell-set.svg"],
        "variants": [{"color": "Black", "size": ["5kg"]}],
        "metadata": {"use_case": "gym"},
    },
]


def seed() -> None:
    settings = get_settings()
    if not settings.database_url:
        print("DATABASE_URL is not set. Configure it in .env (see .env.example).")
        raise SystemExit(1)

    conn = psycopg.connect(settings.database_url, autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM merchants ORDER BY created_at LIMIT 1")
            row = cur.fetchone()
            if row is None:
                print("No merchant found. Run database/seed/seed_day1.py first.")
                raise SystemExit(1)
            merchant_id = row[0]

            inserted, skipped = 0, 0
            for product in PRODUCTS:
                cur.execute(
                    "SELECT 1 FROM products WHERE merchant_id = %s AND name = %s",
                    (merchant_id, product["name"]),
                )
                if cur.fetchone() is not None:
                    skipped += 1
                    continue

                cur.execute(
                    """
                    INSERT INTO products (merchant_id, name, brand, description,
                                           category, price_paise, currency, stock,
                                           images, variants, metadata, active)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                inserted += 1

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    print(f"Catalog expansion: {inserted} products inserted, {skipped} already present (skipped).")


if __name__ == "__main__":
    seed()
