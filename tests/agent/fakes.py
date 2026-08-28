"""A scripted LLMProvider test double.

Used to test the orchestrator's tool-dispatch loop, session handling, and
the /agent/chat endpoint deterministically -- without GROQ_API_KEY.
This proves the wiring (tool execution against the real DB, argument
validation, history threading, response assembly); it is explicitly NOT a
substitute for testing real natural-language understanding, which needs an
actual model. See tests/agent/test_orchestrator.py and
tests/api/test_agent_chat.py for where that distinction is called out.
"""

from services.agent.llm import LLMProvider, LLMResponse, ToolCall


class FakeLLMProvider(LLMProvider):
    def __init__(self, script: list[LLMResponse]):
        self._script = list(script)
        self.calls: list[dict] = []  # every create_message call, for assertions

    def create_message(self, *, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse:
        self.calls.append({"system": system, "messages": messages, "tools": tools})
        if not self._script:
            raise AssertionError("FakeLLMProvider script exhausted -- add more scripted responses")
        return self._script.pop(0)


class FailingLLMProvider(LLMProvider):
    """Simulates a live provider-side failure (rate limit, deprecated
    model, transient outage) rather than a scripted response -- used to
    test apps/api/routes/agent.py's handling of a provider error
    surfacing from create_message (currently groq.APIError, the base
    class every error the installed Groq SDK raises derives from;
    originally reproduced against the live Gemini API when
    gemini-2.5-flash returned a 404 "no longer available to new users",
    Day 4 audit finding B1 -- the underlying provider changed twice
    since, the finding and its regression coverage did not). Raises the
    exact exception instance given, so a test can assert on the specific
    provider error shape it's guarding against."""

    def __init__(self, exc: Exception):
        self._exc = exc

    def create_message(self, *, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse:
        raise self._exc


def text_response(text: str) -> LLMResponse:
    return LLMResponse(text=text, tool_calls=[], stop_reason="end_turn")


def tool_call_response(name: str, input: dict, call_id: str = "call_1") -> LLMResponse:
    return LLMResponse(
        text="",
        tool_calls=[ToolCall(id=call_id, name=name, input=input)],
        stop_reason="tool_use",
    )
