"""Tests for the Gemini LLMProvider implementation itself --
services/agent/llm.py. Covers what's specific to this provider: lazy
credential loading, and the two translation layers (tool schema ->
Gemini FunctionDeclaration, internal message history -> Gemini Content)
that let services/agent/orchestrator.py and services/agent/tools.py stay
completely unaware Gemini is the provider behind LLMProvider.

None of these tests call the real Gemini API -- see
tests/api/test_agent_chat.py for the real end-to-end integration tests
(skipped without GEMINI_API_KEY).
"""

import pytest

from services.agent.llm import (
    GeminiLLMProvider,
    _translate_messages,
    _translate_schema,
    _translate_tools,
)
from services.agent.tools import TOOLS


# --- Lazy configuration (mirrors the pre-existing AnthropicLLMProvider
# behavior this replaces -- see docs/architecture-decisions.md AD in the
# provider-swap report) --------------------------------------------------

def test_construction_never_raises_without_gemini_api_key():
    """Must not raise at __init__ time -- constructed by a FastAPI
    dependency (apps/api/routes/agent.py), and a missing key must surface
    as a 503 from the route's error handling, not break dependency
    resolution or app startup."""
    provider = GeminiLLMProvider()
    assert provider is not None


def test_create_message_raises_runtime_error_without_key(monkeypatch):
    """Patches services.agent.llm's own `get_settings` reference to a
    Settings instance built with `_env_file=None` -- this environment's
    real .env may have a real GEMINI_API_KEY in it (this test must still
    exercise the missing-key path regardless), and monkeypatch.delenv
    alone would not be enough: pydantic-settings re-reads the .env file
    directly, not just os.environ, so deleting the env var doesn't hide a
    value that's actually written in .env."""
    import services.agent.llm as llm_module
    from apps.api.config import Settings

    monkeypatch.setattr(llm_module, "get_settings", lambda: Settings(_env_file=None))

    provider = GeminiLLMProvider()
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        provider.create_message(
            system="test", messages=[{"role": "user", "content": "hi"}], tools=[],
        )


# --- Tool schema translation ----------------------------------------------

def test_translate_schema_converts_nullable_type_array_to_any_of():
    schema = {"type": ["string", "null"], "description": "a field"}
    translated = _translate_schema(schema)
    assert translated == {
        "anyOf": [{"type": "string"}, {"type": "null"}],
        "description": "a field",
    }


def test_translate_schema_leaves_single_type_unchanged():
    schema = {"type": "string", "description": "a field"}
    assert _translate_schema(schema) == schema


def test_translate_schema_drops_strict_and_additional_properties():
    schema = {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    }
    translated = _translate_schema(schema)
    assert "additionalProperties" not in translated
    assert "strict" not in translated


def test_translate_schema_recurses_into_properties():
    schema = {
        "type": "object",
        "properties": {
            "max_price_rupees": {"type": ["number", "null"]},
            "product_id": {"type": "string"},
        },
    }
    translated = _translate_schema(schema)
    assert translated["properties"]["max_price_rupees"] == {
        "anyOf": [{"type": "number"}, {"type": "null"}]
    }
    assert translated["properties"]["product_id"] == {"type": "string"}


def test_translate_tools_produces_one_gemini_tool_with_all_declarations():
    gemini_tools = _translate_tools(TOOLS)
    assert len(gemini_tools) == 1
    declarations = gemini_tools[0].function_declarations
    assert {d.name for d in declarations} == {
        "search_products", "get_product", "recommend_products",
        "add_to_cart", "remove_from_cart", "get_cart", "confirm_purchase",
        "request_payment",
    }
    for declaration in declarations:
        # Every real tool schema in this app must survive translation
        # without raising and without a top-level "strict"/
        # "additionalProperties" key reaching the wire format.
        assert "strict" not in declaration.parameters_json_schema
        assert "additionalProperties" not in declaration.parameters_json_schema


def test_translate_tools_preserves_the_real_search_products_schema_shape():
    """Every field search_products declares must still be present after
    translation -- this is the concrete check that tools.py's schema (which
    this change must not modify) survives translation intact."""
    gemini_tools = _translate_tools(TOOLS)
    search = next(
        d for d in gemini_tools[0].function_declarations
        if d.name == "search_products"
    )
    properties = search.parameters_json_schema["properties"]
    assert set(properties.keys()) == {
        "category", "brand", "max_price_rupees", "color",
        "excluded_color", "use_case", "available_only",
    }
    # No price/amount/stock/currency-override field was introduced by
    # translation -- same safety-boundary check as
    # tests/agent/test_tools.py, re-run against the translated schema.
    assert "price" not in properties
    assert "amount" not in properties
    assert "stock" not in properties


# --- Message history translation ------------------------------------------

def test_translate_messages_plain_user_turn():
    contents = _translate_messages([{"role": "user", "content": "hello"}])
    assert len(contents) == 1
    assert contents[0].role == "user"
    assert contents[0].parts[0].text == "hello"


def test_translate_messages_assistant_text_uses_model_role():
    contents = _translate_messages([
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello there"},
    ])
    assert contents[1].role == "model"
    assert contents[1].parts[0].text == "hello there"


def test_translate_messages_tool_use_and_tool_result_round_trip():
    """The tricky part: a tool_result block only carries tool_use_id, but
    Gemini's function_response needs the function NAME -- this must be
    resolved from the preceding assistant turn's tool_use block, matching
    how services/agent/orchestrator.py actually constructs history."""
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
    contents = _translate_messages(messages)

    assert contents[1].role == "model"
    assert contents[1].parts[0].function_call.name == "search_products"
    assert contents[1].parts[0].function_call.args == {"brand": "Nike"}

    # role="user", not "tool" -- google.genai.types.Content.role is
    # documented as accepting only "user"/"model"; a function response is
    # still a "user" Content whose Part happens to be a function_response,
    # not a distinct third role. gemini-2.5-flash silently tolerated the
    # undocumented "tool" value; gemini-3.6-flash rejects it with 400
    # INVALID_ARGUMENT (the bug this test now guards against regressing).
    assert contents[2].role == "user"
    function_response = contents[2].parts[0].function_response
    assert function_response.name == "search_products"  # resolved via call_1, not left as an id
    assert function_response.response == {"count": 1, "products": []}


def test_translate_messages_multiple_tool_results_in_one_turn_all_use_user_role():
    """Gemini's own documented multi-function-calling pattern: several
    function_response Parts inside a SINGLE Content(role="user"), not one
    Content per result -- matches how orchestrator.py appends every
    result from one turn's tool_calls as one combined user message."""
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
    contents = _translate_messages(messages)

    assert contents[2].role == "user"
    assert len(contents[2].parts) == 2
    assert contents[2].parts[0].function_response.name == "search_products"
    assert contents[2].parts[1].function_response.name == "get_cart"
