"""Conversational agent request/response shapes."""

from pydantic import BaseModel

from apps.api.schemas.catalog import ProductOut


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    products: list[ProductOut]
