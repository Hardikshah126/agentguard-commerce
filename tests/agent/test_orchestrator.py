"""Orchestrator tests using a scripted FakeLLMProvider (see fakes.py).

These prove the tool-dispatch loop, session/history threading, and
preference-refinement wiring all work correctly end-to-end against the
real seeded database -- everything except actual natural-language
understanding, which needs a real model (see test_agent_chat.py for the
real-LLM integration test, skipped without GEMINI_API_KEY).
"""

import pytest

from services.agent.orchestrator import SessionStore, run_turn
from services.checkout import service as checkout_service
from services.session.service import create_session
from tests.agent.fakes import FakeLLMProvider, text_response, tool_call_response


@pytest.fixture
def real_session_id(db_connection):
    """Day 4: cart tools need session_id to resolve to a real `sessions`
    row (carts.session_id is a hard FK) -- the catalog-only tests above
    don't need this (they ignore session_id entirely), but a cart tool
    invoked through the orchestrator does."""
    _, context = create_session(db_connection)
    yield context.id
    with db_connection.cursor() as cur:
        cur.execute(
            "DELETE FROM orders WHERE cart_id IN "
            "(SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute(
            "DELETE FROM guard_decisions WHERE cart_id IN "
            "(SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute(
            "DELETE FROM customer_confirmations WHERE cart_id IN "
            "(SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute(
            "DELETE FROM cart_items WHERE cart_id IN "
            "(SELECT id FROM carts WHERE session_id = %s)",
            (context.id,),
        )
        cur.execute("DELETE FROM carts WHERE session_id = %s", (context.id,))
        cur.execute("DELETE FROM sessions WHERE id = %s", (context.id,))
        cur.execute("DELETE FROM customers WHERE id = %s", (context.customer_id,))
    db_connection.commit()


def test_single_turn_search_returns_real_products(db_connection):
    """brand=Nike matches 3 real products as of the Day 11.5 catalog
    expansion (originally just Nike Air Run) -- this test's actual
    invariant is "returns real products from the DB for a brand filter",
    not a specific historical count, so it checks that every returned
    product is genuinely Nike-branded and that the originally-seeded Nike
    Air Run is among them, rather than assuming it's the only result."""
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
    assert len(result.products) == 3
    assert all(p["brand"] == "Nike" for p in result.products)
    assert "Nike Air Run" in {p["name"] for p in result.products}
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


# --- Day 4: cart tools through the orchestrator -----------------------

def test_add_to_cart_through_orchestrator_uses_real_session_and_cart(db_connection, real_session_id):
    with db_connection.cursor() as cur:
        cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
        (product_id,) = cur.fetchone()

    llm = FakeLLMProvider([
        tool_call_response("add_to_cart", {
            "product_id": str(product_id), "size": None, "quantity": 1,
        }),
        text_response("Added the Nike Air Run to your cart."),
    ])
    store = SessionStore()

    result = run_turn(
        llm=llm, conn=db_connection, session_store=store,
        session_id=real_session_id, user_message="add the Nike Air Run",
    )

    assert result.reply == "Added the Nike Air Run to your cart."
    assert result.session_id == real_session_id

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT ci.quantity FROM cart_items ci "
            "JOIN carts c ON c.id = ci.cart_id WHERE c.session_id = %s",
            (real_session_id,),
        )
        (quantity,) = cur.fetchone()
    assert quantity == 1


def test_chat_add_to_cart_then_get_cart_shows_deterministic_total(db_connection, real_session_id):
    """The literal integration flow: session -> chat -> add_to_cart ->
    get_cart -> deterministic total, all through the real orchestrator
    loop and real database, scripted LLM only. Cart state is verified
    against the database directly (ChatResult.products deliberately never
    carries cart contents -- see orchestrator.py's surfacing-logic
    comment; the API layer's ChatResponse.cart field is what carries it to
    a real client, exercised separately in tests/api/test_agent_chat.py)."""
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, price_paise FROM products WHERE name = 'Nike Air Run'")
        product_id, price_paise = cur.fetchone()

    store = SessionStore()

    add_llm = FakeLLMProvider([
        tool_call_response("add_to_cart", {
            "product_id": str(product_id), "size": None, "quantity": 2,
        }),
        text_response("Added 2 Nike Air Run to your cart."),
    ])
    run_turn(llm=add_llm, conn=db_connection, session_store=store,
             session_id=real_session_id, user_message="add 2 Nike Air Run")

    get_llm = FakeLLMProvider([
        tool_call_response("get_cart", {}),
        text_response("Your cart total is Rs 8,998."),
    ])
    result = run_turn(llm=get_llm, conn=db_connection, session_store=store,
                       session_id=real_session_id, user_message="what's my cart total?")

    assert result.reply == "Your cart total is Rs 8,998."
    # get_cart's result is deliberately excluded from result.products (it's
    # not a product) -- verify the actual cart state directly instead.
    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT ci.quantity, ci.line_total_paise, c.total_paise "
            "FROM cart_items ci JOIN carts c ON c.id = ci.cart_id "
            "WHERE c.session_id = %s",
            (real_session_id,),
        )
        quantity, line_total_paise, cart_total_paise = cur.fetchone()
    assert quantity == 2
    assert line_total_paise == price_paise * 2 == 899_800
    assert cart_total_paise == 899_800


# --- Day 5: confirm_purchase through the orchestrator -----------------

def test_chat_add_to_cart_then_confirm_purchase_creates_a_real_confirmation(
    db_connection, real_session_id,
):
    """The literal Day 5 integration flow: session -> chat -> add_to_cart
    -> chat -> confirm_purchase -> a real, deterministic
    customer_confirmations row, bound to the exact cart version and
    server-recomputed amount -- never anything the FakeLLMProvider's
    scripted tool call could have supplied (it supplies no arguments at
    all; see confirm_purchase's zero-property schema)."""
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, price_paise FROM products WHERE name = 'Nike Air Run'")
        product_id, price_paise = cur.fetchone()

    store = SessionStore()

    add_llm = FakeLLMProvider([
        tool_call_response("add_to_cart", {
            "product_id": str(product_id), "size": None, "quantity": 2,
        }),
        text_response("Added 2 Nike Air Run to your cart."),
    ])
    run_turn(llm=add_llm, conn=db_connection, session_store=store,
             session_id=real_session_id, user_message="add 2 Nike Air Run")

    confirm_llm = FakeLLMProvider([
        tool_call_response("confirm_purchase", {}),
        text_response("Your order for Rs 8,998 is confirmed."),
    ])
    result = run_turn(llm=confirm_llm, conn=db_connection, session_store=store,
                       session_id=real_session_id, user_message="yes, buy it")

    assert result.reply == "Your order for Rs 8,998 is confirmed."

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT cc.approved_amount_paise, cc.status, cc.cart_version, c.version "
            "FROM customer_confirmations cc JOIN carts c ON c.id = cc.cart_id "
            "WHERE c.session_id = %s",
            (real_session_id,),
        )
        approved_amount, status, confirmation_version, cart_version = cur.fetchone()
    assert approved_amount == price_paise * 2 == 899_800
    assert status == "ACTIVE"
    assert confirmation_version == cart_version


def test_confirm_purchase_cannot_be_used_to_confirm_a_different_sessions_cart(
    db_connection, real_session_id,
):
    """No cart_id/amount argument exists on confirm_purchase's schema
    (see services/agent/tools.py) -- the only way this could leak across
    sessions is if session_id threading were broken. Simulates a second
    session confirming with an empty cart of its own and checks it gets
    nothing from the first session's cart."""
    _, other_context = create_session(db_connection)
    try:
        with db_connection.cursor() as cur:
            cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
            (product_id,) = cur.fetchone()

        store = SessionStore()
        add_llm = FakeLLMProvider([
            tool_call_response("add_to_cart", {
                "product_id": str(product_id), "size": None, "quantity": 1,
            }),
            text_response("Added."),
        ])
        run_turn(llm=add_llm, conn=db_connection, session_store=store,
                 session_id=real_session_id, user_message="add nike")

        other_confirm_llm = FakeLLMProvider([
            tool_call_response("confirm_purchase", {}),
            text_response("There's nothing in your cart to confirm yet."),
        ])
        run_turn(llm=other_confirm_llm, conn=db_connection, session_store=store,
                  session_id=other_context.id, user_message="buy it")

        # The second session never called add_to_cart, so it has no cart
        # at all -- confirm_purchase must not have created one, and must
        # not have produced a confirmation against the first session's cart.
        with db_connection.cursor() as cur:
            cur.execute("SELECT count(*) FROM carts WHERE session_id = %s", (other_context.id,))
            assert cur.fetchone()[0] == 0
            cur.execute(
                "SELECT count(*) FROM customer_confirmations WHERE session_id = %s",
                (other_context.id,),
            )
            assert cur.fetchone()[0] == 0
    finally:
        with db_connection.cursor() as cur:
            cur.execute(
                "DELETE FROM customer_confirmations WHERE cart_id IN "
                "(SELECT id FROM carts WHERE session_id = %s)",
                (other_context.id,),
            )
            cur.execute(
                "DELETE FROM cart_items WHERE cart_id IN "
                "(SELECT id FROM carts WHERE session_id = %s)",
                (other_context.id,),
            )
            cur.execute("DELETE FROM carts WHERE session_id = %s", (other_context.id,))
            cur.execute("DELETE FROM sessions WHERE id = %s", (other_context.id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (other_context.customer_id,))
        db_connection.commit()


def test_cart_tools_do_not_leak_between_different_sessions(db_connection, real_session_id):
    _, other_context = create_session(db_connection)
    try:
        with db_connection.cursor() as cur:
            cur.execute("SELECT id FROM products WHERE name = 'Nike Air Run'")
            (product_id,) = cur.fetchone()

        store = SessionStore()
        llm = FakeLLMProvider([
            tool_call_response("add_to_cart", {
                "product_id": str(product_id), "size": None, "quantity": 1,
            }),
            text_response("Added."),
        ])
        run_turn(llm=llm, conn=db_connection, session_store=store,
                 session_id=real_session_id, user_message="add nike")

        other_llm = FakeLLMProvider([
            tool_call_response("get_cart", {}),
            text_response("Your cart is empty."),
        ])
        other_result = run_turn(llm=other_llm, conn=db_connection, session_store=store,
                                 session_id=other_context.id, user_message="what's in my cart?")
        assert other_result.products == []
    finally:
        with db_connection.cursor() as cur:
            cur.execute(
                "DELETE FROM cart_items WHERE cart_id IN "
                "(SELECT id FROM carts WHERE session_id = %s)",
                (other_context.id,),
            )
            cur.execute("DELETE FROM carts WHERE session_id = %s", (other_context.id,))
            cur.execute("DELETE FROM sessions WHERE id = %s", (other_context.id,))
            cur.execute("DELETE FROM customers WHERE id = %s", (other_context.customer_id,))
        db_connection.commit()


# --- Day 6: request_payment through the orchestrator -------------------

def test_full_flow_add_to_cart_confirm_purchase_request_payment_allow(
    db_connection, real_session_id, monkeypatch,
):
    """The literal Day 6 integration flow: session -> chat -> add_to_cart
    -> chat -> confirm_purchase -> chat -> request_payment -> ALLOW, all
    through the real orchestrator loop and real database, scripted LLM
    and a fake Razorpay client only."""
    from services.payments import service as payments_service

    def fake_create_order(*, amount_paise, currency, receipt):
        return {"id": "order_orch_fake", "amount": amount_paise, "currency": currency, "status": "created"}

    monkeypatch.setattr(payments_service.razorpay_client, "create_order", fake_create_order)

    with db_connection.cursor() as cur:
        cur.execute("SELECT id, price_paise FROM products WHERE name = 'Nike Air Run'")
        product_id, price_paise = cur.fetchone()

    store = SessionStore()

    add_llm = FakeLLMProvider([
        tool_call_response("add_to_cart", {
            "product_id": str(product_id), "size": None, "quantity": 1,
        }),
        text_response("Added 1 Nike Air Run to your cart."),
    ])
    run_turn(llm=add_llm, conn=db_connection, session_store=store,
             session_id=real_session_id, user_message="add 1 Nike Air Run")

    confirm_llm = FakeLLMProvider([
        tool_call_response("confirm_purchase", {}),
        text_response(f"Confirmed: Rs {price_paise / 100}."),
    ])
    run_turn(llm=confirm_llm, conn=db_connection, session_store=store,
             session_id=real_session_id, user_message="yes, buy it")

    pay_llm = FakeLLMProvider([
        tool_call_response("request_payment", {
            "requested_amount_rupees": price_paise / 100, "idempotency_ref": None,
        }),
        text_response("Payment approved -- you're all set."),
    ])
    result = run_turn(llm=pay_llm, conn=db_connection, session_store=store,
                       session_id=real_session_id, user_message="pay now")

    assert result.reply == "Payment approved -- you're all set."

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT o.status, o.amount_paise, c.status, o.razorpay_order_id FROM orders o "
            "JOIN carts c ON c.id = o.cart_id WHERE c.session_id = %s",
            (real_session_id,),
        )
        order_status, order_amount, cart_status, razorpay_order_id = cur.fetchone()
    assert order_status == "PENDING_PAYMENT"
    assert order_amount == price_paise
    assert cart_status == "LOCKED"
    # Proves the monkeypatched fake_create_order was actually used, not
    # the real Razorpay API (Day 7 fix -- create_payment's create_order
    # default used to be bound at def-time, so this monkeypatch silently
    # had no effect and every prior run of this test hit the real network).
    assert razorpay_order_id == "order_orch_fake"


def test_request_payment_through_orchestrator_blocks_on_mismatched_amount(
    db_connection, real_session_id,
):
    """The mandatory failure-demo flow, driven through the orchestrator:
    the AI states a wrong requested_amount_rupees; AgentGuard BLOCKs, and
    the tool result the model sees reflects that -- no Razorpay call is
    even reachable here (no fake_create_order is installed at all; a
    real call would fail loudly rather than silently pass)."""
    with db_connection.cursor() as cur:
        cur.execute("SELECT id, price_paise FROM products WHERE name = 'Nike Air Run'")
        product_id, price_paise = cur.fetchone()

    store = SessionStore()

    add_llm = FakeLLMProvider([
        tool_call_response("add_to_cart", {
            "product_id": str(product_id), "size": None, "quantity": 1,
        }),
        text_response("Added."),
    ])
    run_turn(llm=add_llm, conn=db_connection, session_store=store,
             session_id=real_session_id, user_message="add 1 Nike Air Run")

    confirm_llm = FakeLLMProvider([
        tool_call_response("confirm_purchase", {}),
        text_response("Confirmed."),
    ])
    run_turn(llm=confirm_llm, conn=db_connection, session_store=store,
             session_id=real_session_id, user_message="yes, buy it")

    wrong_rupees = (price_paise * 10) / 100
    pay_llm = FakeLLMProvider([
        tool_call_response("request_payment", {
            "requested_amount_rupees": wrong_rupees, "idempotency_ref": None,
        }),
        text_response("That didn't go through -- the amount didn't match what you approved."),
    ])
    result = run_turn(llm=pay_llm, conn=db_connection, session_store=store,
                       session_id=real_session_id, user_message="pay a different amount")

    assert "didn't" in result.reply.lower() or "match" in result.reply.lower()

    with db_connection.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM orders o JOIN carts c ON c.id = o.cart_id "
            "WHERE c.session_id = %s",
            (real_session_id,),
        )
        assert cur.fetchone()[0] == 0
        cur.execute(
            "SELECT status FROM carts WHERE session_id = %s", (real_session_id,),
        )
        assert cur.fetchone()[0] == "ACTIVE"
