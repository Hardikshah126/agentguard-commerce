"""Public catalog response shapes.

An explicit Pydantic model, not a passthrough of the database row, so the
set of fields the API exposes is a deliberate, reviewable list -- not
whatever happens to be in the `products` table today. See docs/security.md:
"do not expose internal secrets or unnecessary database fields."

`price_paise` stays as integer paise in the API response on purpose (AD-06:
money is paise everywhere in the backend; only the presentation layer --
here, the Next.js frontend -- formats to rupees). The API is not that
presentation layer.
"""

from pydantic import BaseModel


class ProductOut(BaseModel):
    id: str
    name: str
    brand: str | None
    description: str | None
    category: str | None
    price_paise: int
    currency: str
    stock: int
    available: bool
    images: list[str]
    variants: list[dict]
    attributes: dict

    @classmethod
    def from_row(cls, row: dict) -> "ProductOut":
        return cls(
            id=str(row["id"]),
            name=row["name"],
            brand=row["brand"],
            description=row["description"],
            category=row["category"],
            price_paise=row["price_paise"],
            currency=row["currency"],
            stock=row["stock"],
            available=row["stock"] > 0,
            images=row["images"],
            variants=row["variants"],
            attributes=row["metadata"],
        )


class SearchResponse(BaseModel):
    count: int
    results: list[ProductOut]
