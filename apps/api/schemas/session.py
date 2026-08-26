"""Session request/response shapes."""

from pydantic import BaseModel


class CreateSessionRequest(BaseModel):
    name: str | None = None
    email: str | None = None


class CreateSessionResponse(BaseModel):
    session_id: str
    token: str
