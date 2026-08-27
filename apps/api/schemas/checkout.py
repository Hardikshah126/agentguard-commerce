"""Checkout confirmation request/response shapes.

Neither response model has a field a client could supply to influence the
approved amount -- ConfirmationOut.approved_amount_paise is populated only
from services/checkout/service.py's live recompute, never from a request
body (there is no request body on POST /checkout/{cart_id}/confirm at
all -- the cart_id in the URL is the only input, and even that is
ownership-checked server-side against the session, not trusted at face
value)."""

from datetime import datetime

from pydantic import BaseModel


class ConfirmationOut(BaseModel):
    id: str
    cart_id: str
    cart_version: int
    customer_id: str
    session_id: str
    approved_amount_paise: int
    currency: str
    status: str
    confirmed_at: datetime
    expires_at: datetime


class CheckoutReadyOut(BaseModel):
    ready: bool
    cart_id: str
    confirmation_id: str
    cart_version: int
    approved_amount_paise: int
    currency: str
