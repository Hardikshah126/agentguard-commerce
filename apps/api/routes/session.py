"""POST /session -- guest session/customer creation.

Public/unauthenticated (it's what issues the credential everything else
checks) -- see docs/architecture.md section 5's API surface table.
"""

from fastapi import APIRouter, Depends
from psycopg import Connection

from apps.api.db import get_connection
from apps.api.schemas.session import CreateSessionRequest, CreateSessionResponse
from services.session.service import create_session

router = APIRouter(tags=["session"])


def _get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


@router.post("/session", response_model=CreateSessionResponse)
def create_session_route(
    request: CreateSessionRequest | None = None,
    conn: Connection = Depends(_get_db),
) -> CreateSessionResponse:
    request = request or CreateSessionRequest()
    raw_token, context = create_session(conn, name=request.name, email=request.email)
    return CreateSessionResponse(session_id=context.id, token=raw_token)
