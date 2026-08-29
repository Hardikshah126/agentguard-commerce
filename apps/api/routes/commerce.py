"""Machine-facing commerce API -- lets an external AI agent act as a real
client of the EXISTING commerce system: catalog, cart, confirmation,
payment. This file adds no authorization logic, no payment logic, and no
second Razorpay path of its own -- every route below is a thin HTTP
adapter over the exact same service functions apps/api/routes/{catalog,
session,cart,checkout,payments}.py already call:

    GET  /commerce/products            -> services.catalog.search.search_products
    GET  /commerce/products/{id}       -> services.catalog.search.get_product
    POST /commerce/session             -> services.session.service.create_session
    POST /commerce/cart                -> services.cart.service.create_cart
    POST /commerce/cart/{id}/items     -> services.cart.service.add_item
    POST /commerce/cart/{id}/confirm   -> services.checkout.service.create_confirmation
    POST /commerce/cart/{id}/pay       -> services.payments.service.create_payment

/commerce/cart/{id}/pay in particular calls the SAME create_payment() that
apps/api/routes/payments.py's POST /payments/create and services/agent/
tools.py's execute_request_payment both call -- there remains exactly one
function in this codebase that can cause money to move (AD-02), and this
route is a third caller of it, not a second implementation.

Auth (see apps/api/auth.py's require_machine_client docstring for the full
reasoning): every route in this file requires a valid X-Machine-Token
(MACHINE_API_TOKEN) -- proves the caller is a registered machine client of
this API at all. The four routes that touch a specific cart ALSO require
an ordinary session bearer token (require_session, Authorization header)
-- the same ownership-checked session model every human-facing cart/
checkout/payment endpoint already uses, obtained by first calling
POST /commerce/session (itself just create_session(), the same function
POST /session already calls for a human session). Two independent
credentials, two independent claims: "this is an authorized machine
client" and "this client owns this cart" -- neither is skipped for the
other.

The external AI's requested_amount_paise is exactly as untrusted here as
it is on POST /payments/create -- AgentGuard (services/agentguard/
evaluate.py) recomputes the authoritative amount from live product prices
regardless of what this route receives, and that recompute is the only
value that ever reaches Razorpay (AD-03/AD-04)."""

import logging

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection

from apps.api.auth import require_machine_client, require_session
from apps.api.db import get_connection
from apps.api.schemas.commerce import (
    AddMachineCartItemRequest,
    CartOut,
    ConfirmationOut,
    CreateMachinePaymentRequest,
    CreateMachineSessionRequest,
    CreateMachineSessionResponse,
    MachinePaymentAllowOut,
    MachinePaymentBlockOut,
    ProductOut,
    SearchResponse,
)
from services.catalog import search as catalog_search
from services.cart import service as cart_service
from services.checkout import service as checkout_service
from services.payments import service as payments_service
from services.session.service import SessionContext, create_session

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/commerce", tags=["machine-commerce"],
    dependencies=[Depends(require_machine_client)],
)


def _get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def get_create_order():
    """Same override point as apps/api/routes/payments.py's own
    get_create_order -- overridden in tests via app.dependency_overrides so
    routine tests never touch the real Razorpay network. Deliberately a
    second function with an identical body rather than an import of
    payments.py's version: FastAPI resolves `Depends(...)` identity by the
    callable object itself, and importing the other module's private
    function would couple this route's test overrides to that module's,
    which is not a business-logic duplication concern -- it's one line
    that reads the same real razorpay_client.create_order either way."""
    from services.payments import razorpay_client

    return razorpay_client.create_order


def _handle_commerce_errors(fn, *args, **kwargs):
    """Same exception-to-HTTP-status mapping apps/api/routes/{cart,
    checkout,payments}.py already each maintain their own copy of --
    combined here because a single /commerce/cart/{id}/pay call can raise
    any exception class from any of the three underlying service modules.
    This maps HTTP status codes; it does not re-decide anything the
    underlying service already decided."""
    try:
        return fn(*args, **kwargs)
    except cart_service.CartNotFoundError:
        raise HTTPException(status_code=404, detail="cart not found")
    except cart_service.CartOwnershipError:
        raise HTTPException(status_code=403, detail="this cart does not belong to this session")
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
    except checkout_service.CartEmptyError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except checkout_service.CartNotReadyError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except checkout_service.StockUnavailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except checkout_service.ConfirmationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except checkout_service.ConfirmationOwnershipError:
        raise HTTPException(status_code=403, detail="this confirmation does not belong to this session")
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
    except payments_service.RazorpayOrderCreationError as exc:
        # Same "never echo the raw provider/network exception" discipline
        # as apps/api/routes/payments.py's identical branch.
        logger.error("Razorpay order creation failed (machine client): %s", exc, exc_info=True)
        raise HTTPException(
            status_code=502,
            detail="Payment could not be started right now. Please try again shortly.",
        )


# --- catalog discovery (read-only) -----------------------------------------


@router.get("/products", response_model=SearchResponse)
def machine_search_products(
    category: str | None = None,
    brand: str | None = None,
    max_price_paise: int | None = None,
    color: str | None = None,
    exclude_color: str | None = None,
    available_only: bool = False,
    conn: Connection = Depends(_get_db),
) -> SearchResponse:
    """Deliberately exposes only the filters services.catalog.search.
    search_products already implements -- no free-text `query` parameter,
    because that would mean adding new catalog search logic, not reusing
    it (task's own audit-first instruction: "do not duplicate business
    logic... if an existing service already provides the required
    operation, do not invent a new one")."""
    rows = catalog_search.search_products(
        conn, category=category, brand=brand, max_price_paise=max_price_paise,
        color=color, exclude_color=exclude_color, available_only=available_only,
    )
    products = [ProductOut.from_row(row) for row in rows]
    return SearchResponse(count=len(products), results=products)


@router.get("/products/{product_id}", response_model=ProductOut)
def machine_get_product(product_id: str, conn: Connection = Depends(_get_db)) -> ProductOut:
    row = catalog_search.get_product(conn, product_id)
    if row is None or not row["active"]:
        raise HTTPException(status_code=404, detail="product not found")
    return ProductOut.from_row(row)


# --- session issuance --------------------------------------------------


@router.post("/session", response_model=CreateMachineSessionResponse)
def machine_create_session(
    request: CreateMachineSessionRequest | None = None,
    conn: Connection = Depends(_get_db),
) -> CreateMachineSessionResponse:
    """Same create_session() every human POST /session call uses -- an
    external AI buyer is, structurally, a guest customer of this API (the
    same guest-checkout model docs/architecture-decisions.md AD-09
    describes), gated one layer earlier by require_machine_client above.
    No second session table, no second token scheme."""
    request = request or CreateMachineSessionRequest()
    raw_token, context = create_session(conn, name=request.name, email=request.email)
    return CreateMachineSessionResponse(session_id=context.id, token=raw_token)


# --- cart / confirmation / payment (session-owned) ----------------------


@router.post("/cart", response_model=CartOut)
def machine_create_cart(
    session: SessionContext = Depends(require_session),
    conn: Connection = Depends(_get_db),
) -> CartOut:
    cart = _handle_commerce_errors(cart_service.create_cart, conn, session.id)
    return CartOut.model_validate(cart)


@router.post("/cart/{cart_id}/items", response_model=CartOut)
def machine_add_cart_item(
    cart_id: str,
    request: AddMachineCartItemRequest,
    session: SessionContext = Depends(require_session),
    conn: Connection = Depends(_get_db),
) -> CartOut:
    """product_id is validated against the real catalog, and price is
    resolved server-side from products.price_paise, by cart_service.add_item
    itself -- there is no field on AddMachineCartItemRequest an external AI
    could use to submit a price, exactly like the human-facing endpoint."""
    cart = _handle_commerce_errors(
        cart_service.add_item,
        conn,
        cart_id=cart_id,
        session_id=session.id,
        product_id=request.product_id,
        variant=request.variant,
        quantity=request.quantity,
    )
    return CartOut.model_validate(cart)


@router.post("/cart/{cart_id}/confirm", response_model=ConfirmationOut)
def machine_confirm_cart(
    cart_id: str,
    session: SessionContext = Depends(require_session),
    conn: Connection = Depends(_get_db),
) -> ConfirmationOut:
    """Same services.checkout.service.create_confirmation() the human
    flow's POST /checkout/{cart_id}/confirm calls -- approved_amount_paise
    is read from the live, server-recomputed cart total, never from
    anything this route receives (there is no request body here, same as
    the human endpoint)."""
    confirmation = _handle_commerce_errors(
        checkout_service.create_confirmation, conn, cart_id=cart_id, session_id=session.id,
    )
    return ConfirmationOut.model_validate(confirmation)


@router.post("/cart/{cart_id}/pay")
def machine_pay(
    cart_id: str,
    request: CreateMachinePaymentRequest,
    session: SessionContext = Depends(require_session),
    conn: Connection = Depends(_get_db),
    create_order=Depends(get_create_order),
) -> MachinePaymentAllowOut | MachinePaymentBlockOut:
    """The one endpoint in this file that can move money -- and it moves
    money by calling services.payments.service.create_payment() (Day 6's
    "the only door", AD-02) exactly as apps/api/routes/payments.py's own
    POST /payments/create does. `cart_id` is accepted in the URL for a
    machine client's own clarity/logging, but create_payment() itself
    resolves the session's CURRENT cart server-side (cart_service.
    get_current_cart) exactly as the human-facing route already does --
    this route does not use the URL path parameter to select which cart is
    charged, so a mismatched cart_id cannot be used to target a different
    cart than the one this session actually owns.

    Every field on the response is copied from the real create_payment()
    result dict, or trivially derived from two of its own fields
    (razorpay_called, difference_paise -- see apps/api/schemas/commerce.py's
    module docstring). Nothing here re-derives a decision or a check."""
    current_cart = cart_service.get_current_cart(conn, session.id)
    if current_cart is None or cart_id != current_cart["id"]:
        raise HTTPException(status_code=404, detail="cart not found for this session")

    result = _handle_commerce_errors(
        payments_service.create_payment,
        conn,
        session_id=session.id,
        requested_amount_paise=request.requested_amount_paise,
        idempotency_ref=request.idempotency_ref,
        create_order=create_order,
    )

    if result["decision"] == "ALLOW":
        return MachinePaymentAllowOut(
            order_id=result["order_id"],
            amount_paise=result["amount_paise"],
            currency=result["currency"],
            checks=result["checks"],
            requested_amount_paise=result["requested_amount_paise"],
        )

    requested = result["requested_amount_paise"]
    expected = result["expected_amount_paise"]
    return MachinePaymentBlockOut(
        checks=result["checks"],
        reasons=result["reasons"],
        expected_amount_paise=expected,
        requested_amount_paise=requested,
        difference_paise=(abs(requested - expected) if requested is not None else None),
    )
