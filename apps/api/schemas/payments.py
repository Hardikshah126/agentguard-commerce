"""Payment request/response shapes -- POST /payments/create.

CreatePaymentRequest.requested_amount_paise is the untrusted comparison
value only (AD-03) -- there is no field anywhere in this file the client
can use to state what actually gets charged; that is always
services/agentguard/evaluate.py's authoritative_amount_paise, which this
schema surfaces read-only, on the response side, as
PaymentAllowOut.amount_paise / PaymentBlockOut.expected_amount_paise.

PaymentAllowOut/PaymentBlockOut are a discriminated union on `decision` --
apps/api/routes/payments.py intentionally does not declare a single
response_model for this route (every other route in this codebase has one
shape; this one genuinely has two)."""

from pydantic import BaseModel


class CreatePaymentRequest(BaseModel):
    requested_amount_paise: int
    idempotency_ref: str | None = None


class PaymentAllowOut(BaseModel):
    decision: str = "ALLOW"
    order_id: str
    razorpay_order_id: str
    amount_paise: int
    currency: str
    razorpay_key_id: str  # publishable key only -- never the secret


class PaymentBlockOut(BaseModel):
    decision: str = "BLOCK"
    checks: dict[str, str]
    reasons: list[str]
    expected_amount_paise: int
    requested_amount_paise: int | None
