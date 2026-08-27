"""LLM provider abstraction.

One concrete provider (Google's Gemini) sits behind a small interface so
the orchestrator (services/agent/orchestrator.py) and the rest of the
application never import the `google.genai` package or any Gemini-specific
types directly -- they only see the normalized dataclasses below. This is
what "keep the provider behind a small service abstraction" means in
practice: swapping providers means writing one new class here, not touching
the tool-dispatch loop, the tool schemas, or the API route. (This project
switched from Anthropic's Claude to Gemini after the initial Day 3 build
specifically to prove that boundary holds -- nothing outside this file
changed to make that swap.)

Nothing in this module, or anywhere in services/agent/, imports Razorpay
credentials or the Razorpay client -- see docs/architecture.md's AI section
("The model must not handle: Payment authorization ... The AI must never
have direct access to the Razorpay secret key") and the module docstring in
services/payments/__init__.py.
"""

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from google import genai
from google.genai import types as genai_types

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
    # Gemini uses this for a "thought_signature" tying a function call to
    # the model's internal reasoning state; a provider that doesn't need
    # anything like this (Anthropic didn't) simply leaves it None.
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


def _translate_schema(schema: object) -> object:
    """Convert this project's tool-argument schemas (see
    services/agent/tools.py's TOOLS) into the JSON Schema style Gemini's
    `parameters_json_schema` is documented to expect.

    Two concrete differences handled here:
      1. Optional fields are written here as `"type": ["string", "null"]`
         (a plain JSON Schema type-array). Gemini's own documented
         examples express the same thing as
         `"anyOf": [{"type": "string"}, {"type": "null"}]` -- so that's
         what gets sent on the wire.
      2. `strict` and `additionalProperties` are dropped. Gemini's schema
         is a documented *subset* of OpenAPI and doesn't need either key --
         and critically, dropping them from the wire schema does not weaken
         this app's actual safety guarantees: services/agent/tools.py's
         Pydantic models re-validate every tool call's arguments
         independently of whatever the provider does or doesn't enforce
         (see that module's docstring -- this was already true before
         Gemini existed, for the exact same reason).

    tools.py's TOOLS list itself is never modified -- this function is the
    entire translation, called only from this module.
    """
    if not isinstance(schema, dict):
        return schema

    translated: dict = {}
    for key, value in schema.items():
        if key in ("strict", "additionalProperties"):
            continue
        if key == "properties" and isinstance(value, dict):
            translated["properties"] = {
                name: _translate_schema(prop) for name, prop in value.items()
            }
        elif key == "type" and isinstance(value, list):
            non_null_types = [t for t in value if t != "null"]
            if "null" in value and len(non_null_types) == 1:
                translated["anyOf"] = [{"type": non_null_types[0]}, {"type": "null"}]
            elif len(value) == 1:
                translated["type"] = value[0]
            else:
                translated["anyOf"] = [{"type": t} for t in value]
        else:
            translated[key] = value
    return translated


def _translate_tools(tools: list[dict]) -> list[genai_types.Tool]:
    declarations = [
        genai_types.FunctionDeclaration(
            name=tool["name"],
            description=tool["description"],
            parameters_json_schema=_translate_schema(tool["input_schema"]),
        )
        for tool in tools
    ]
    return [genai_types.Tool(function_declarations=declarations)]


def _translate_messages(messages: list[dict]) -> list[genai_types.Content]:
    """Convert this app's internal message history into Gemini `Content`
    objects. Gemini's Content.role is documented (google.genai.types.Content:
    "Must be either 'user' or 'model'") as accepting only those two values --
    a function-response turn is still `role="user"` (the Part itself, not
    the Content role, is what carries `from_function_response`). This
    project's provider previously sent `role="tool"` for that turn; it went
    unnoticed because gemini-2.5-flash's backend tolerated the undocumented
    value, but gemini-3.6-flash enforces the documented contract strictly
    and rejects it outright with 400 INVALID_ARGUMENT ("Role 'tool' is not
    supported"). `role="user"` is the fix, not a new discovery about
    gemini-3.6-flash specifically -- it's what the SDK's own type contract
    already said "user"/"model" meant.

    A function result is addressed by the function *name*, not the call id
    our internal format tracks (`tool_use_id`) -- so this function keeps a
    running id->name map built from each assistant turn's tool_use blocks
    as it walks the history in order, exactly mirroring how the ids were
    assigned when the tool call was first made.
    """
    contents: list[genai_types.Content] = []
    call_id_to_name: dict[str, str] = {}

    for message in messages:
        role = message["role"]
        content = message["content"]

        if isinstance(content, str):
            gemini_role = "user" if role == "user" else "model"
            contents.append(genai_types.Content(
                role=gemini_role,
                parts=[genai_types.Part.from_text(text=content)],
            ))
            continue

        if role == "assistant":
            parts = []
            for block in content:
                if block["type"] == "text":
                    parts.append(genai_types.Part.from_text(text=block["text"]))
                elif block["type"] == "tool_use":
                    call_id_to_name[block["id"]] = block["name"]
                    part = genai_types.Part.from_function_call(
                        name=block["name"], args=block["input"],
                    )
                    # Gemini requires the thought_signature on a replayed
                    # function_call part to match the one it originally
                    # returned, or later calls fail with 400
                    # INVALID_ARGUMENT ("Function call is missing a
                    # thought_signature") -- discovered against the real
                    # API, not documented clearly beforehand. See
                    # ToolCall.provider_metadata's docstring.
                    signature = (block.get("provider_metadata") or {}).get(
                        "thought_signature"
                    )
                    if signature is not None:
                        part.thought_signature = signature
                    parts.append(part)
            contents.append(genai_types.Content(role="model", parts=parts))
            continue

        if role == "user":
            parts = []
            for block in content:
                if block.get("type") != "tool_result":
                    continue
                name = call_id_to_name.get(block["tool_use_id"], "unknown_tool")
                raw_text = block["content"][0]["text"]
                try:
                    payload = json.loads(raw_text)
                except (TypeError, ValueError):
                    payload = {"result": raw_text}
                if not isinstance(payload, dict):
                    payload = {"result": payload}
                parts.append(genai_types.Part.from_function_response(
                    name=name, response=payload,
                ))
            contents.append(genai_types.Content(role="user", parts=parts))

    return contents


class GeminiLLMProvider(LLMProvider):
    """The one LLM provider this project uses. Reads credentials from
    Settings, not from an argument, so nothing upstream of this class can
    accidentally pass it the wrong key -- there is exactly one place
    GEMINI_API_KEY is read.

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
        self._client: genai.Client | None = None

    def _client_and_model(self) -> tuple[genai.Client, str]:
        if self._client is None:
            settings = get_settings()
            if not settings.gemini_api_key:
                raise RuntimeError(
                    "GEMINI_API_KEY is not configured. Set it in .env "
                    "(see .env.example)."
                )
            self._client = genai.Client(api_key=settings.gemini_api_key)
        settings = get_settings()
        model = self._model_override or settings.gemini_model
        return self._client, model

    def create_message(
        self,
        *,
        system: str,
        messages: list[dict],
        tools: list[dict],
    ) -> LLMResponse:
        client, model = self._client_and_model()

        response = client.models.generate_content(
            model=model,
            contents=_translate_messages(messages),
            config=genai_types.GenerateContentConfig(
                system_instruction=system,
                tools=_translate_tools(tools),
                # Manual loop only -- see services/agent/orchestrator.py.
                # Automatic function calling only ever triggers for raw
                # Python-callable tools, which this app never passes, but
                # disabling it explicitly removes any doubt.
                automatic_function_calling=genai_types.AutomaticFunctionCallingConfig(
                    disable=True,
                ),
            ),
        )

        candidate = response.candidates[0] if response.candidates else None
        parts = candidate.content.parts if candidate and candidate.content else []
        text = "\n".join(part.text for part in parts if part.text)

        # Iterate `parts` directly rather than the response.function_calls
        # convenience property: that property returns bare FunctionCall
        # objects, dropping the enclosing Part's thought_signature, which
        # must be captured and replayed on later turns (see
        # _translate_messages and ToolCall.provider_metadata).
        tool_calls = []
        for index, part in enumerate(parts):
            if part.function_call is None:
                continue
            call = part.function_call
            provider_metadata = (
                {"thought_signature": part.thought_signature}
                if part.thought_signature is not None
                else None
            )
            tool_calls.append(ToolCall(
                id=call.id or f"{call.name}_{index}",
                name=call.name,
                input=dict(call.args or {}),
                provider_metadata=provider_metadata,
            ))

        stop_reason = "tool_use" if tool_calls else "end_turn"

        return LLMResponse(text=text, tool_calls=tool_calls, stop_reason=stop_reason)
