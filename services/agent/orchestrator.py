"""The agentic loop: user message -> LLM -> tool calls -> catalog -> LLM -> reply.

This is the only place in the codebase that drives a multi-turn LLM/tool
exchange. It depends only on the LLMProvider interface (services/agent/llm.py)
and the deterministic tool layer (services/agent/tools.py) -- never on a
provider SDK's types directly (currently Gemini's `google.genai`; this file
did not change when the provider was swapped from Anthropic), and never on
anything in services/payments or services/checkout (those tools don't exist
yet; see docs/implementation-plan.md Day 3 scope limits).

Session/conversation state is an in-memory dict, not the `sessions` DB table
from docs/data-model.md. That table (and the real bearer-token auth model in
docs/security.md section 2) is deliberately deferred: it exists to protect
cart/checkout ownership, and there is no cart yet for it to protect. Building
it now would be unused infrastructure. This is a conscious simplification,
not an oversight -- and a real limitation worth stating plainly: history is
lost on process restart, and nothing here is safe for multiple backend
processes/workers to share. Both are fine for a single-process Day 3 demo
and must be revisited (persisted sessions, real ownership checks) once
checkout gives session identity something to actually protect.
"""

import json
import uuid
from dataclasses import dataclass, field

from psycopg import Connection

from services.agent.llm import LLMProvider
from services.agent.tools import TOOLS, execute_tool

SYSTEM_PROMPT = """You are the AI commerce agent for UrbanKicks, a running-gear merchant.

Your job is to help customers discover products, understand their options,
and refine their preferences through conversation. You do this using the
search_products, get_product, and recommend_products tools.

Rules:
1. Use tool results for every product fact you state -- name, brand, price,
   color, stock, attributes. Never invent or guess a product fact.
2. If nothing in your tool results matches what the customer asked for, say
   so plainly. Do not make up a product to fill the gap.
3. Prices you say to the customer must be exactly what a tool result gave
   you (price_rupees) -- never compute or guess a price yourself.
4. When a customer states or changes a preference (color, brand, budget,
   use case), call search_products or recommend_products again with the
   updated requirements rather than filtering products yourself from memory.
5. You cannot add anything to a cart, check out, or take any payment action
   -- those tools do not exist yet. If a customer wants to buy something,
   tell them checkout is coming soon; do not pretend to complete a purchase.
6. Keep responses conversational and concise. Mention 2-4 products at a
   time, not an exhaustive dump of every search result.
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
            result = execute_tool(call.name, call.input, conn)

            for product in result.get("products", []):
                surfaced_products[product["id"]] = product
            if "id" in result and "error" not in result:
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
