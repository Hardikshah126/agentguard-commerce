"""Payment UX task, section 12: security guarantees for the customer-facing
AgentGuard checkpoint (apps/web/src/components/PaymentPanel.tsx,
apps/web/src/components/payment/AgentGuardCheckpoint.tsx).

This repo has no JavaScript test runner (apps/web/package.json's only
dependencies are next/react/tailwind/eslint -- confirmed by inspection
before writing this file, per this task's own "inspect first" instruction)
and no browser-automation harness wired into pytest, so a real rendered-
DOM/click-simulation test of this React code is not available the way
tests/frontend/test_catalog_page.py's httpx-against-a-live-server pattern
works for pure server-rendered HTML (the payment checkpoint is entirely
client-rendered, stateful, and interactive -- an httpx GET never executes
its JavaScript or its click handlers).

Rather than skip these guarantees or claim a runtime test exists where it
doesn't, this file verifies them by inspecting the ACTUAL SOURCE TEXT of
the two files that implement the checkpoint -- plain, honest string/
structure checks, not a substitute for real execution, but a real
regression guard against the exact bug classes section 12 names (e.g. "if
someone moves openRazorpayCheckout(data) before the awaited fetch
resolves, or into the BLOCK branch, or has AgentGuardCheckpoint assign its
own PASS/FAIL, these assertions fail"). This was manually, empirically
verified against the real running app for both the ALLOW and BLOCK
scenarios during implementation (see the Day payment-UX task's final
report) -- these tests exist to catch a REGRESSION away from that
verified behavior, not to replace having actually run it once.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PAYMENT_PANEL = (REPO_ROOT / "apps/web/src/components/PaymentPanel.tsx").read_text(encoding="utf-8")
CHECKPOINT = (REPO_ROOT / "apps/web/src/components/payment/AgentGuardCheckpoint.tsx").read_text(encoding="utf-8")


def _only_call_sites(source: str, function_name: str) -> list[int]:
    """Every index where `function_name(` appears as an actual call
    (not a `function function_name(` definition, not inside a comment
    line naming it in prose)."""
    sites = []
    for line_no, line in enumerate(source.splitlines()):
        stripped = line.strip()
        if stripped.startswith("*") or stripped.startswith("//"):
            continue  # doc comment mentioning the name, not code
        if f"function {function_name}(" in line:
            continue  # the definition itself
        if f"{function_name}(" in line:
            sites.append(line_no)
    return sites


# --- 1: Razorpay cannot open before the backend returns ALLOW --------------

def test_razorpay_is_only_opened_after_awaiting_the_real_fetch_response():
    """openRazorpayCheckout must be textually positioned after the awaited
    fetch call resolves into `data`, never before it -- proves the
    checkpoint's animation/timing logic cannot race ahead of the real
    backend response.

    There are exactly two real call sites, and both open Razorpay only
    once a real ALLOW decision is already in hand:
      1. handlePay: openRazorpayCheckout(data)   -- after the awaited fetch
      2. the "checkout was dismissed, try again" button:
         openRazorpayCheckout(result)           -- rendered only in the
         "allow" phase, i.e. after that same fetch already returned ALLOW.
    """
    fetch_await_index = PAYMENT_PANEL.index("const data: PaymentResult = await response.json();")
    call_sites = _only_call_sites(PAYMENT_PANEL, "openRazorpayCheckout")
    assert len(call_sites) == 2, f"expected exactly two real call sites, found {len(call_sites)}"

    call_index = PAYMENT_PANEL.index("openRazorpayCheckout(data);")
    assert call_index > fetch_await_index, (
        "openRazorpayCheckout(data) must appear AFTER the real fetch response is awaited and parsed"
    )


def test_razorpay_open_call_is_guarded_by_a_real_allow_decision_check():
    """Every openRazorpayCheckout call site must be gated on a real ALLOW
    decision -- not inside a BLOCK branch, not unconditional."""
    call_index = PAYMENT_PANEL.index("openRazorpayCheckout(data);")
    guard_index = PAYMENT_PANEL.index('if (data.decision === "ALLOW") {')
    assert guard_index < call_index, "the ALLOW guard must appear before the call site"
    # No BLOCK-branch text (checkpointPhase === "block" rendering, or a
    # literal "BLOCK") appears between the guard and the call -- the call
    # is not reachable from a BLOCK path.
    between = PAYMENT_PANEL[guard_index:call_index]
    assert '"BLOCK"' not in between

    # The second call site (dismissed-checkout recovery) is guarded by a
    # result?.decision === "ALLOW" check on the same line.
    recovery_call_index = PAYMENT_PANEL.index("openRazorpayCheckout(result)")
    recovery_line = PAYMENT_PANEL[
        PAYMENT_PANEL.rindex("\n", 0, recovery_call_index) + 1
        : PAYMENT_PANEL.index("\n", recovery_call_index)
    ]
    assert 'result?.decision === "ALLOW"' in recovery_line


# --- 2: BLOCK never opens Razorpay ------------------------------------------

def test_block_phase_rendering_never_calls_open_razorpay_checkout():
    """The BLOCK-phase JSX block (checkpointPhase === "block") must not
    contain any reference to openRazorpayCheckout."""
    block_section_start = PAYMENT_PANEL.index('checkpointPhase === "block" && (')
    # Up to the next top-level sibling block start (the trailing {error && ...}) is generous but safe:
    block_section_end = PAYMENT_PANEL.index("{error && (", block_section_start)
    block_section = PAYMENT_PANEL[block_section_start:block_section_end]
    assert "openRazorpayCheckout" not in block_section


# --- 3: requested amount is never used as the payment amount ---------------

def test_razorpay_constructor_uses_the_authoritative_amount_not_requested():
    """Inside openRazorpayCheckout, the Razorpay constructor's `amount`
    field must come from `allow.amount_paise` (the authoritative,
    backend-derived value) -- `requested_amount_paise` must not appear
    anywhere in this function's body at all."""
    start = PAYMENT_PANEL.index("function openRazorpayCheckout(")
    end = PAYMENT_PANEL.index("\n  async function handleVerify(")
    body = PAYMENT_PANEL[start:end]
    assert "amount: allow.amount_paise," in body
    assert "requested_amount_paise" not in body


def test_demo_override_field_only_ever_populates_the_request_body_field():
    """resolveRequestedAmountPaise() (the ONLY place the demo-override
    input can influence anything) must be used exclusively to build the
    outgoing request body's requested_amount_paise -- never assigned to
    anything else (e.g. a locally-displayed "amount charged" value)."""
    call_sites = _only_call_sites(PAYMENT_PANEL, "resolveRequestedAmountPaise")
    assert len(call_sites) == 1
    lines = PAYMENT_PANEL.splitlines()
    call_line = lines[call_sites[0]]
    assert "requested_amount_paise: resolveRequestedAmountPaise()" in call_line


# --- 3b: a decided ALLOW never falls back to the Pay-Now / demo-field form ---
#
# Regression (final-demo prep): after a real ALLOW the cart is LOCKED and
# a real order exists. AgentGuard.evaluate() keys idempotency on (cart_id,
# cart_version), so any second POST /payments/create for that same cart --
# even one carrying a different, manipulated requested_amount_paise from
# the demo-mismatch field -- is short-circuited to the cached ALLOW
# without re-running cart_integrity. So the UI must NOT offer a path from
# a decided ALLOW back to the "idle" Pay-Now form (which re-shows the demo
# field): the only recovery to a state where a new requested amount can
# actually be evaluated is handleReconfirmAndRetry(), which mints a FRESH
# confirmation first.

def _allow_phase_jsx(source: str) -> str:
    start = source.index('checkpointPhase === "allow" && (')
    end = source.index('checkpointPhase === "block" && (', start)
    return source[start:end]


def test_dismissed_checkout_try_again_reopens_the_existing_order_not_a_fresh_payment():
    """The post-ALLOW "Checkout was closed" recovery button must re-open
    the Razorpay checkout for the order this ALLOW already produced
    (openRazorpayCheckout(result)) -- never reset checkpointPhase back to
    "idle" and let a fresh POST /payments/create be issued for an
    already-decided cart."""
    allow_jsx = _allow_phase_jsx(PAYMENT_PANEL)
    assert "openRazorpayCheckout(result)" in allow_jsx, (
        'the "Try again" button after a dismissed checkout must re-open the '
        "existing order via openRazorpayCheckout(result)"
    )


def test_allow_phase_ui_never_returns_to_the_idle_pay_now_form():
    """No control rendered for a decided ALLOW may set checkpointPhase to
    "idle" -- that state re-renders the demo-mismatch field + a fresh "Pay
    Now" bound to a cart AgentGuard has already decided, where a
    re-entered amount is silently ignored."""
    allow_jsx = _allow_phase_jsx(PAYMENT_PANEL)
    assert 'setCheckpointPhase("idle")' not in allow_jsx


def test_reconfirm_flow_reconfirms_the_cart_before_returning_to_idle():
    """The BLOCK-path recovery (handleReconfirmAndRetry) is the one place
    the panel returns to the "idle" Pay-Now form as a deliberate recovery
    -- and it must POST a fresh /checkout/{cart}/confirm FIRST. That fresh
    confirmation (new cart-version-scoped guard_decisions key) is what
    makes the subsequent Pay-Now a genuinely new AgentGuard evaluation
    rather than an idempotent replay of the prior decision."""
    reconfirm_start = PAYMENT_PANEL.index("async function handleReconfirmAndRetry(")
    reconfirm_end = PAYMENT_PANEL.index("\n  return (", reconfirm_start)
    reconfirm_body = PAYMENT_PANEL[reconfirm_start:reconfirm_end]

    assert "/api/checkout/" in reconfirm_body and "/confirm`" in reconfirm_body
    confirm_call = reconfirm_body.index("/api/checkout/")
    idle_reset = reconfirm_body.index('setCheckpointPhase("idle")')
    assert confirm_call < idle_reset, "must reconfirm the cart BEFORE resetting to the Pay-Now form"


def test_the_only_other_idle_reset_is_the_fetch_failure_path_with_no_decision():
    """Besides handleReconfirmAndRetry, the only setCheckpointPhase("idle")
    is handlePay's catch block -- a fetch that threw before any
    ALLOW/BLOCK decision came back (network error, non-2xx). Returning to
    idle there is correct: nothing was decided, nothing is locked from
    this attempt. It must sit next to setError(...), not next to a parsed
    decision."""
    catch_idx = PAYMENT_PANEL.index('setCheckpointPhase("idle");\n      setError(')
    # The parsed-decision handling (setResult / phase -> allow|block) must
    # come BEFORE this catch, never after it.
    decision_idx = PAYMENT_PANEL.index("const data: PaymentResult = await response.json();")
    assert decision_idx < catch_idx


# --- 4 & 5: displayed checks come from the backend; nothing is computed ----

def test_checkpoint_never_assigns_a_check_status_it_did_not_receive():
    """AgentGuardCheckpoint.tsx must only ever READ checks[name] (compare
    it against "PASS"/"FAIL"), never WRITE/construct a checks value of its
    own. A real assignment would look like `checks[...] = "PASS"` or
    `checks: {agent_permission: "PASS", ...}` (a literal object) -- neither
    pattern should exist anywhere in this file."""
    assert "checks[" not in CHECKPOINT.replace("checks[name]", "")  # only ever indexed for reads
    # No hardcoded PASS/FAIL check-name mapping is constructed in this file.
    for name in (
        "agent_permission", "customer_consent", "cart_integrity",
        "inventory", "transaction_limit", "idempotency",
    ):
        assert f'{name}: "PASS"' not in CHECKPOINT
        assert f'{name}: "FAIL"' not in CHECKPOINT


def test_checkpoint_never_calls_an_evaluate_or_decision_function():
    """No AgentGuard-evaluation-shaped function call exists in the
    checkpoint component -- it is fed `result` as a prop and renders it,
    nothing else."""
    for forbidden in ("evaluate(", "AgentGuard.evaluate", "computeDecision", "decide("):
        assert forbidden not in CHECKPOINT


def test_checkpoint_component_receives_result_as_a_prop_not_local_state():
    """`result` must be a prop (part of AgentGuardCheckpointProps), not a
    useState the component invents on its own -- confirms every check
    shown originates from PaymentPanel's real fetch, passed down."""
    assert "result: PaymentResult | null;" in CHECKPOINT
    assert 'useState<PaymentResult' not in CHECKPOINT


def test_block_headline_is_derived_from_real_checks_not_a_single_hardcoded_sentence():
    """Upgrade task section 4/8's customer BLOCK copy polish: the plain-
    English headline must be selected based on WHICH check(s) actually
    failed (blockHeadline(checks)), never a single unconditional string
    shown for every BLOCK regardless of cause -- a hardcoded sentence
    would misdescribe e.g. an inventory or transaction-limit BLOCK as an
    amount mismatch."""
    assert "function blockHeadline(checks" in CHECKPOINT
    assert "blockHeadline(result.checks)" in CHECKPOINT
    # One distinct headline per real check name, not one generic string
    # reused for all six.
    assert "cart_integrity:" in CHECKPOINT
    assert "inventory:" in CHECKPOINT
    assert "transaction_limit:" in CHECKPOINT
    assert "customer_consent:" in CHECKPOINT
    assert "agent_permission:" in CHECKPOINT
    assert "idempotency:" in CHECKPOINT


def test_security_posture_renders_nothing_fabricated_when_checks_are_absent():
    """SecurityPosture.tsx must never show a fake "0/6" or default score
    when it has no real checks to summarize."""
    posture_path = REPO_ROOT / "apps/web/src/components/dashboard/SecurityPosture.tsx"
    source = posture_path.read_text(encoding="utf-8")
    assert "if (!checks) return null;" in source
    assert "riskScore" not in source.lower().replace(" ", "")
    assert "%" not in source
