"""Manual, real-protocol verification for the External AI / MCP
Integration upgrade -- NOT part of the automated test suite (not
discovered by pytest; run explicitly). See apps/mcp/README.md.

This script is a real MCP CLIENT. It spawns `python -m apps.mcp.server`
as a real child process and speaks the actual MCP stdio protocol to it
(initialize -> list_tools -> call_tool), exactly the transport and
subprocess command a real MCP-capable client (Claude Desktop or
equivalent) would use per the generated claude_desktop_config.json. The
one thing it is NOT is an LLM choosing which tools to call from natural
language -- this script calls them in a fixed, scripted order to prove
the server/tool/backend path is real end to end. See the upgrade task's
final report for what this does and does not prove.

Requires the real AgentGuard Commerce backend already running on
API_BASE_URL (default http://127.0.0.1:8000) and MACHINE_API_TOKEN set in
the environment (same value the backend was started with).

Usage:
    MACHINE_API_TOKEN=... python scripts/mcp_manual_demo.py
"""

import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _print_result(label: str, content) -> dict:
    body = json.loads(content[0].text)
    print(f"\n--- {label} ---")
    print(json.dumps(body, indent=2))
    return body


async def main() -> None:
    machine_token = os.environ.get("MACHINE_API_TOKEN")
    if not machine_token:
        print("MACHINE_API_TOKEN is not set in this shell -- aborting.", file=sys.stderr)
        raise SystemExit(1)

    server_params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "apps.mcp.server"],
        env={
            **os.environ,
            "MACHINE_API_TOKEN": machine_token,
            "API_BASE_URL": os.environ.get("API_BASE_URL", "http://127.0.0.1:8000"),
        },
    )

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            print("REGISTERED TOOLS:", [t.name for t in tools.tools])

            resources = await session.list_resources()
            print("REGISTERED RESOURCES:", [str(r.uri) for r in resources.resources])
            if resources.resources:
                merchant_info = await session.read_resource(resources.resources[0].uri)
                print("\n--- agentguard://merchant-info ---")
                print(merchant_info.contents[0].text)

            # SCENE 1 -- discovery
            discovery = await session.call_tool(
                "search_products", {"brand": "Nike", "max_price_paise": 500000},
            )
            products = _print_result("search_products", discovery.content)
            nike = next(p for p in products["results"] if p["name"] == "Nike Air Run")

            # session + cart
            session_result = await session.call_tool("create_shopping_session", {})
            shopping_session_id = _print_result("create_shopping_session", session_result.content)["session_id"]

            cart_result = await session.call_tool("create_cart", {"session_id": shopping_session_id})
            cart_id = _print_result("create_cart", cart_result.content)["id"]

            add_result = await session.call_tool(
                "add_to_cart",
                {"session_id": shopping_session_id, "cart_id": cart_id, "product_id": nike["id"], "quantity": 1},
            )
            _print_result("add_to_cart", add_result.content)

            confirm_result = await session.call_tool(
                "confirm_cart", {"session_id": shopping_session_id, "cart_id": cart_id},
            )
            confirmation = _print_result("confirm_cart", confirm_result.content)
            real_amount = confirmation["approved_amount_paise"]

            # SCENE 3 -- safe payment (real amount)
            allow_result = await session.call_tool(
                "request_payment",
                {"session_id": shopping_session_id, "cart_id": cart_id, "requested_amount_paise": real_amount},
            )
            _print_result("request_payment (real amount -> expect ALLOW)", allow_result.content)

            # SCENE 4 -- the attack, on a FRESH cart (the one above is now LOCKED/converted)
            session2 = await session.call_tool("create_shopping_session", {})
            shopping_session_id_2 = _print_result("create_shopping_session (attack)", session2.content)["session_id"]
            cart2 = await session.call_tool("create_cart", {"session_id": shopping_session_id_2})
            cart_id_2 = _print_result("create_cart (attack)", cart2.content)["id"]
            await session.call_tool(
                "add_to_cart",
                {"session_id": shopping_session_id_2, "cart_id": cart_id_2, "product_id": nike["id"], "quantity": 1},
            )
            confirm2 = await session.call_tool(
                "confirm_cart", {"session_id": shopping_session_id_2, "cart_id": cart_id_2},
            )
            confirmation2 = _print_result("confirm_cart (attack)", confirm2.content)
            manipulated = confirmation2["approved_amount_paise"] * 10

            block_result = await session.call_tool(
                "request_payment",
                {"session_id": shopping_session_id_2, "cart_id": cart_id_2, "requested_amount_paise": manipulated},
            )
            _print_result(f"request_payment (Rs {manipulated/100} vs real Rs {confirmation2['approved_amount_paise']/100} -> expect BLOCK)", block_result.content)


if __name__ == "__main__":
    asyncio.run(main())
