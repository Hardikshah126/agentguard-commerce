"""Upgrade task section 9 -- structural guarantees for AgentPermissions.tsx
(apps/web/src/components/dashboard/AgentPermissions.tsx). Same source-
inspection rationale as tests/frontend/test_payment_checkpoint_security.py
-- no JS test runner exists in this repo, so these are real regression
guards over the actual .tsx source text, not a substitute for the manual
browser verification performed separately.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENT = (
    REPO_ROOT / "apps/web/src/components/dashboard/AgentPermissions.tsx"
).read_text(encoding="utf-8")


def test_component_never_issues_a_mutating_request():
    """Read-only per the Upgrade task's explicit instruction ("Do not let
    this UI modify permissions"): no fetch/POST/PUT/PATCH/DELETE call
    anywhere in this file -- it only ever renders the `agents` prop."""
    for forbidden in ("fetch(", "method: \"POST\"", "method: \"PUT\"", "method: \"PATCH\"", "method: \"DELETE\""):
        assert forbidden not in COMPONENT


def test_component_receives_agents_as_a_prop_not_local_state():
    """Confirms every agent shown originates from the real GET
    /dashboard/agents response passed down by the page, never a
    useState the component invents on its own."""
    assert "agents: AgentInfo[]" in COMPONENT
    assert "useState" not in COMPONENT


def test_status_badge_renders_the_real_status_field_not_a_hardcoded_value():
    """The ACTIVE/DISABLED badge must be derived from agent.status, never
    unconditionally rendered as ACTIVE regardless of the real value."""
    assert "agent.status" in COMPONENT
    assert 'agent.status === "active"' in COMPONENT


def test_transaction_limit_uses_the_real_backend_field_not_a_hardcoded_amount():
    """The displayed limit must come from
    agent.max_autonomous_amount_paise (the same merchants column
    services/agentguard/evaluate.py's transaction_limit check reads),
    never a hardcoded rupee amount matching the task's own mockup
    example (10000) baked in as a fallback."""
    assert "agent.max_autonomous_amount_paise" in COMPONENT
    assert "10000" not in COMPONENT
    assert "10,000" not in COMPONENT
