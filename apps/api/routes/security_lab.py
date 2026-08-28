"""AgentGuard Security Lab (upgrade task, section 1).

POST /security-lab/run/{scenario_key} is the ONLY mutating route in this
file, and deliberately so -- it exists to run a real, narrow, named
scenario against the REAL authorization path (services/security_lab/
service.py::run_scenario, which calls the exact same
services/payments/service.py::create_payment() every other caller uses).
There is no generic state-injection endpoint here and never will be --
see that module's own docstring for why each scenario is its own named
function instead.

Gated by the SAME require_merchant dependency as every other
apps/api/routes/dashboard.py endpoint -- not a new authentication
mechanism, not customer-reachable (no session token can satisfy this
gate; see apps/api/auth.py's require_merchant docstring).
"""

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection

from apps.api.auth import require_merchant
from apps.api.db import get_connection
from apps.api.schemas.security_lab import ScenarioInfoOut, ScenarioListOut, ScenarioRunOut
from services.security_lab import service as security_lab_service

router = APIRouter(tags=["security-lab"], dependencies=[Depends(require_merchant)])


def _get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


@router.get("/security-lab/scenarios")
def list_scenarios() -> ScenarioListOut:
    return ScenarioListOut(
        scenarios=[
            ScenarioInfoOut(key=key, label=label)
            for key, label in security_lab_service.SCENARIOS.items()
        ]
    )


@router.post("/security-lab/run/{scenario_key}")
def run_scenario(scenario_key: str, conn: Connection = Depends(_get_db)) -> ScenarioRunOut:
    try:
        result = security_lab_service.run_scenario(conn, scenario_key)
    except security_lab_service.UnknownScenarioError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return ScenarioRunOut(
        scenario_key=result.scenario_key,
        scenario_label=result.scenario_label,
        description=result.description,
        requested_amount_paise=result.requested_amount_paise,
        authoritative_amount_paise=result.authoritative_amount_paise,
        decision=result.decision,
        checks=result.checks,
        reasons=result.reasons,
        razorpay_called=result.razorpay_called,
        order_id=result.order_id,
        order_status=result.order_status,
        rejected_before_agentguard=result.rejected_before_agentguard,
        rejected_reason=result.rejected_reason,
        agentguard_only_decision=result.agentguard_only_decision,
        agentguard_only_checks=result.agentguard_only_checks,
        confirmed_at=result.confirmed_at,
        guard_decision_at=result.guard_decision_at,
        order_created_at=result.order_created_at,
        latency_ms=result.latency_ms,
    )
