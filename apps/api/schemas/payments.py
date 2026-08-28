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


class VerifyPaymentRequest(BaseModel):
    """POST /payments/{order_id}/verify (payment-flow.md step 8a) --
    deliberately has NO razorpay_order_id field and NO "success"/"status"
    field: the order_id path parameter identifies which order, the order's
    OWN stored razorpay_order_id (never a client-supplied one) is used
    server-side for signature verification, and whether the payment
    succeeded is something this endpoint determines itself from the
    signature -- never something the client gets to assert."""

    razorpay_payment_id: str
    razorpay_signature: str


class PaymentVerifyOut(BaseModel):
    order_id: str
    status: str
    changed: bool


class ReconcileOut(BaseModel):
    """POST /orders/{order_id}/reconcile (Day 10) -- same shape as
    PaymentVerifyOut plus `reconciliation`, the specific outcome tag
    reconcile_order() itself already returns (payment-flow.md section 5:
    razorpay_confirmed_paid / razorpay_confirmed_failed /
    no_definitive_payment_yet / razorpay_unreachable / already_terminal)."""

    order_id: str
    status: str
    changed: bool
    reconciliation: str
