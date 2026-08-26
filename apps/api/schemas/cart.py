"""Cart request/response shapes.

AddCartItemRequest deliberately has no price/total/currency field -- there
is nothing for a client to even attempt to inject; the shape itself is the
enforcement, same discipline as apps/api/schemas/catalog.py's ProductOut.
"""

from pydantic import BaseModel


class CartItemOut(BaseModel):
    item_id: str
    product_id: str
    name: str
    brand: str | None
    images: list[str]
    variant: dict
    quantity: int
    unit_price_paise: int
    line_total_paise: int
    attributes: dict


class UpsellCandidateOut(BaseModel):
    product_id: str
    name: str
    brand: str | None
    price_paise: int
    images: list[str]


class CartOut(BaseModel):
    id: str
    status: str
    version: int
    currency: str
    subtotal_paise: int
    total_paise: int
    items: list[CartItemOut]
    upsell: list[UpsellCandidateOut]


class AddCartItemRequest(BaseModel):
    product_id: str
    variant: dict | None = None
    quantity: int | None = None
