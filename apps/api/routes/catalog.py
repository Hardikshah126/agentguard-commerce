"""Catalog endpoints: GET /catalog/search and GET /products/{id}.

Public, unauthenticated, per docs/architecture.md section 5's API surface
table -- catalog browsing needs no session (only cart/checkout/payments do,
starting Day 3+). Neither endpoint can move money or accept a price/amount
from the caller; both only ever read from `products` via
services/catalog/search.py.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import Connection

from apps.api.db import get_connection
from apps.api.schemas.catalog import ProductOut, SearchResponse
from services.catalog import search as catalog_search

router = APIRouter(tags=["catalog"])


def _get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


@router.get("/catalog/search", response_model=SearchResponse)
def search_catalog(
    category: str | None = None,
    brand: str | None = None,
    max_price_paise: int | None = Query(default=None, ge=0),
    color: str | None = None,
    exclude_color: str | None = None,
    available_only: bool = False,
    conn: Connection = Depends(_get_db),
) -> SearchResponse:
    rows = catalog_search.search_products(
        conn,
        category=category,
        brand=brand,
        max_price_paise=max_price_paise,
        color=color,
        exclude_color=exclude_color,
        available_only=available_only,
    )
    products = [ProductOut.from_row(row) for row in rows]
    return SearchResponse(count=len(products), results=products)


@router.get("/products/{product_id}", response_model=ProductOut)
def get_product(product_id: str, conn: Connection = Depends(_get_db)) -> ProductOut:
    try:
        uuid.UUID(product_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="product not found")

    row = catalog_search.get_product(conn, product_id)

    # An inactive product is treated identically to a nonexistent one: the
    # customer-facing catalog API never reveals that a delisted product
    # exists at all, rather than returning it with some "unavailable" flag.
    if row is None or not row["active"]:
        raise HTTPException(status_code=404, detail="product not found")

    return ProductOut.from_row(row)
