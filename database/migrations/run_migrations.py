"""Minimal migration runner.

Deliberately not Alembic: for a 13-day build, plain numbered .sql files that
are exactly what docs/data-model.md specifies (readable top to bottom, no
autogeneration, no ORM translation to trust) are easier to audit against the
architecture docs than a migration-generation framework would be. This
script's only job is to apply each *.sql file in this directory, in filename
order, exactly once, tracked in a schema_migrations table.

Usage:
    python database/migrations/run_migrations.py
"""

import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from apps.api.config import get_settings  # noqa: E402

MIGRATIONS_DIR = Path(__file__).resolve().parent


def run() -> None:
    settings = get_settings()
    if not settings.database_url:
        print("DATABASE_URL is not set. Configure it in .env (see .env.example).")
        raise SystemExit(1)

    conn = psycopg.connect(settings.database_url, autocommit=True)
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                filename    text PRIMARY KEY,
                applied_at  timestamptz NOT NULL DEFAULT now()
            )
        """)

        applied = {
            row[0]
            for row in conn.execute("SELECT filename FROM schema_migrations").fetchall()
        }

        migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        if not migration_files:
            print("No .sql migration files found.")
            return

        for path in migration_files:
            if path.name in applied:
                print(f"skip  {path.name} (already applied)")
                continue

            sql = path.read_text(encoding="utf-8")
            print(f"apply {path.name}")
            with conn.transaction():
                conn.execute(sql)
                conn.execute(
                    "INSERT INTO schema_migrations (filename) VALUES (%s)",
                    (path.name,),
                )
            print(f"  ok  {path.name}")
    finally:
        conn.close()


if __name__ == "__main__":
    run()
