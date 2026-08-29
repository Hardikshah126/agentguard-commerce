"""Thin HTTP client for the existing machine-facing commerce API
(apps/api/routes/commerce.py) -- the ONLY module apps/mcp/server.py's MCP
tools are allowed to call. Every method here is a plain HTTP request to a
real /commerce/* route; nothing in this file imports services.*,
razorpay_client, or any database driver, and nothing here computes a
decision, a check result, or a price. The MCP layer is a client of the
existing commerce system, not a second implementation of it.

Async on purpose: apps/mcp/server.py's tool functions run inside FastMCP's
own asyncio event loop (real MCP clients call tools over an async stdio
session), so this client uses httpx.AsyncClient rather than a sync one --
a sync client would either block that event loop on real network I/O, or
(for tests) be unusable with httpx.ASGITransport, which only implements
the async transport interface.

Session model: /commerce/session issues a bearer token exactly like every
other session in this codebase (services/session/service.py's
create_session, reused unmodified by commerce.py). This client keeps that
raw token in memory, keyed by the non-secret session_id UUID it also
returns -- callers of this module (apps/mcp/server.py's MCP tools) only
ever see/pass session_id, never the raw token. This is a deliberate
choice: an MCP tool's arguments and return values are visible in the
calling AI's context/transcript, and a session bearer token is exactly the
kind of value that shouldn't need to round-trip through an LLM's context
just to be handed back on the next call.
"""

from __future__ import annotations

import httpx


class CommerceApiError(Exception):
    """Raised for any non-2xx response from the commerce API. Carries the
    real status code and detail message the backend returned -- callers
    (MCP tools) can let this propagate as a tool error (FastMCP surfaces
    it to the calling AI), since e.g. an unknown cart_id or an expired
    confirmation is a real, useful thing for the AI to be told about."""

    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"commerce API error {status_code}: {detail}")


class UnknownShoppingSessionError(Exception):
    """Raised when a tool is called with a session_id this client never
    issued a token for (e.g. the AI invented one, or the MCP server
    process restarted). Distinct from CommerceApiError because it never
    reaches the network -- there is no token to authenticate with."""


class CommerceClient:
    """One instance per MCP server process. `transport` is the only test
    seam: apps/mcp tests pass an httpx.ASGITransport(app=app) pointed at
    the real FastAPI app in-process; the real Claude-Desktop-launched
    process leaves it None, which makes httpx dial the real base_url over
    the network -- same code path either way."""

    def __init__(self, *, base_url: str, machine_token: str, transport: httpx.AsyncBaseTransport | None = None):
        if not machine_token:
            raise RuntimeError("MACHINE_API_TOKEN is required to construct a CommerceClient")
        self._http = httpx.AsyncClient(
            base_url=base_url,
            transport=transport,
            headers={"X-Machine-Token": machine_token},
            timeout=15.0,
        )
        # session_id (non-secret, returned to the AI) -> raw session bearer
        # token (secret, never returned to the AI). See module docstring.
        self._session_tokens: dict[str, str] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(
        self, method: str, path: str, *,
        session_id: str | None = None, json: dict | None = None, params: dict | None = None,
    ) -> dict | None:
        headers = {}
        if session_id is not None:
            token = self._session_tokens.get(session_id)
            if token is None:
                raise UnknownShoppingSessionError(
                    f"no shopping session for session_id={session_id!r} -- "
                    "call create_shopping_session first"
                )
            headers["Authorization"] = f"Bearer {token}"

        response = await self._http.request(method, path, json=json, params=params, headers=headers)
        if response.status_code >= 400:
            detail = response.text
            try:
                parsed = response.json()
                if isinstance(parsed, dict) and "detail" in parsed:
                    detail = parsed["detail"]
            except ValueError:
                pass
            raise CommerceApiError(response.status_code, str(detail))

        return response.json() if response.content else None

    # --- catalog discovery (no session needed) -----------------------

    async def search_products(
        self, *, category: str | None = None, brand: str | None = None,
        max_price_paise: int | None = None, color: str | None = None,
        exclude_color: str | None = None, available_only: bool | None = None,
    ) -> dict:
        params = {
            k: v for k, v in {
                "category": category, "brand": brand, "max_price_paise": max_price_paise,
                "color": color, "exclude_color": exclude_color, "available_only": available_only,
            }.items() if v is not None
        }
        return await self._request("GET", "/commerce/products", params=params)

    async def get_product(self, product_id: str) -> dict:
        return await self._request("GET", f"/commerce/products/{product_id}")

    # --- session / cart / checkout / payment --------------------------

    async def create_shopping_session(self, *, name: str | None = None, email: str | None = None) -> dict:
        body: dict = {}
        if name is not None:
            body["name"] = name
        if email is not None:
            body["email"] = email
        result = await self._request("POST", "/commerce/session", json=body)
        self._session_tokens[result["session_id"]] = result["token"]
        return {"session_id": result["session_id"]}

    async def create_cart(self, *, session_id: str) -> dict:
        return await self._request("POST", "/commerce/cart", session_id=session_id)

    async def add_to_cart(
        self, *, session_id: str, cart_id: str, product_id: str,
        quantity: int | None = None, variant: dict | None = None,
    ) -> dict:
        body: dict = {"product_id": product_id}
        if quantity is not None:
            body["quantity"] = quantity
        if variant is not None:
            body["variant"] = variant
        return await self._request("POST", f"/commerce/cart/{cart_id}/items", session_id=session_id, json=body)

    async def confirm_cart(self, *, session_id: str, cart_id: str) -> dict:
        return await self._request("POST", f"/commerce/cart/{cart_id}/confirm", session_id=session_id)

    async def request_payment(self, *, session_id: str, cart_id: str, requested_amount_paise: int) -> dict:
        return await self._request(
            "POST", f"/commerce/cart/{cart_id}/pay", session_id=session_id,
            json={"requested_amount_paise": requested_amount_paise},
        )
