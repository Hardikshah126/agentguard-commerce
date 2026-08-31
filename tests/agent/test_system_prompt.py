"""Customer-facing shopping UX polish: structural guarantees on
SYSTEM_PROMPT (services/agent/orchestrator.py) itself -- the only file
this task touches. These assert the prompt actually instructs the model
not to do the things that produced the reported ugly output (a raw
Markdown table dumped into chat), not that any particular LLM call
obeys it -- a real model's exact obedience is exercised separately by
tests/api/test_agent_chat.py's real-Groq integration tests, which skip
gracefully without GROQ_API_KEY rather than faking a pass.
"""

from services.agent.orchestrator import SYSTEM_PROMPT


def test_prompt_forbids_markdown_tables_and_pipe_characters():
    lower = SYSTEM_PROMPT.lower()
    assert "markdown table" in lower or "pipe characters" in lower
    assert '"|"' in SYSTEM_PROMPT or "pipe characters" in lower


def test_prompt_forbids_pipe_separated_field_labels_specifically():
    """Found for real during manual browser verification: a real Groq
    reply used "Price: X | Color: Y | In stock: Z" -- not a full table,
    but still database-shaped. The prompt must give a concrete example of
    the wrong and right phrasing, not just an abstract "no tables" rule.
    Normalizes source line-wrapping (a multi-line string literal in
    orchestrator.py) before matching -- the prompt TEXT is what matters,
    not which column its source happens to wrap at."""
    normalized = " ".join(SYSTEM_PROMPT.split())
    assert "Price: ₹3,999 | Color: Grey | In stock: 34" in normalized
    assert "₹3,999 · Grey · 34 in stock" in normalized


def test_prompt_forbids_all_markdown_decoration_since_the_chat_window_is_plain_text():
    """The customer-facing ChatPanel.tsx renders the reply as an
    unescaped plain-text React child (confirmed by inspection -- no
    markdown parser anywhere in the chain), so any Markdown syntax the
    model uses (bold **, headers #, code spans) shows up as literal
    symbols, not formatting. This was a real gap found during manual
    verification of this exact fix: the first prompt revision banned
    tables but not "**bold**", which a real Groq response used."""
    lower = SYSTEM_PROMPT.lower()
    assert "plain text" in lower
    assert '"**"' in SYSTEM_PROMPT


def test_prompt_forbids_exposing_internal_implementation_details():
    lower = SYSTEM_PROMPT.lower()
    for term in ("tool name", "json", "database", "sql", "field"):
        assert term in lower, f"prompt does not instruct the model to avoid mentioning {term!r}"


def test_prompt_still_forbids_fabricating_product_facts():
    """Pre-existing rule (#1/#2) -- must survive this task's edit
    unchanged, and the new formatting rule must reinforce it, not weaken
    it (no fabricated rating/review/discount/delivery date)."""
    lower = SYSTEM_PROMPT.lower()
    assert "never invent or guess a product fact" in lower
    for fabrication in ("rating", "review", "discount", "delivery date"):
        assert fabrication in lower


def test_prompt_caps_product_count_and_requires_a_next_action():
    lower = SYSTEM_PROMPT.lower()
    assert "3-5" in SYSTEM_PROMPT
    assert "next step" in lower or "next action" in lower


def test_prompt_requires_consistent_rupee_formatting():
    assert "₹" in SYSTEM_PROMPT


def test_prompt_restrains_emoji_use():
    lower = SYSTEM_PROMPT.lower()
    assert "emoji" in lower
    assert "at most one" in lower or "restrained" in lower


def test_prompt_handles_zero_and_one_result_cases():
    lower = SYSTEM_PROMPT.lower()
    assert "nothing matched" in lower or "if nothing matched" in lower
    assert "exactly one product" in lower


def test_prompt_business_logic_rules_1_through_9_are_unchanged_in_substance():
    """This task's edit must be additive to rule 10 only -- the payment/
    checkout/cart tool-usage rules (1-9) must still all be present."""
    for marker in (
        "Never invent or guess a product fact",
        "Only call add_to_cart",
        "Only call confirm_purchase",
        "call request_payment with requested_amount_rupees set to EXACTLY",
        "You cannot call Razorpay or any payment provider directly",
    ):
        assert marker in SYSTEM_PROMPT, f"expected pre-existing rule text missing: {marker!r}"
