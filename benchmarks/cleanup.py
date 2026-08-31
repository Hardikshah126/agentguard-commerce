"""Standalone cleanup: remove every DB row created by a BENCH:-tagged
session and restore any product price/stock that drifted from the seed
values. Every bench_*.py script already does this in its own finally
block; this is here for manual use if a run is interrupted.

Usage:  python -m benchmarks.cleanup
"""

from __future__ import annotations

from benchmarks._bench_lib import cleanup_bench_rows, new_connection

# Seed values from database/seed/seed_day1.py + seed_day11_5_catalog_expansion.py
SEED_STOCK = {
    "Nike Air Run": 27, "Adidas Runner": 34, "Puma Velocity": 19,
    "Performance Socks": 120, "Running Bottle": 80,
    "Nike Pegasus Trainer": 22, "Reebok Street Sneaker": 30,
    "Nike Downshifter Walker": 25, "Puma Flex Walker": 18,
    "Adidas Gym Trainer": 12, "Under Armour Core Trainer": 8,
    "Casual Canvas Sneaker": 40, "Ankle Compression Socks": 35,
    "Gym Duffel Bag": 4, "Adjustable Dumbbell Set 5kg": 3,
}
SEED_PRICE_PAISE = {
    "Nike Air Run": 449900, "Adidas Runner": 399900, "Puma Velocity": 479900,
    "Performance Socks": 59900, "Running Bottle": 79900,
    "Nike Pegasus Trainer": 549900, "Reebok Street Sneaker": 299900,
    "Nike Downshifter Walker": 379900, "Puma Flex Walker": 349900,
    "Adidas Gym Trainer": 429900, "Under Armour Core Trainer": 499900,
    "Casual Canvas Sneaker": 199900, "Ankle Compression Socks": 44900,
    "Gym Duffel Bag": 149900, "Adjustable Dumbbell Set 5kg": 249900,
}


def main() -> None:
    conn = new_connection()
    try:
        deleted = cleanup_bench_rows(conn)
        restored = []
        with conn.cursor() as cur:
            for name, stock in SEED_STOCK.items():
                cur.execute(
                    "UPDATE products SET stock = %s WHERE name = %s AND stock <> %s RETURNING name",
                    (stock, name, stock),
                )
                if cur.fetchone():
                    restored.append(f"{name} stock -> {stock}")
            for name, price in SEED_PRICE_PAISE.items():
                cur.execute(
                    "UPDATE products SET price_paise = %s WHERE name = %s AND price_paise <> %s RETURNING name",
                    (price, name, price),
                )
                if cur.fetchone():
                    restored.append(f"{name} price -> {price}")
        conn.commit()
    finally:
        conn.close()

    print("bench rows deleted:", deleted)
    print("products restored:", restored or "none (all at seed values)")


if __name__ == "__main__":
    main()
