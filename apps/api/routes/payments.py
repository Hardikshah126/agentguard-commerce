"""POST /payments/create -- the only door (AD-01/AD-02).

Thin HTTP adapter, same convention as every other route in this codebase:
all real logic lives in services/payments/service.py's create_payment(),
which this handler calls and maps exceptions from. This file does not run
a single raw SQL query itself.

Requires require_session (401 on missing/invalid token) before this
handler even runs, same as apps/api/routes/cart.py and checkout.py.
Ownership is then re-verified independently inside create_payment() (via
initiate_checkout() and, again, inside AgentGuard.evaluate()) -- the same
"service layer enforces it too, because the AI tool path calls the
service directly" reasoning used throughout this codebase, since
services/agent/tools.py's execute_request_payment calls create_payment()
directly, bypassing this HTTP layer entirely.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection

from apps.api.auth import require_session
from apps.api.db import get_connection
from apps.api.schemas.payments import (
    CreatePaymentRequest,
    PaymentAllowOut,
    PaymentBlockOut,
    PaymentVerifyOut,
    ReconcileOut,
    VerifyPaymentRequest,
)
from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.payments import service as payments_service
from services.session.service import SessionContext

logger = logging.getLogger(__name__)

router = APIRouter(tags=["payments"])


def _get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def get_create_order():
    """Overridden in tests via app.dependency_overrides, same pattern as
    apps/api/routes/agent.py's get_llm_provider -- keeps routine tests off
    the real Razorpay network."""
    from services.payments import razorpay_client

    return razorpay_client.create_order


def _handle_payment_errors(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except cart_service.CartNotFoundError:
        raise HTTPException(status_code=404, detail="cart not found")
    except cart_service.CartOwnershipError:
        raise HTTPException(status_code=403, detail="this cart does not belong to you")
    except checkout_service.CartEmptyError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except checkout_service.CartNotReadyError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except checkout_service.StockUnavailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except checkout_service.ConfirmationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except checkout_service.ConfirmationOwnershipError:
        raise HTTPException(status_code=403, detail="this confirmation does not belong to you")
    except checkout_service.ConfirmationExpiredError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except checkout_service.ConfirmationStaleError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except checkout_service.AmountMismatchError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except payments_service.NoActiveCartError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except payments_service.CartLockConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except payments_service.OrderNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except payments_service.PaymentVerificationError:
        # Never echo back which part of the signature check failed --
        # same "reject, don't explain why" discipline as the webhook
        # route (docs/security.md). No DB mutation has happened by this
        # point (verify_and_mark_paid raises this before calling
        # mark_order_paid).
        raise HTTPException(status_code=422, detail="payment could not be verified")
    except payments_service.RazorpayOrderCreationError as exc:
        # Never return str(exc) here -- it can carry the underlying
        # provider/network exception's raw text (connection errors,
        # partial response bodies, etc.), which has no reason to reach a
        # client. Same "log the real detail server-side, return a fixed
        # safe message" discipline as apps/api/routes/agent.py's handling
        # of an LLM provider failure (Day 4 audit finding B1).
        logger.error("Razorpay order creation failed: %s", exc, exc_info=True)
        raise HTTPException(
            status_code=502,
            detail="Payment could not be started right now. Please try again shortly.",
        )


@router.post("/payments/create")
def create_payment(
    request: CreatePaymentRequest,
    session: SessionContext = Depends(require_session),
    conn: Connection = Depends(_get_db),
    create_order=Depends(get_create_order),
) -> PaymentAllowOut | PaymentBlockOut:
    result = _handle_payment_errors(
        payments_service.create_payment,
        conn,
        session_id=session.id,
        requested_amount_paise=request.requested_amount_paise,
        idempotency_ref=request.idempotency_ref,
        create_order=create_order,
    )
    if result["decision"] == "ALLOW":
        return PaymentAllowOut.model_validate(result)
    return PaymentBlockOut.model_validate(result)


@router.post("/payments/{order_id}/verify")
def verify_payment(
    order_id: str,
    request: VerifyPaymentRequest,
    session: SessionContext = Depends(require_session),
    conn: Connection = Depends(_get_db),
) -> PaymentVerifyOut:
    """The SYNCHRONOUS payment-verification path (payment-flow.md step
    8a) -- distinct from POST /webhooks/razorpay's asynchronous HMAC
    path (apps/api/routes/webhooks.py). Requires the same bearer-token
    session as every other customer-facing endpoint; ownership of this
    specific order is then re-verified inside verify_and_mark_paid()
    against the order's own cart, same "service layer enforces it too"
    reasoning as create_payment() above. The client supplies only the
    Razorpay-issued payment id/signature from its own checkout.js
    callback -- never a "success" claim -- and this handler never
    trusts that pair until services/payments/service.py has verified it
    against RAZORPAY_KEY_SECRET server-side."""
    result = _handle_payment_errors(
        payments_service.verify_and_mark_paid,
        conn,
        order_id=order_id,
        session_id=session.id,
        razorpay_payment_id=request.razorpay_payment_id,
        razorpay_signature=request.razorpay_signature,
    )
    return PaymentVerifyOut(order_id=order_id, status=result["status"], changed=result["changed"])


@router.post("/orders/{order_id}/reconcile")
def reconcile_order(
    order_id: str,
    session: SessionContext = Depends(require_session),
    conn: Connection = Depends(_get_db),
) -> ReconcileOut:
    """UNKNOWN-state reconciliation's production trigger (payment-flow.md
    section 5; Day 10). Same bearer-token-then-ownership-check auth model
    as every other session-scoped endpoint in this file -- no new
    authentication mechanism (Day 10 invariant #14). Calls
    services/payments/service.py's reconcile_order() unmodified, via the
    thin reconcile_order_for_session() wrapper that adds only the
    ownership check; see that wrapper's docstring for why this is a
    dedicated endpoint rather than folded into verify_payment above.

    Deliberately session-scoped, not a generic/merchant-only admin route
    -- this MVP has no merchant-auth model separate from customer
    sessions (security.md), and the order's own owning session is the
    only caller with a legitimate reason to ask "is my payment actually
    done." Safe to call repeatedly (reconcile_order's own idempotency);
    a customer's client could call this once after an UNKNOWN result from
    /verify without needing a scheduler or background job."""
    result = _handle_payment_errors(
        payments_service.reconcile_order_for_session,
        conn,
        order_id=order_id,
        session_id=session.id,
    )
    return ReconcileOut(
        order_id=order_id,
        status=result["status"],
        changed=result["changed"],
        reconciliation=result["reconciliation"],
    )
