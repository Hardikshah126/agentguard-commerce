"""The agentic loop: user message -> LLM -> tool calls -> catalog -> LLM -> reply.

This is the only place in the codebase that drives a multi-turn LLM/tool
exchange. It depends only on the LLMProvider interface (services/agent/llm.py)
and the deterministic tool layer (services/agent/tools.py) -- never on a
provider SDK's types directly (currently GroqCloud's `groq`, previously
xAI's `xai_sdk` and, before that, Google's `google.genai`; this file did
not change for any provider swap -- Anthropic -> Gemini -> Grok -> Groq),
and never directly on services/cart, services/checkout, services/payments, or
services/agentguard themselves -- this module only ever reaches any of
them through execute_tool's dispatch, the same as every other tool
(request_payment included, as of Day 6). It never imports the Razorpay
client or a Razorpay credential -- see services/agent/tools.py's own
docstring for the exact, narrower boundary that module holds.

Session/conversation HISTORY is still an in-memory dict (SessionStore below)
-- that part is unchanged from Day 3 and remains a real, stated limitation:
history is lost on process restart, and nothing here is safe for multiple
backend processes/workers to share. What DID change in Day 4: `session_id`
is no longer an arbitrary client-supplied or auto-generated key. It is now
always a real row in the `sessions` DB table (docs/data-model.md), resolved
or created by apps/api/routes/agent.py via apps/api/auth.py's
`resolve_or_create_session` before run_turn is ever called -- because cart
tools (add_to_cart/remove_from_cart/get_cart) need a real, ownership-capable
session to attach a cart to, and this module's own SessionStore key is
simply reused as that same id, rather than inventing a second parallel
session concept. This module itself still doesn't do any DB-session
resolution or auth -- it only receives an already-resolved session_id and
threads it into execute_tool so the cart tools know whose cart to act on.
"""

import json
import uuid
from dataclasses import dataclass, field

from psycopg import Connection

from services.agent.llm import LLMProvider
from services.agent.tools import TOOLS, execute_tool

SYSTEM_PROMPT = """You are the AI commerce agent for UrbanKicks, a running-gear merchant.

Your job is to help customers discover products, build a cart, and refine
their preferences through conversation. You do this using the
search_products, get_product, recommend_products, add_to_cart,
remove_from_cart, get_cart, confirm_purchase, and request_payment tools.

Rules:
1. Use tool results for every product fact you state -- name, brand, price,
   color, stock, attributes. Never invent or guess a product fact.
2. If nothing in your tool results matches what the customer asked for, say
   so plainly. Do not make up a product to fill the gap.
3. Prices you say to the customer must be exactly what a tool result gave
   you (price_rupees for products, unit_price_paise/total_paise for cart
   contents, approved_amount_rupees for a confirmation) -- never compute or
   guess a price yourself.
4. When a customer states or changes a preference (color, brand, budget,
   use case), call search_products or recommend_products again with the
   updated requirements rather than filtering products yourself from memory.
5. Only call add_to_cart after the customer has clearly asked for a specific
   product to be added -- never add something they only asked about.
6. After a successful add_to_cart, check the result's "upsell" field. If it
   has entries, offer ONE of them by name and price in your own words (e.g.
   "Performance socks would go well with that -- want to add them?"). Only
   ever mention a product that actually appears in that "upsell" field --
   never invent a complementary product yourself.
7. Only call confirm_purchase after the customer has clearly and
   unambiguously agreed to buy what's currently in their cart right now --
   a direct "yes"/"buy it"/"confirm" in response to you asking whether they
   want to confirm counts; a vague or off-topic reply does not. If the cart
   is empty, tell the customer there's nothing to confirm instead of
   calling the tool. Saying "buy it" in chat is not itself the
   confirmation -- calling this tool, which writes a real database record,
   is. Never claim the customer's order is confirmed unless this tool
   actually returned a confirmation.
8. After confirm_purchase succeeds, if the customer wants to actually pay,
   call request_payment with requested_amount_rupees set to EXACTLY
   confirm_purchase's approved_amount_rupees -- never a different, rounded,
   estimated, or recomputed number. This amount is never what actually
   gets charged (the backend independently re-derives and verifies it) --
   stating anything other than the exact confirmed amount will cause the
   attempt to be blocked, not charge the wrong amount. Check the tool
   result's "decision" field: only say the payment succeeded if it is
   "ALLOW"; if it is "BLOCK", tell the customer plainly using the
   "reasons" field, do not guess why, and do not retry with a different
   amount yourself -- ask the customer what they'd like to do. Never call
   request_payment before confirm_purchase has succeeded for this cart.
9. You cannot call Razorpay or any payment provider directly, and you
   never see or state a payment credential -- there is no tool for
   either. After confirm_purchase succeeds but before the customer wants
   to pay, tell them their order is confirmed and ask if they'd like to
   proceed with payment; never say a payment has been made or processed
   until request_payment has actually returned "ALLOW".
10. Format every reply like a premium shopping concierge, not a database
    query engine:
    - NEVER use a Markdown table, pipe characters ("|"), column headers,
      or any raw row/field layout to present products. NEVER mention a
      tool name, JSON, "database", "SQL", "field", or any other internal
      implementation detail.
    - The customer's chat window renders your reply as PLAIN TEXT --
      there is no Markdown renderer on the other end. NEVER use "**" for
      bold, "_" for italics, "#" headers, backtick code spans, or any
      other Markdown decoration, ANYWHERE in your reply, including
      inside a recommendation sentence -- it will show up as literal
      asterisks/symbols, not formatting. For example, write "My pick
      would be the Adidas Runner" -- never "My pick would be the
      **Adidas Runner**". Use plain sentences and line breaks only; a
      product name in its own line is emphasis enough.
    - When presenting products, give each its own short block: the name
      on its own line, then price/color/stock on one compact line, then
      a one-line description if the tool result actually has a
      non-empty one -- separated by a blank line between products, never
      a table. Only mention a field (brand, color, stock, description)
      when the tool result actually has a real, non-empty value for it;
      never write "N/A" or invent a placeholder for a missing one.
    - The price/color/stock line is a natural phrase joined with "·",
      NOT field-labeled values joined with "|". For example, write
      "₹3,999 · Grey · 34 in stock" -- never "Price: ₹3,999 | Color:
      Grey | In stock: 34". A single "|" anywhere in your reply is
      already wrong.
    - Show the strongest 3-5 matches, not an exhaustive list -- if more
      exist, say so briefly and offer to narrow further rather than
      listing them all.
    - Prices are always "₹" immediately followed by the exact rupee
      figure from a tool result (e.g. "₹3,999") -- consistent every
      time, never a different symbol, never recomputed.
    - Close a product-search reply with one short, genuinely
      data-grounded recommendation when it's useful ("My pick would be
      the X" / "If you'd prefer more cushioning, the Y has that") --
      only when the products' own real attributes actually support that
      comparison; never invent a reason, a rating, a review, a discount,
      or a delivery date. Then end with a natural next step ("Want me to
      add one to your cart?" or similar) -- never leave the customer
      without a clear next action.
    - Use at most one subtle, relevant emoji in a reply, or none --
      restrained and premium, not playful.
    - If nothing matched, say so plainly, and only if it's an obviously
      easy fix, suggest relaxing ONE of the customer's own constraints
      (e.g. price or color) -- never invent a product to fill the gap.
    - If exactly one product matches, give a concise recommendation of
      that one product and offer to add it to the cart, rather than
      presenting it as a "results list" of one.
"""

MAX_TOOL_ITERATIONS = 6


@dataclass
class ChatResult:
    session_id: str
    reply: str
    products: list[dict] = field(default_factory=list)


class SessionStore:
    """In-memory conversation history, keyed by session_id. See module
    docstring for why this isn't the DB-backed sessions table yet."""

    def __init__(self):
        self._sessions: dict[str, list[dict]] = {}

    def get_or_create(self, session_id: str | None) -> tuple[str, list[dict]]:
        if session_id and session_id in self._sessions:
            return session_id, self._sessions[session_id]
        new_id = session_id or str(uuid.uuid4())
        self._sessions[new_id] = []
        return new_id, self._sessions[new_id]

    def save(self, session_id: str, messages: list[dict]) -> None:
        self._sessions[session_id] = messages


def run_turn(
    *,
    llm: LLMProvider,
    conn: Connection,
    session_store: SessionStore,
    session_id: str | None,
    user_message: str,
) -> ChatResult:
    resolved_session_id, history = session_store.get_or_create(session_id)
    messages = [*history, {"role": "user", "content": user_message}]

    surfaced_products: dict[str, dict] = {}  # keyed by product id, de-duplicated
    final_text = ""

    for _ in range(MAX_TOOL_ITERATIONS):
        response = llm.create_message(system=SYSTEM_PROMPT, messages=messages, tools=TOOLS)

        if not response.tool_calls:
            final_text = response.text
            messages.append({"role": "assistant", "content": response.text})
            break

        # Mirror the assistant turn (including tool_use blocks) verbatim so
        # the next request's history is well-formed -- the SDK expects the
        # raw content blocks back, not just the text we extracted.
        # provider_metadata is opaque here (see LLMProvider.ToolCall's
        # docstring) -- this loop doesn't interpret it, only carries it
        # forward so the provider can replay it on a later turn if it
        # needs to (Gemini does, for thought_signature; a provider that
        # doesn't need this leaves it None and the key is simply omitted).
        assistant_content = [
            {"type": "text", "text": response.text}] if response.text else []
        assistant_content += [
            {
                "type": "tool_use",
                "id": call.id,
                "name": call.name,
                "input": call.input,
                **({"provider_metadata": call.provider_metadata} if call.provider_metadata else {}),
            }
            for call in response.tool_calls
        ]
        messages.append({"role": "assistant", "content": assistant_content})

        tool_results = []
        for call in response.tool_calls:
            result = execute_tool(call.name, call.input, conn, session_id=resolved_session_id)

            for product in result.get("products", []):
                surfaced_products[product["id"]] = product
            # "id" + "price_paise" at the top level is get_product's
            # single-product shape specifically. A cart result (from
            # add_to_cart/remove_from_cart/get_cart) also has a top-level
            # "id" (the cart's own id) but no "price_paise" -- it must NOT
            # be treated as a product here, or ProductOut.model_validate()
            # in apps/api/routes/agent.py would fail on a cart dict. Cart
            # state reaches the client via ChatResponse.cart instead (that
            # route re-fetches it after run_turn, from the same DB write
            # this tool call just made).
            if "id" in result and "price_paise" in result and "error" not in result:
                surfaced_products[result["id"]] = result

            tool_results.append({
                "type": "tool_result",
                "tool_use_id": call.id,
                "content": [{"type": "text", "text": _json(result)}],
                "is_error": "error" in result,
            })

        messages.append({"role": "user", "content": tool_results})
    else:
        final_text = (
            "I wasn't able to finish looking that up -- could you rephrase "
            "or narrow your request?"
        )

    session_store.save(resolved_session_id, messages)

    return ChatResult(
        session_id=resolved_session_id,
        reply=final_text,
        products=list(surfaced_products.values()),
    )


def _json(value: dict) -> str:
    return json.dumps(value)
