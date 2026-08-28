"""LLM provider abstraction.

One concrete provider (GroqCloud's Groq) sits behind a small interface so
the orchestrator (services/agent/orchestrator.py) and the rest of the
application never import the `groq` package or any Groq-specific types
directly -- they only see the normalized dataclasses below. This is what
"keep the provider behind a small service abstraction" means in practice:
swapping providers means writing one new class here, not touching the
tool-dispatch loop, the tool schemas, or the API route. (This project has
swapped providers three times now without touching anything outside this
file: Anthropic's Claude -> Google's Gemini after the initial Day 3 build,
Gemini -> xAI's Grok after gemini-2.5-flash was deprecated for this
account, and Grok -> Groq (GroqCloud) after the xAI account itself turned
out to be blocked on account provisioning -- see the git history for all
three migration reports. Groq and Grok are genuinely different products
from different companies; this project uses Groq/GroqCloud.)

Nothing in this module, or anywhere in services/agent/, imports Razorpay
credentials or the Razorpay client -- see docs/architecture.md's AI section
("The model must not handle: Payment authorization ... The AI must never
have direct access to the Razorpay secret key") and the module docstring in
services/payments/__init__.py.
"""

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from groq import Groq

from apps.api.config import get_settings


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict
    # Opaque, provider-specific data that must be threaded back unchanged
    # when this call is replayed in later conversation turns -- the
    # orchestrator never inspects this, only carries it forward (see
    # orchestrator.py's one line that builds the stored tool_use dict).
    # Gemini used this for a "thought_signature" tying a function call to
    # the model's internal reasoning state. Groq's tool_calls[i].id is a
    # stable, self-contained identifier (the OpenAI-compatible
    # tool_call_id convention) that needs no companion state to replay
    # correctly (see _translate_messages below) -- a provider that
    # doesn't need anything like this simply leaves it None, same as
    # Anthropic originally did and Grok also did not need.
    provider_metadata: dict | None = None


@dataclass
class LLMResponse:
    """Normalized response: never a provider-specific response type, so
    callers never need to know which provider produced it."""

    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str | None = None


class LLMProvider(ABC):
    """Implement this to add a provider. The orchestrator only ever talks
    to this interface."""

    @abstractmethod
    def create_message(
        self,
        *,
        system: str,
        messages: list[dict],
        tools: list[dict],
    ) -> LLMResponse:
        """`messages` and `tools` are in this application's own internal
        wire format -- a plain, JSON-serializable shape (role/content
        dicts; tool schemas as name/description/input_schema/strict) that
        services/agent/orchestrator.py and services/agent/tools.py build
        and never change regardless of which provider is behind this
        interface. Translating that internal shape into whatever the
        concrete provider's SDK actually expects, and translating the
        provider's response back into LLMResponse, is entirely this
        method's job -- the orchestrator does not know or care what shape
        the provider's own API wants.
        """
        raise NotImplementedError


def _translate_schema(schema: dict) -> dict:
    """Purely provider-side schema translation for Groq (services/agent/
    tools.py's TOOLS list itself is never modified -- this returns a new
    dict, never mutates the original).

    Almost a pass-through: confirmed by reading the installed SDK's own
    generated types (groq.types.shared_params.function_definition.
    FunctionDefinition), `parameters` is documented as "JSON Schema...
    refer to json-schema.org" -- full, standard JSON Schema, unlike
    Gemini's narrower subset. No anyOf rewrite is needed (standard JSON
    Schema natively supports `"type": ["string", "null"]`, used
    throughout tools.py for optional fields).

    One real exception, discovered live (not documented anywhere found
    beforehand): Groq's schema validator rejects a zero-argument tool's
    `{"properties": {}, "required": []}` with 400 "'required' present but
    'properties' is missing" (observed for get_cart's exact schema).
    `"required": []` is a semantic no-op in JSON Schema -- an empty
    required list and an absent required key mean exactly the same thing
    (nothing is required) -- so dropping it here changes no actual
    constraint; it only avoids the specific shape Groq's validator
    chokes on. Every other tool's `required` list is non-empty and passes
    through completely untouched."""
    if schema.get("required") == []:
        return {key: value for key, value in schema.items() if key != "required"}
    return schema


def _translate_tools(tools: list[dict]) -> list[dict]:
    """Convert this project's tool schemas (services/agent/tools.py's
    TOOLS) into Groq's OpenAI-compatible tool-definition shape:
    `{"type": "function", "function": {"name", "description",
    "parameters", "strict"}}` (confirmed by reading the installed SDK's
    own generated types). `strict`/`additionalProperties` both map
    directly onto real, documented fields on `FunctionDefinition` --
    neither needs to be dropped the way Gemini's schema forced. All of
    these are plain dicts (TypedDict shapes in the SDK, not SDK-specific
    constructor objects) -- Groq's Python SDK needs no tool/message-
    builder helpers at all, unlike Gemini's `genai_types` or Grok's
    `chat_pb2`/`xai_sdk.chat` helpers. See _translate_schema for the one
    real, live-discovered schema adjustment this makes."""
    return [
        {
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": _translate_schema(tool["input_schema"]),
                "strict": bool(tool.get("strict", False)),
            },
        }
        for tool in tools
    ]


def _translate_messages(messages: list[dict]) -> list[dict]:
    """Convert this app's internal message history into Groq's
    OpenAI-compatible message dicts.

    Simpler than either prior provider's translation, confirmed by
    reading the installed SDK's own generated param types
    (groq.types.chat.chat_completion_{assistant,tool}_message_param):

    1. A tool result is addressed by `tool_call_id` (a real field on
       `ChatCompletionToolMessageParam`), exactly like this app's own
       `tool_use_id` -- no id->name lookup table is needed (contrast
       with Gemini's `_translate_messages`, which needed one because
       Gemini's `function_response` addresses by name).
    2. Groq has a genuine, distinct `"tool"` role
       (`ChatCompletionToolMessageParam.role: Literal["tool"]`) -- unlike
       Gemini, where `role="tool"` was never actually a documented/valid
       value (see this project's Gemini-era commit fixing exactly that
       bug) and the real role turned out to be "user" in disguise. Here
       "tool" genuinely is the correct, documented role string.
    3. An assistant turn with tool_calls is a single ordinary dict --
       `ChatCompletionAssistantMessageParam` has a real `tool_calls`
       field alongside `content`, both settable together in one plain
       dict. Contrast with Grok's SDK, where the convenience `assistant()`
       helper could not represent tool_calls at all and a lower-level
       proto type had to be built directly instead -- Groq needs no such
       workaround, because there is no SDK-specific object to work around
       in the first place.
    """
    groq_messages: list[dict] = []

    for message in messages:
        role = message["role"]
        content = message["content"]

        if isinstance(content, str):
            groq_messages.append({"role": role, "content": content})
            continue

        if role == "assistant":
            text_blocks = [block["text"] for block in content if block["type"] == "text"]
            tool_use_blocks = [block for block in content if block["type"] == "tool_use"]

            assistant_message: dict = {"role": "assistant"}
            if text_blocks:
                assistant_message["content"] = text_blocks[0]
            if tool_use_blocks:
                assistant_message["tool_calls"] = [
                    {
                        "id": block["id"],
                        "type": "function",
                        "function": {"name": block["name"], "arguments": json.dumps(block["input"])},
                    }
                    for block in tool_use_blocks
                ]
            groq_messages.append(assistant_message)
            continue

        if role == "user":
            for block in content:
                if block.get("type") != "tool_result":
                    continue
                raw_text = block["content"][0]["text"]
                groq_messages.append({
                    "role": "tool",
                    "tool_call_id": block["tool_use_id"],
                    "content": raw_text,
                })

    return groq_messages


def _parse_tool_arguments(arguments: str) -> dict:
    """Groq's function.arguments is a JSON string the model generated
    (documented directly on groq.types.chat.ChatCompletionMessageToolCall.Function:
    "Note that the model does not always generate valid JSON, and may
    hallucinate parameters not defined by your function schema. Validate
    the arguments in your code before calling your function.") -- this
    must degrade to an empty dict rather than raising
    json.JSONDecodeError up through the orchestrator and out as an
    unhandled 500: services/agent/tools.py's own Pydantic validation
    (execute_tool's existing try/except) already turns a
    missing-required-field input into a clean {"error": ...} tool result
    the model sees and can react to -- this is that same well-handled
    path, not a new one."""
    if not arguments:
        return {}
    try:
        parsed = json.loads(arguments)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


class GroqLLMProvider(LLMProvider):
    """The one LLM provider this project uses. Reads credentials from
    Settings, not from an argument, so nothing upstream of this class can
    accidentally pass it the wrong key -- there is exactly one place
    GROQ_API_KEY is read.

    Credential loading is lazy (first call to create_message, not
    __init__) for the same reason apps/api/db.py's DB connection is lazy:
    this class is constructed by a FastAPI dependency
    (apps/api/routes/agent.py's get_llm_provider), and a missing key must
    surface as a 503 from inside the route's own error handling, not as an
    exception raised during dependency resolution -- which FastAPI does not
    route through the endpoint's try/except at all.
    """

    def __init__(self, model: str | None = None):
        self._model_override = model
        self._client: Groq | None = None

    def _client_and_model(self) -> tuple[Groq, str]:
        if self._client is None:
            settings = get_settings()
            if not settings.groq_api_key:
                raise RuntimeError(
                    "GROQ_API_KEY is not configured. Set it in .env "
                    "(see .env.example)."
                )
            self._client = Groq(api_key=settings.groq_api_key)
        settings = get_settings()
        model = self._model_override or settings.groq_model
        return self._client, model

    def create_message(
        self,
        *,
        system: str,
        messages: list[dict],
        tools: list[dict],
    ) -> LLMResponse:
        client, model = self._client_and_model()

        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": system}, *_translate_messages(messages)],
            tools=_translate_tools(tools) if tools else None,
            # No "automatic function calling" concept exists in Groq's
            # OpenAI-compatible API -- tool_calls are always returned to
            # the caller to execute manually (see
            # services/agent/orchestrator.py's loop), matching every
            # OpenAI-compatible chat-completions API's default behavior;
            # there is no toggle to disable here the way Gemini needed.
        )
        message = response.choices[0].message

        tool_calls = [
            ToolCall(
                id=call.id,
                name=call.function.name,
                input=_parse_tool_arguments(call.function.arguments),
            )
            for call in (message.tool_calls or [])
        ]
        stop_reason = "tool_use" if tool_calls else "end_turn"

        return LLMResponse(text=message.content or "", tool_calls=tool_calls, stop_reason=stop_reason)
