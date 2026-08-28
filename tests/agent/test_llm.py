"""Tests for the Groq LLMProvider implementation itself --
services/agent/llm.py. Covers what's specific to this provider: lazy
credential loading, the two translation layers (tool schema -> Groq's
OpenAI-compatible tool dict, internal message history -> Groq message
dicts) that let services/agent/orchestrator.py and services/agent/tools.py
stay completely unaware Groq is the provider behind LLMProvider, and
create_message()'s own response-parsing logic (exercised via a fake groq
client injected directly into a GroqLLMProvider instance, so no real
network call or GROQ_API_KEY is needed).

None of these tests call the real Groq API -- see
tests/api/test_agent_chat.py for the real end-to-end integration tests
(skipped without GROQ_API_KEY).
"""

import json

import pytest

from services.agent.llm import (
    GroqLLMProvider,
    LLMResponse,
    ToolCall,
    _translate_messages,
    _translate_tools,
)
from services.agent.tools import TOOLS


# --- Lazy configuration (mirrors the pre-existing GeminiLLMProvider
# behavior this replaces -- see the provider-swap reports in git history)


def test_construction_never_raises_without_groq_api_key():
    """Must not raise at __init__ time -- constructed by a FastAPI
    dependency (apps/api/routes/agent.py), and a missing key must surface
    as a 503 from the route's error handling, not break dependency
    resolution or app startup."""
    provider = GroqLLMProvider()
    assert provider is not None


def test_create_message_raises_runtime_error_without_key(monkeypatch):
    """Patches services.agent.llm's own `get_settings` reference to a
    Settings instance built with `_env_file=None` -- this environment's
    real .env may have a real GROQ_API_KEY in it (this test must still
    exercise the missing-key path regardless), and monkeypatch.delenv
    alone would not be enough: pydantic-settings re-reads the .env file
    directly, not just os.environ, so deleting the env var doesn't hide a
    value that's actually written in .env."""
    import services.agent.llm as llm_module
    from apps.api.config import Settings

    monkeypatch.setattr(llm_module, "get_settings", lambda: Settings(_env_file=None))

    provider = GroqLLMProvider()
    with pytest.raises(RuntimeError, match="GROQ_API_KEY"):
        provider.create_message(
            system="test", messages=[{"role": "user", "content": "hi"}], tools=[],
        )


def test_create_message_error_never_leaks_key_in_message(monkeypatch):
    """Credential non-leakage: the RuntimeError's own text must never
    accidentally include the (here, absent) key value -- only the fixed,
    safe instruction to configure it."""
    import services.agent.llm as llm_module
    from apps.api.config import Settings

    monkeypatch.setattr(llm_module, "get_settings", lambda: Settings(_env_file=None))
    provider = GroqLLMProvider()
    try:
        provider.create_message(system="test", messages=[{"role": "user", "content": "hi"}], tools=[])
    except RuntimeError as exc:
        assert str(exc) == "GROQ_API_KEY is not configured. Set it in .env (see .env.example)."


# --- Tool schema translation ----------------------------------------------


def test_translate_tools_produces_one_openai_style_tool_per_declaration():
    groq_tools = _translate_tools(TOOLS)
    assert len(groq_tools) == len(TOOLS) == 8
    for t in groq_tools:
        assert t["type"] == "function"
        assert "name" in t["function"]
        assert "description" in t["function"]
        assert "parameters" in t["function"]
    names = {t["function"]["name"] for t in groq_tools}
    assert names == {
        "search_products", "get_product", "recommend_products",
        "add_to_cart", "remove_from_cart", "get_cart", "confirm_purchase",
        "request_payment",
    }


def test_translate_tools_preserves_the_real_search_products_schema_shape():
    """Every field search_products declares must still be present after
    translation -- this is the concrete check that tools.py's schema
    (which this change must not modify) survives translation intact.
    Unlike Gemini, Groq's `parameters` is forwarded completely unchanged
    (no anyOf rewrite needed -- standard JSON Schema natively supports
    `"type": ["string", "null"]`, and additionalProperties is a real,
    documented JSON Schema keyword Groq's API accepts as-is)."""
    groq_tools = _translate_tools(TOOLS)
    search = next(t for t in groq_tools if t["function"]["name"] == "search_products")
    schema = search["function"]["parameters"]

    # Identity, not just equality -- proves no copy/rewrite happened.
    assert schema is next(t["input_schema"] for t in TOOLS if t["name"] == "search_products")
    assert set(schema["properties"].keys()) == {
        "category", "brand", "max_price_rupees", "color",
        "excluded_color", "use_case", "available_only",
    }
    assert schema["properties"]["max_price_rupees"]["type"] == ["number", "null"]
    assert schema["additionalProperties"] is False
    # No price/amount/stock/currency-override field was introduced by
    # translation -- same safety-boundary check as
    # tests/agent/test_tools.py, re-run against the translated schema.
    assert "price" not in schema["properties"]
    assert "amount" not in schema["properties"]
    assert "stock" not in schema["properties"]


def test_translate_tools_drops_empty_required_list_for_zero_argument_tools():
    """Regression test for a real bug found during Phase 2 live
    verification: Groq's API rejected get_cart's schema
    ({"properties": {}, "required": []}) with 400 "'required' present
    but 'properties' is missing". An empty required list is a semantic
    no-op in JSON Schema, so dropping it changes no actual constraint --
    tools.py's TOOLS list itself is never modified (this is purely
    provider-side, confirmed by checking the ORIGINAL dict is untouched)."""
    groq_tools = _translate_tools(TOOLS)
    get_cart = next(t for t in groq_tools if t["function"]["name"] == "get_cart")
    confirm_purchase = next(t for t in groq_tools if t["function"]["name"] == "confirm_purchase")

    assert "required" not in get_cart["function"]["parameters"]
    assert "required" not in confirm_purchase["function"]["parameters"]
    assert get_cart["function"]["parameters"]["properties"] == {}

    original_get_cart_schema = next(t["input_schema"] for t in TOOLS if t["name"] == "get_cart")
    assert original_get_cart_schema["required"] == [], (
        "tools.py's own schema must be completely untouched by translation"
    )


def test_translate_tools_sets_strict_flag_from_the_tool_schema():
    """tools.py's TOOLS all declare "strict": True at the top level.
    Groq's FunctionDefinition has a real, documented `strict` field
    (confirmed by reading the installed SDK's own generated types) that
    maps onto it directly -- unlike Gemini, nothing here needs to drop it."""
    groq_tools = _translate_tools(TOOLS)
    assert all(t["function"]["strict"] is True for t in groq_tools), (
        "every tool in TOOLS declares strict: True -- none should be lost in translation"
    )


def test_translate_tools_defaults_strict_to_false_when_absent():
    groq_tools = _translate_tools([
        {"name": "x", "description": "d", "input_schema": {"type": "object", "properties": {}}},
    ])
    assert groq_tools[0]["function"]["strict"] is False


# --- Message history translation ------------------------------------------


def test_translate_messages_plain_user_turn():
    messages = _translate_messages([{"role": "user", "content": "hello"}])
    assert messages == [{"role": "user", "content": "hello"}]


def test_translate_messages_assistant_text_uses_assistant_role():
    messages = _translate_messages([
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello there"},
    ])
    assert messages[1] == {"role": "assistant", "content": "hello there"}


def test_translate_messages_tool_use_and_tool_result_round_trip():
    """The tricky part: a tool_result block only carries tool_use_id --
    unlike Gemini, Groq addresses a tool result by that SAME id directly
    (ChatCompletionToolMessageParam.tool_call_id), not by the function
    name, so no id->name lookup table is needed here at all (contrast
    with the Gemini-era version of this test, which had to resolve the
    function name from the preceding assistant turn)."""
    messages = [
        {"role": "user", "content": "find shoes"},
        {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "call_1", "name": "search_products", "input": {"brand": "Nike"}},
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "call_1",
                    "content": [{"type": "text", "text": '{"count": 1, "products": []}'}],
                    "is_error": False,
                },
            ],
        },
    ]
    groq_messages = _translate_messages(messages)

    assert groq_messages[1]["role"] == "assistant"
    assert "content" not in groq_messages[1]  # no text in this turn -- see the dedicated test below
    assert len(groq_messages[1]["tool_calls"]) == 1
    call = groq_messages[1]["tool_calls"][0]
    assert call["id"] == "call_1"
    assert call["type"] == "function"
    assert call["function"]["name"] == "search_products"
    assert json.loads(call["function"]["arguments"]) == {"brand": "Nike"}

    assert groq_messages[2] == {
        "role": "tool",
        "tool_call_id": "call_1",
        "content": '{"count": 1, "products": []}',
    }


def test_translate_messages_multiple_tool_calls_in_one_assistant_turn():
    """Groq (OpenAI-compatible) supports parallel tool calls: two
    tool_use blocks in one assistant turn -> one assistant message with
    TWO entries in tool_calls; the matching two tool_result blocks -> two
    SEPARATE role="tool" messages (ChatCompletionToolMessageParam.tool_call_id
    is a single string field, not a list, so each result is its own
    message)."""
    messages = [
        {"role": "user", "content": "find shoes and check my cart"},
        {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "call_1", "name": "search_products", "input": {}},
                {"type": "tool_use", "id": "call_2", "name": "get_cart", "input": {}},
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result", "tool_use_id": "call_1",
                    "content": [{"type": "text", "text": '{"count": 0, "products": []}'}],
                    "is_error": False,
                },
                {
                    "type": "tool_result", "tool_use_id": "call_2",
                    "content": [{"type": "text", "text": '{"items": []}'}],
                    "is_error": False,
                },
            ],
        },
    ]
    groq_messages = _translate_messages(messages)

    assert len(groq_messages[1]["tool_calls"]) == 2
    assert [c["id"] for c in groq_messages[1]["tool_calls"]] == ["call_1", "call_2"]

    tool_results = [m for m in groq_messages if m["role"] == "tool"]
    assert len(tool_results) == 2
    assert {m["tool_call_id"] for m in tool_results} == {"call_1", "call_2"}


def test_translate_messages_assistant_turn_with_text_and_tool_calls():
    """An assistant turn can carry both a text block and a tool_use block
    (a model narrating while it calls a tool) -- both must survive
    translation onto the same message dict."""
    messages = [
        {"role": "user", "content": "hi"},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "Let me check that."},
                {"type": "tool_use", "id": "call_1", "name": "get_cart", "input": {}},
            ],
        },
    ]
    groq_messages = _translate_messages(messages)
    assert groq_messages[1]["content"] == "Let me check that."
    assert len(groq_messages[1]["tool_calls"]) == 1


# --- create_message() response parsing, via a fake groq client -----------
#
# No real network call and no GROQ_API_KEY needed: a fake client with the
# same shape as groq.Groq (client.chat.completions.create(...) ->
# response.choices[0].message.content/.tool_calls) is injected directly
# into provider._client, bypassing _client_and_model()'s lazy-construction
# branch entirely (it only runs when self._client is None).


class _FakeFunction:
    def __init__(self, name: str, arguments: str):
        self.name = name
        self.arguments = arguments


class _FakeToolCall:
    def __init__(self, id: str, name: str, arguments: str):
        self.id = id
        self.function = _FakeFunction(name, arguments)


class _FakeMessage:
    def __init__(self, content: str | None = None, tool_calls: list | None = None):
        self.content = content
        self.tool_calls = tool_calls


class _FakeChoice:
    def __init__(self, message: _FakeMessage):
        self.message = message


class _FakeGroqResponse:
    def __init__(self, message: _FakeMessage):
        self.choices = [_FakeChoice(message)]


class _FakeCompletionsNamespace:
    def __init__(self, response: _FakeGroqResponse):
        self._response = response
        self.last_create_kwargs: dict | None = None

    def create(self, **kwargs) -> _FakeGroqResponse:
        self.last_create_kwargs = kwargs
        return self._response


class _FakeChatNamespace:
    def __init__(self, response: _FakeGroqResponse):
        self.completions = _FakeCompletionsNamespace(response)


class _FakeGroqClient:
    def __init__(self, response: _FakeGroqResponse):
        self.chat = _FakeChatNamespace(response)


def _provider_with_fake_response(message: _FakeMessage) -> GroqLLMProvider:
    provider = GroqLLMProvider()
    provider._client = _FakeGroqClient(_FakeGroqResponse(message))  # bypasses credential/client construction
    return provider


def test_create_message_normal_text_response_no_tool_calls():
    provider = _provider_with_fake_response(_FakeMessage(content="Here are some shoes."))
    result = provider.create_message(system="sys", messages=[{"role": "user", "content": "hi"}], tools=[])
    assert result == LLMResponse(text="Here are some shoes.", tool_calls=[], stop_reason="end_turn")


def test_create_message_empty_text_response():
    provider = _provider_with_fake_response(_FakeMessage(content=None))
    result = provider.create_message(system="sys", messages=[{"role": "user", "content": "hi"}], tools=[])
    assert result.text == ""
    assert result.tool_calls == []
    assert result.stop_reason == "end_turn"


def test_create_message_single_tool_call_generation():
    fake_message = _FakeMessage(
        content=None,
        tool_calls=[_FakeToolCall("call_1", "search_products", '{"brand": "Nike"}')],
    )
    provider = _provider_with_fake_response(fake_message)
    result = provider.create_message(system="sys", messages=[{"role": "user", "content": "find nike"}], tools=[])

    assert result.stop_reason == "tool_use"
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0] == ToolCall(id="call_1", name="search_products", input={"brand": "Nike"})


def test_create_message_multiple_tool_calls_generation():
    fake_message = _FakeMessage(
        content=None,
        tool_calls=[
            _FakeToolCall("call_1", "search_products", "{}"),
            _FakeToolCall("call_2", "get_cart", "{}"),
        ],
    )
    provider = _provider_with_fake_response(fake_message)
    result = provider.create_message(system="sys", messages=[{"role": "user", "content": "hi"}], tools=[])

    assert len(result.tool_calls) == 2
    assert [tc.name for tc in result.tool_calls] == ["search_products", "get_cart"]


def test_create_message_malformed_tool_arguments_degrade_to_empty_dict():
    """Documented directly on the installed SDK's own
    ChatCompletionMessageToolCall.Function.arguments field: "the model
    does not always generate valid JSON... Validate the arguments in
    your code." If Groq ever returns a malformed arguments string, this
    must not crash the request -- it degrades to an empty input dict,
    which tools.py's own Pydantic validation then rejects cleanly as a
    tool-result error (execute_tool's existing try/except), the same
    well-handled path a genuinely-incomplete tool call already takes. It
    must never raise json.JSONDecodeError up through the orchestrator
    into an unhandled 500."""
    fake_message = _FakeMessage(
        content=None,
        tool_calls=[_FakeToolCall("call_1", "search_products", "{not valid json")],
    )
    provider = _provider_with_fake_response(fake_message)
    result = provider.create_message(system="sys", messages=[{"role": "user", "content": "hi"}], tools=[])

    assert result.tool_calls[0].input == {}


def test_create_message_unknown_tool_name_passes_through_unvalidated():
    """This module's job is translation, not tool-name validation --
    services/agent/tools.py's execute_tool() is the single place an
    unrecognized name is actually rejected (raises ValueError, caught by
    execute_tool's own handler and turned into a safe {"error": ...} tool
    result). create_message() must not silently drop or crash on a
    tool_call naming something outside TOOLS; it must surface it
    unchanged so the orchestrator's existing dispatch can reject it
    properly."""
    fake_message = _FakeMessage(
        content=None,
        tool_calls=[_FakeToolCall("call_1", "delete_all_products", "{}")],
    )
    provider = _provider_with_fake_response(fake_message)
    result = provider.create_message(system="sys", messages=[{"role": "user", "content": "hi"}], tools=[])

    assert result.tool_calls[0].name == "delete_all_products"


def test_create_message_provider_metadata_stays_none_for_groq():
    """Groq's tool_calls[i].id is a stable, self-contained identifier
    that needs no companion opaque state replayed later (contrast with
    Gemini's thought_signature) -- provider_metadata is simply never set."""
    fake_message = _FakeMessage(content=None, tool_calls=[_FakeToolCall("call_1", "get_cart", "{}")])
    provider = _provider_with_fake_response(fake_message)
    result = provider.create_message(system="sys", messages=[{"role": "user", "content": "hi"}], tools=[])

    assert result.tool_calls[0].provider_metadata is None


def test_create_message_passes_system_prompt_as_first_message():
    provider = _provider_with_fake_response(_FakeMessage(content="ok"))
    provider.create_message(system="You are a helpful assistant.", messages=[{"role": "user", "content": "hi"}], tools=[])

    sent_messages = provider._client.chat.completions.last_create_kwargs["messages"]
    assert sent_messages[0] == {"role": "system", "content": "You are a helpful assistant."}


def test_create_message_multi_turn_history_all_translated_in_order():
    """A full multi-turn history (user -> assistant+tool_use -> tool
    result -> user) must be translated in order and passed through
    unchanged as `messages` -- this is what lets a tool result be
    "replayed" correctly on the next turn."""
    provider = _provider_with_fake_response(_FakeMessage(content="Here you go."))
    history = [
        {"role": "user", "content": "find shoes"},
        {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "call_1", "name": "search_products", "input": {}}],
        },
        {
            "role": "user",
            "content": [{
                "type": "tool_result", "tool_use_id": "call_1",
                "content": [{"type": "text", "text": "{}"}], "is_error": False,
            }],
        },
    ]
    provider.create_message(system="sys", messages=history, tools=[])

    sent_messages = provider._client.chat.completions.last_create_kwargs["messages"]
    assert [m["role"] for m in sent_messages] == ["system", "user", "assistant", "tool"]


def test_create_message_omits_tools_kwarg_when_no_tools_given():
    provider = _provider_with_fake_response(_FakeMessage(content="ok"))
    provider.create_message(system="sys", messages=[{"role": "user", "content": "hi"}], tools=[])

    assert provider._client.chat.completions.last_create_kwargs["tools"] is None
