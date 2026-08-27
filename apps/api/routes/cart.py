"""Cart endpoints -- POST /cart, GET /cart/{id}, POST /cart/{id}/items,
DELETE /cart/{id}/items/{item_id}.

Every route requires `require_session` (apps/api/auth.py): a missing or
invalid bearer token is a 401 before any of these handlers even run. Cart
ownership (does this session's token actually own this cart_id) is then
re-checked inside services/cart/service.py itself, not just here -- see
that module's docstring for why (the AI tool path calls it directly).
"""

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection

from apps.api.auth import require_session
from apps.api.db import get_connection
from apps.api.schemas.cart import AddCartItemRequest, CartOut
from services.cart import service as cart_service
from services.session.service import SessionContext

router = APIRouter(tags=["cart"])


def _get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def _handle_cart_errors(fn, *args, **kwargs) -> dict:
    try:
        return fn(*args, **kwargs)
    except cart_service.CartNotFoundError:
        raise HTTPException(status_code=404, detail="cart not found")
    except cart_service.CartOwnershipError:
        raise HTTPException(status_code=403, detail="this cart does not belong to you")
    except cart_service.ProductUnavailableError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except cart_service.InvalidQuantityError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except cart_service.InsufficientStockError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except cart_service.CartItemNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except cart_service.CartNotMutableError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/cart", response_model=CartOut)
def create_cart(
    session: SessionContext = Depends(require_session),
    conn: Connection = Depends(_get_db),
) -> CartOut:
    cart = _handle_cart_errors(cart_service.create_cart, conn, session.id)
    return CartOut.model_validate(cart)


@router.get("/cart/{cart_id}", response_model=CartOut)
def get_cart(
    cart_id: str,
    session: SessionContext = Depends(require_session),
    conn: Connection = Depends(_get_db),
) -> CartOut:
    cart = _handle_cart_errors(cart_service.get_cart, conn, cart_id, session.id)
    return CartOut.model_validate(cart)


@router.post("/cart/{cart_id}/items", response_model=CartOut)
def add_cart_item(
    cart_id: str,
    request: AddCartItemRequest,
    session: SessionContext = Depends(require_session),
    conn: Connection = Depends(_get_db),
) -> CartOut:
    cart = _handle_cart_errors(
        cart_service.add_item,
        conn,
        cart_id=cart_id,
        session_id=session.id,
        product_id=request.product_id,
        variant=request.variant,
        quantity=request.quantity,
    )
    return CartOut.model_validate(cart)


@router.delete("/cart/{cart_id}/items/{item_id}", response_model=CartOut)
def remove_cart_item(
    cart_id: str,
    item_id: str,
    session: SessionContext = Depends(require_session),
    conn: Connection = Depends(_get_db),
) -> CartOut:
    cart = _handle_cart_errors(
        cart_service.remove_item,
        conn,
        cart_id=cart_id,
        session_id=session.id,
        item_id=item_id,
    )
    return CartOut.model_validate(cart)
