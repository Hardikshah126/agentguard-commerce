"""Database connection access.

Lazy, on-demand connections — not created at import time — so the FastAPI
process can start even if Postgres is temporarily unreachable (the /health
endpoint is a liveness check, not a readiness check; see apps/api/routes/health.py).

Day 1 scope: a plain psycopg connection factory. No pooling yet — nothing in
this phase does enough concurrent DB work to need it. Revisit if/when Day 4+
introduces real request volume.
"""

import psycopg

from apps.api.config import get_settings


def get_connection() -> psycopg.Connection:
    settings = get_settings()
    if not settings.database_url:
        raise RuntimeError(
            "DATABASE_URL is not configured. Set it in .env (see .env.example)."
        )
    return psycopg.connect(settings.database_url)
