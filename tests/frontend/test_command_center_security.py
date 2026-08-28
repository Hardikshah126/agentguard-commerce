"""Upgrade task section 9 -- Command Center upgrade. Structural guarantees
that the new Security Lab entry point and "Recent Security Activity"
section are wired to real data, never fabricated, and that the page is
an upgrade of the existing dashboard, not a rebuild (every pre-existing
Day 11 component is still present). Same source-inspection rationale as
tests/frontend/test_payment_checkpoint_security.py.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DASHBOARD_PAGE = (REPO_ROOT / "apps/web/src/app/dashboard/page.tsx").read_text(encoding="utf-8")


def test_dashboard_still_renders_every_pre_existing_day_11_component():
    """Command Center upgrade instruction: 'upgrade the existing
    dashboard, do NOT rebuild it' -- every component present before this
    Upgrade task must still be rendered."""
    for component in (
        "<OverviewCards", "<RevenueChart", "<BlockedTransactionsPanel",
        "<InventoryWidget", "<AgentGuardDecisionTable", "<PaymentSecurityVisual",
    ):
        assert component in DASHBOARD_PAGE


def test_dashboard_links_to_the_security_lab():
    assert '/dashboard/security-lab' in DASHBOARD_PAGE


def test_recent_security_activity_is_built_from_the_real_latest_decision():
    """The AI-vs-AgentGuard snapshot and security posture on the Command
    Center must be fed by recentDecisions.decisions[0] -- a real,
    already-fetched GET /dashboard/decisions row -- never a hardcoded or
    locally-invented decision object."""
    assert "recentDecisions.decisions[0]" in DASHBOARD_PAGE
    assert "<AgentVsAgentGuardVisual" in DASHBOARD_PAGE
    assert "<SecurityPosture" in DASHBOARD_PAGE
    assert "requestedAmountPaise={latestDecision.requested_amount_paise}" in DASHBOARD_PAGE
    assert "authoritativeAmountPaise={latestDecision.authoritative_amount_paise}" in DASHBOARD_PAGE


def test_razorpay_called_is_derived_from_the_real_decision_not_hardcoded():
    """razorpayCalled must be derived from latestDecision.decision (every
    ALLOW decision's create_payment() call always calls Razorpay; every
    BLOCK never does -- see AD-01/AD-02, the 'one door' property), never
    a bare `true`/`false` literal passed to the visual."""
    assert 'razorpayCalled={latestDecision.decision === "ALLOW"}' in DASHBOARD_PAGE


def test_recent_security_activity_section_is_conditional_on_real_data_existing():
    """Must not render (or must render an empty state) when there are no
    decisions yet -- never fall back to a fabricated placeholder
    decision."""
    assert "{latestDecision &&" in DASHBOARD_PAGE
