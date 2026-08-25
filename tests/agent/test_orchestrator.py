"""Orchestrator tests using a scripted FakeLLMProvider (see fakes.py).

These prove the tool-dispatch loop, session/history threading, and
preference-refinement wiring all work correctly end-to-end against the
real seeded database -- everything except actual natural-language
understanding, which needs a real model (see test_agent_chat.py for the
real-LLM integration test, skipped without ANTHROPIC_API_KEY).
"""

from services.agent.orchestrator import SessionStore, run_turn
from tests.agent.fakes import FakeLLMProvider, text_response, tool_call_response


def test_single_turn_search_returns_real_products(db_connection):
    llm = FakeLLMProvider([
        tool_call_response("search_products", {
            "category": None, "brand": "Nike", "max_price_rupees": None,
            "color": None, "excluded_color": None, "use_case": None,
            "available_only": None,
        }),
        text_response("The Nike Air Run is a great daily trainer."),
    ])
    store = SessionStore()

    result = run_turn(
        llm=llm, conn=db_connection, session_store=store,
        session_id=None, user_message="Show me Nike shoes",
    )

    assert result.reply == "The Nike Air Run is a great daily trainer."
    assert len(result.products) == 1
    assert result.products[0]["name"] == "Nike Air Run"
    assert result.session_id  # a session id was generated


def test_session_id_persists_and_history_accumulates_across_turns(db_connection):
    store = SessionStore()

    llm1 = FakeLLMProvider([tool_call_response("search_products", {}), text_response("turn 1")])
    result1 = run_turn(
        llm=llm1, conn=db_connection, session_store=store,
        session_id=None, user_message="running shoes",
    )

    llm2 = FakeLLMProvider([tool_call_response("search_products", {}), text_response("turn 2")])
    result2 = run_turn(
        llm=llm2, conn=db_connection, session_store=store,
        session_id=result1.session_id, user_message="not black",
    )

    assert result2.session_id == result1.session_id
    # The second call's message history must include the first turn.
    second_call_messages = llm2.calls[0]["messages"]
    roles_and_texts = [
        (m["role"], m["content"]) for m in second_call_messages if isinstance(m["content"], str)
    ]
    assert ("user", "running shoes") in roles_and_texts
    assert ("user", "not black") in roles_and_texts


def test_preference_refinement_narrows_results_turn_by_turn(db_connection):
    """initial query -> add excluded color -> add brand -> search again,
    each turn actually re-querying the real catalog with updated filters."""
    store = SessionStore()

    # Turn 1: running shoes under Rs 5,000 -> 3 products
    llm1 = FakeLLMProvider([
        tool_call_response("search_products", {
            "category": "running_shoes", "max_price_rupees": 5000,
            "brand": None, "color": None, "excluded_color": None,
            "use_case": None, "available_only": None,
        }),
        text_response("Here are three options."),
    ])
    r1 = run_turn(llm=llm1, conn=db_connection, session_store=store,
                   session_id=None, user_message="running shoes under 5000")
    assert {p["name"] for p in r1.products} == {"Nike Air Run", "Adidas Runner", "Puma Velocity"}

    # Turn 2: same session, exclude black -> still 3 (none are black anyway,
    # but proves the filter is actually re-applied, not cached from turn 1)
    llm2 = FakeLLMProvider([
        tool_call_response("search_products", {
            "category": "running_shoes", "max_price_rupees": 5000,
            "excluded_color": "black", "brand": None, "color": None,
            "use_case": None, "available_only": None,
        }),
        text_response("None of those are black."),
    ])
    r2 = run_turn(llm=llm2, conn=db_connection, session_store=store,
                   session_id=r1.session_id, user_message="I don't want black")
    assert {p["name"] for p in r2.products} == {"Nike Air Run", "Adidas Runner", "Puma Velocity"}

    # Turn 3: same session, add brand=Nike -> narrows to 1
    llm3 = FakeLLMProvider([
        tool_call_response("search_products", {
            "category": "running_shoes", "brand": "Nike",
            "max_price_rupees": 5000, "excluded_color": "black",
            "color": None, "use_case": None, "available_only": None,
        }),
        text_response("Here's the Nike option."),
    ])
    r3 = run_turn(llm=llm3, conn=db_connection, session_store=store,
                   session_id=r2.session_id, user_message="show me Nike")
    assert {p["name"] for p in r3.products} == {"Nike Air Run"}

    # All three turns shared one session.
    assert r1.session_id == r2.session_id == r3.session_id


def test_loop_terminates_gracefully_if_model_never_stops_calling_tools(db_connection):
    """MAX_TOOL_ITERATIONS guard: a model that keeps calling tools forever
    must not hang the request."""
    from services.agent.orchestrator import MAX_TOOL_ITERATIONS

    llm = FakeLLMProvider([
        tool_call_response("search_products", {}, call_id=f"call_{i}")
        for i in range(MAX_TOOL_ITERATIONS + 2)
    ])
    store = SessionStore()

    result = run_turn(
        llm=llm, conn=db_connection, session_store=store,
        session_id=None, user_message="anything",
    )

    assert result.reply  # some fallback message, not an exception
    assert len(llm.calls) == MAX_TOOL_ITERATIONS


def test_get_product_tool_call_surfaces_that_single_product(db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = %s", ("Running Bottle",))
        (product_id,) = cur.fetchone()

    llm = FakeLLMProvider([
        tool_call_response("get_product", {"product_id": str(product_id)}),
        text_response("Here's that bottle."),
    ])
    store = SessionStore()

    result = run_turn(
        llm=llm, conn=db_connection, session_store=store,
        session_id=None, user_message="tell me about that bottle",
    )
    assert len(result.products) == 1
    assert result.products[0]["name"] == "Running Bottle"


def test_session_store_get_or_create_generates_and_reuses_ids():
    store = SessionStore()

    new_id, history = store.get_or_create(None)
    assert new_id
    assert history == []

    store.save(new_id, [{"role": "user", "content": "hi"}])
    same_id, history2 = store.get_or_create(new_id)
    assert same_id == new_id
    assert history2 == [{"role": "user", "content": "hi"}]

    # An unknown session_id is treated as a fresh session under that id,
    # not silently redirected to a different one.
    unknown_id, history3 = store.get_or_create("nonexistent-session-id")
    assert unknown_id == "nonexistent-session-id"
    assert history3 == []
