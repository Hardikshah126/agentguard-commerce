"""Liveness check.

Deliberately does not touch the database. A process that's up but can't yet
reach Postgres should still report itself as alive — that's a different
failure mode (checked by tests/database, not this endpoint). Conflating the
two here would mean a transient DB blip makes the API report as down for
reasons /health can't explain.
"""

from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
