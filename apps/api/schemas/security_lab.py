"""AgentGuard Security Lab response shapes (upgrade task, section 1).

Mirrors services/security_lab/service.py's ScenarioResult dataclass
field-for-field -- this file adds response-shape validation only, no
logic (same convention as every other apps/api/schemas/*.py file). Every
field here is either literally the real create_payment()/
AgentGuard.evaluate() output, or a description string authored ahead of
time -- nothing is computed by this schema.
"""

from pydantic import BaseModel


class ScenarioInfoOut(BaseModel):
    key: str
    label: str


class ScenarioListOut(BaseModel):
    scenarios: list[ScenarioInfoOut]


class ScenarioRunOut(BaseModel):
    scenario_key: str
    scenario_label: str
    description: str

    requested_amount_paise: int | None
    authoritative_amount_paise: int | None

    decision: str | None
    checks: dict[str, str] | None
    reasons: list[str]
    razorpay_called: bool
    order_id: str | None
    order_status: str | None

    rejected_before_agentguard: bool
    rejected_reason: str | None

    agentguard_only_decision: str | None
    agentguard_only_checks: dict[str, str] | None

    # Real, stored timestamps only -- None means that row/event doesn't
    # exist for this run (never fabricated; see services/security_lab/
    # service.py's ScenarioResult docstring).
    confirmed_at: str | None
    guard_decision_at: str | None
    order_created_at: str | None

    # A real time.perf_counter() delta around this run's own
    # create_payment() call (Upgrade task section 7) -- per-run only,
    # never a stored/aggregated metric. See ScenarioResult.latency_ms.
    latency_ms: float | None
