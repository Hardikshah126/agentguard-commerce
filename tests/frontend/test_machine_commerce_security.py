"""Machine-facing commerce API upgrade: structural guarantees for the
frontend demo (components/dashboard/MachineCommerceRunner.tsx, app/api/
dashboard/machine-commerce/run/route.ts, app/dashboard/machine-commerce/
page.tsx). Same source-inspection rationale as
tests/frontend/test_payment_checkpoint_security.py -- no JS test runner
exists in this repo, so these are real regression guards over the actual
source text, not a substitute for the manual browser verification
performed separately.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNNER = (
    REPO_ROOT / "apps/web/src/components/dashboard/MachineCommerceRunner.tsx"
).read_text(encoding="utf-8")
PROXY_ROUTE = (
    REPO_ROOT / "apps/web/src/app/api/dashboard/machine-commerce/run/route.ts"
).read_text(encoding="utf-8")
PAGE = (REPO_ROOT / "apps/web/src/app/dashboard/machine-commerce/page.tsx").read_text(encoding="utf-8")


def test_runner_component_never_references_the_machine_token():
    """MACHINE_API_TOKEN must never reach client-rendered code -- only the
    server-only proxy route (route.ts, a Next.js Route Handler, never
    shipped to the browser) may reference it."""
    assert "MACHINE_API_TOKEN" not in RUNNER
    assert "X-Machine-Token" not in RUNNER


def test_runner_component_only_calls_the_same_origin_proxy_route():
    assert "/api/dashboard/machine-commerce/run" in RUNNER
    assert "127.0.0.1:8000" not in RUNNER
    assert "API_BASE_URL" not in RUNNER


def test_runner_component_never_computes_a_decision_or_check_locally():
    """No local ALLOW/BLOCK branching, no hardcoded check-name mapping --
    every checks/decision value must come from the real MachineCommerceResult
    prop/state, never constructed in this component."""
    for name in (
        "agent_permission", "customer_consent", "cart_integrity",
        "inventory", "transaction_limit", "idempotency",
    ):
        assert f'{name}: "PASS"' not in RUNNER
        assert f'{name}: "FAIL"' not in RUNNER
    for forbidden in ('decision = "ALLOW"', 'decision = "BLOCK"', "decision=\"ALLOW\"", "decision=\"BLOCK\""):
        assert forbidden not in RUNNER.replace(" ", "").replace('decision=', 'decision = ')


def test_runner_component_reuses_the_existing_security_visualizations():
    """Section 9's explicit instruction: do not create a second security
    visualization -- reuse AgentVsAgentGuardVisual and SecurityPosture."""
    assert "AgentVsAgentGuardVisual" in RUNNER
    assert "SecurityPosture" in RUNNER


def test_proxy_route_holds_the_machine_token_server_side_only():
    """route.ts is a Next.js Route Handler -- runs server-side only, never
    bundled to the browser. It is the one place allowed to reference
    MACHINE_API_TOKEN, same discipline as lib/dashboardApi.ts's
    DASHBOARD_TOKEN."""
    assert "process.env.MACHINE_API_TOKEN" in PROXY_ROUTE
    assert "NEXT_PUBLIC_" not in PROXY_ROUTE


def test_proxy_route_never_hardcodes_a_decision_or_check_result():
    for name in (
        "agent_permission", "customer_consent", "cart_integrity",
        "inventory", "transaction_limit", "idempotency",
    ):
        assert f'{name}: "PASS"' not in PROXY_ROUTE
        assert f'{name}: "FAIL"' not in PROXY_ROUTE
    assert 'decision: "ALLOW"' not in PROXY_ROUTE
    assert 'decision: "BLOCK"' not in PROXY_ROUTE


def test_proxy_route_attack_mode_derives_the_manipulated_amount_from_the_real_confirmed_amount():
    """The 'attack' request amount must be computed FROM the real,
    server-returned confirmation amount (confirmedAmount * 10) -- never a
    separately hardcoded rupee figure disconnected from what was actually
    confirmed."""
    assert "confirmedAmount * 10" in PROXY_ROUTE


def test_page_states_the_capability_boundary_and_links_from_command_center():
    assert "cannot" in PAGE.lower()
    assert "AgentGuard" in PAGE


def test_machine_facing_visual_links_to_the_real_demo_page():
    visual = (
        REPO_ROOT / "apps/web/src/components/dashboard/MachineFacingVisual.tsx"
    ).read_text(encoding="utf-8")
    assert "/dashboard/machine-commerce" in visual
    # This component previously described the machine-facing API as
    # hypothetical -- the RENDERED copy (code after the leading doc
    # comment, same "code_only" pattern
    # test_order_page_never_renders_a_secret_or_signature_shaped_field uses
    # in tests/frontend/test_audit_explorer_and_order_investigation_security.py)
    # must no longer claim that now that a real one exists. The doc comment
    # above is allowed to mention the old wording as history.
    code_only = visual[visual.index("*/") + 2:]
    assert "no machine-facing commerce endpoint exists" not in code_only
    assert "hypothetical" not in code_only
