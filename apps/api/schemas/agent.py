"""Conversational agent request/response shapes."""

from pydantic import BaseModel

from apps.api.schemas.cart import CartOut
from apps.api.schemas.catalog import ProductOut


class ChatRequest(BaseModel):
    message: str
    # No session_id field here on purpose: a client-supplied session_id is
    # never trusted for authorization (AD-09). Continuity across turns is
    # via the Authorization bearer token instead (session_token below) --
    # see apps/api/routes/agent.py and apps/api/auth.py.


class ChatResponse(BaseModel):
    session_id: str
    session_token: str | None = None
    reply: str
    products: list[ProductOut]
    cart: CartOut | None = None
