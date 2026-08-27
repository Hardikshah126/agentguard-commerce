"""Checkout endpoints -- POST /checkout/{cart_id}/confirm,
POST /checkout/{cart_id}/initiate.

Both require `require_session` (apps/api/auth.py): a missing or invalid
bearer token is a 401 before either handler runs. Cart AND confirmation
ownership are then re-checked inside services/checkout/service.py itself,
not just here -- the same "service layer enforces it too, because the AI
tool path calls the service directly" reasoning as
apps/api/routes/cart.py.

Neither endpoint accepts a request body. There is nothing for a client to
submit that could influence the approved amount, the cart version, or
which confirmation gets used -- cart_id comes from the URL (ownership-
checked against the session), everything else is read from the database.
"""

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection

from apps.api.auth import require_session
from apps.api.db import get_connection
from apps.api.schemas.checkout import CheckoutReadyOut, ConfirmationOut
from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.session.service import SessionContext

router = APIRouter(tags=["checkout"])


def _get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def _handle_checkout_errors(fn, *args, **kwargs) -> dict:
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


@router.post("/checkout/{cart_id}/confirm", response_model=ConfirmationOut)
def confirm(
    cart_id: str,
    session: SessionContext = Depends(require_session),
    conn: Connection = Depends(_get_db),
) -> ConfirmationOut:
    confirmation = _handle_checkout_errors(
        checkout_service.create_confirmation, conn, cart_id=cart_id, session_id=session.id,
    )
    return ConfirmationOut.model_validate(confirmation)


@router.post("/checkout/{cart_id}/initiate", response_model=CheckoutReadyOut)
def initiate(
    cart_id: str,
    session: SessionContext = Depends(require_session),
    conn: Connection = Depends(_get_db),
) -> CheckoutReadyOut:
    ready = _handle_checkout_errors(
        checkout_service.initiate_checkout, conn, cart_id=cart_id, session_id=session.id,
    )
    return CheckoutReadyOut.model_validate(ready)
