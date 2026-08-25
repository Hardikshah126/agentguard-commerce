"""LLM provider abstraction.

One concrete provider (Anthropic's Claude) sits behind a small interface so
the orchestrator (services/agent/orchestrator.py) and the rest of the
application never import the `anthropic` package or any Anthropic-specific
types directly -- they only see the normalized dataclasses below. This is
what "keep the provider behind a small service abstraction" means in
practice: swapping providers means writing one new class here, not touching
the tool-dispatch loop, the tool schemas, or the API route.

Nothing in this module, or anywhere in services/agent/, imports Razorpay
credentials or the Razorpay client -- see docs/architecture.md's AI section
("The model must not handle: Payment authorization ... The AI must never
have direct access to the Razorpay secret key") and the module docstring in
services/payments/__init__.py.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import anthropic

from apps.api.config import get_settings


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class LLMResponse:
    """Normalized response: never anthropic.types.Message, so callers never
    need to know which provider produced it."""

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
        """`messages` and `tools` are already in the provider's native wire
        format (Anthropic Messages API shape) -- this project has exactly
        one provider, so there is no cross-provider message format to
        normalize on the way in, only on the way out (LLMResponse)."""
        raise NotImplementedError


class AnthropicLLMProvider(LLMProvider):
    """The one LLM provider this project uses. Reads credentials from
    Settings, not from an argument, so nothing upstream of this class can
    accidentally pass it the wrong key -- there is exactly one place
    ANTHROPIC_API_KEY is read.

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
        self._client: anthropic.Anthropic | None = None

    def _client_and_model(self) -> tuple[anthropic.Anthropic, str]:
        if self._client is None:
            settings = get_settings()
            if not settings.anthropic_api_key:
                raise RuntimeError(
                    "ANTHROPIC_API_KEY is not configured. Set it in .env "
                    "(see .env.example)."
                )
            self._client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
        settings = get_settings()
        model = self._model_override or settings.anthropic_model
        return self._client, model

    def create_message(
        self,
        *,
        system: str,
        messages: list[dict],
        tools: list[dict],
    ) -> LLMResponse:
        client, model = self._client_and_model()
        response = client.messages.create(
            model=model,
            max_tokens=2048,
            system=system,
            messages=messages,
            tools=tools,
        )

        text_parts = [block.text for block in response.content if block.type == "text"]
        tool_calls = [
            ToolCall(id=block.id, name=block.name, input=block.input)
            for block in response.content
            if block.type == "tool_use"
        ]

        return LLMResponse(
            text="\n".join(text_parts),
            tool_calls=tool_calls,
            stop_reason=response.stop_reason,
        )
