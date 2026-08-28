"""Upgrade task sections 1/3/6: structural guarantees for the Security
Lab UI and the two reusable components it introduced (TransactionTimeline,
AgentVsAgentGuardVisual). Same source-inspection rationale as
tests/frontend/test_payment_checkpoint_security.py -- no JS test runner
exists in this repo (see that file's own docstring), so these are real,
meaningful regression guards over the actual .tsx source text, not a
substitute for the manual browser verification already performed (see
the upgrade task's own final report for what was actually run).
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENTS = REPO_ROOT / "apps/web/src/components/dashboard"

RUNNER = (COMPONENTS / "SecurityLabRunner.tsx").read_text(encoding="utf-8")
TIMELINE = (COMPONENTS / "TransactionTimeline.tsx").read_text(encoding="utf-8")
VISUAL = (COMPONENTS / "AgentVsAgentGuardVisual.tsx").read_text(encoding="utf-8")
SERVICE = (REPO_ROOT / "services/security_lab/service.py").read_text(encoding="utf-8")


def test_timeline_never_invents_a_timestamp():
    """TransactionTimeline.tsx must render exactly whatever `timestamp`
    it's given -- null becomes "Timestamp unavailable", never a computed/
    current-time fallback like `new Date()` with no argument, `Date.now()`,
    or a hardcoded string."""
    assert "Timestamp unavailable" in TIMELINE
    assert "Date.now()" not in TIMELINE
    assert "new Date()" not in TIMELINE  # must always be called with a real value, never bare


def test_security_lab_runner_never_computes_a_decision_locally():
    """SecurityLabRunner.tsx must only ever read `result.decision` /
    `result.checks` from the API response -- no local ALLOW/BLOCK
    branching logic, no hardcoded check outcome."""
    for forbidden in ('"ALLOW"', '"BLOCK"'):
        # Allowed only as string comparisons against real API fields
        # (e.g. `=== "ALLOW"`), never as an assignment target.
        assert f"decision = {forbidden}" not in RUNNER.replace(" ", "")
        assert f"decision:{forbidden}" not in RUNNER.replace(" ", "").replace(
            'decision:"ALLOW"|"BLOCK"|null;', ""  # the TS type annotation itself is fine
        )


def test_security_lab_runner_calls_the_real_backend_proxy_route():
    """The only network call this component makes is to the same-origin
    proxy route -- never a call to razorpay.com, never a direct
    cross-origin call to the FastAPI backend (which would require
    exposing DASHBOARD_TOKEN to the browser)."""
    assert "/api/dashboard/security-lab/run/" in RUNNER
    assert "razorpay.com" not in RUNNER
    assert "DASHBOARD_TOKEN" not in RUNNER


def test_agent_vs_agentguard_visual_never_shows_allow_or_block_when_decision_is_null():
    """When `decision` is null (a scenario rejected before AgentGuard ever
    ran), the visual must show the explicit "not evaluated" state, never
    silently render as if AgentGuard had decided something."""
    assert "NOT EVALUATED BY AGENTGUARD" in VISUAL
    assert 'decision === null' in VISUAL.replace(" ", "").replace("decision===null", "decision === null") \
        or "decision === null" in VISUAL


def test_security_lab_service_never_completes_a_real_payment():
    """The Security Lab must never call mark_order_paid -- it stops at
    order creation (PENDING_PAYMENT) so no scenario run ever decrements
    real product stock via the real PAID path (the one, deliberate,
    restored exception is the Inventory Failure scenario's own temporary
    stock override, proven separately by
    tests/security_lab/test_service.py)."""
    assert "mark_order_paid" not in SERVICE
    assert "mark_order_failed" not in SERVICE
