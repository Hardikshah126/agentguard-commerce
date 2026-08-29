"""Machine-facing commerce API request/response shapes
(apps/api/routes/commerce.py).

Deliberately NOT a parallel reimplementation of apps/api/schemas/{catalog,
cart,checkout,payments}.py -- those are reused directly (ProductOut,
SearchResponse, CartOut, ConfirmationOut) wherever the underlying service
call is identical to the human-facing route's. The two new response models
below (MachinePaymentAllowOut/MachinePaymentBlockOut) exist only because
the task's own spec asks for a machine-readable envelope with two trivial
additions over PaymentAllowOut/PaymentBlockOut:

  - razorpay_called: bool -- derived, not stored. In this architecture
    ALLOW always calls Razorpay and BLOCK never does (AD-01/AD-02, "one
    door") -- the same derivation apps/web's AgentVsAgentGuardVisual
    already uses (razorpayCalled = decision === "ALLOW"). Not a new fact,
    just naming the existing one explicitly for a caller that has no other
    way to infer it (a human-facing client infers it from whether Razorpay
    Checkout ever opened; an external AI has no such UI to observe).
  - difference_paise (BLOCK only): abs(requested - expected), a one-line
    arithmetic presentation field over two numbers already on the
    response -- not a new comparison, not a new check.

Every other field is copied unchanged from the real create_payment()
result dict, exactly like PaymentAllowOut/PaymentBlockOut already do."""

from pydantic import BaseModel

from apps.api.schemas.cart import CartOut
from apps.api.schemas.catalog import ProductOut, SearchResponse
from apps.api.schemas.checkout import ConfirmationOut

__all__ = [
    "ProductOut", "SearchResponse", "CartOut", "ConfirmationOut",
    "CreateMachineSessionRequest", "CreateMachineSessionResponse",
    "AddMachineCartItemRequest", "CreateMachinePaymentRequest",
    "MachinePaymentAllowOut", "MachinePaymentBlockOut",
]


class CreateMachineSessionRequest(BaseModel):
    name: str | None = None
    email: str | None = None


class CreateMachineSessionResponse(BaseModel):
    session_id: str
    token: str


class AddMachineCartItemRequest(BaseModel):
    """Identical shape to apps/api/schemas/cart.py's AddCartItemRequest --
    redeclared (not imported) only so this module's exported request shapes
    are self-contained and independently documented for a machine-client
    integrator reading this file alone. No price/amount field, same
    enforcement-by-shape discipline as the original."""

    product_id: str
    variant: dict | None = None
    quantity: int | None = None


class CreateMachinePaymentRequest(BaseModel):
    """Same single field as CreatePaymentRequest (apps/api/schemas/
    payments.py): requested_amount_paise is the external AI's UNTRUSTED
    claim, used only for comparison against AgentGuard's own recomputed
    authoritative amount (AD-03). idempotency_ref is accepted for parity
    with the human-facing endpoint but is equally inert there today (see
    that schema's own note -- services/payments/service.py's real
    idempotency key is server-derived from cart_id+version, never a
    client-supplied ref)."""

    requested_amount_paise: int
    idempotency_ref: str | None = None


class MachinePaymentAllowOut(BaseModel):
    decision: str = "ALLOW"
    order_id: str
    amount_paise: int
    currency: str
    checks: dict[str, str]
    requested_amount_paise: int | None
    razorpay_called: bool = True


class MachinePaymentBlockOut(BaseModel):
    decision: str = "BLOCK"
    checks: dict[str, str]
    reasons: list[str]
    expected_amount_paise: int
    requested_amount_paise: int | None
    difference_paise: int | None
    razorpay_called: bool = False
