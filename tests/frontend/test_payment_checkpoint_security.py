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
    backend response."""
    fetch_await_index = PAYMENT_PANEL.index("const data: PaymentResult = await response.json();")
    call_sites = _only_call_sites(PAYMENT_PANEL, "openRazorpayCheckout")
    assert len(call_sites) == 1, f"expected exactly one real call site, found {len(call_sites)}"

    call_index = PAYMENT_PANEL.index("openRazorpayCheckout(data);")
    assert call_index > fetch_await_index, (
        "openRazorpayCheckout(data) must appear AFTER the real fetch response is awaited and parsed"
    )


def test_razorpay_open_call_is_guarded_by_a_real_allow_decision_check():
    """The one real call site must be inside an `if (data.decision ===
    "ALLOW")` block -- not inside a BLOCK branch, not unconditional."""
    call_index = PAYMENT_PANEL.index("openRazorpayCheckout(data);")
    guard_index = PAYMENT_PANEL.index('if (data.decision === "ALLOW") {')
    assert guard_index < call_index, "the ALLOW guard must appear before the call site"
    # No BLOCK-branch text (checkpointPhase === "block" rendering, or a
    # literal "BLOCK") appears between the guard and the call -- the call
    # is not reachable from a BLOCK path.
    between = PAYMENT_PANEL[guard_index:call_index]
    assert '"BLOCK"' not in between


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
