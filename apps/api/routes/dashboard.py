"""Day 11: read-only merchant dashboard endpoints.

Every handler below does exactly one thing: call a services/analytics/
service.py function and validate its return value into a response schema
(apps/api/schemas/dashboard.py) -- no route here runs its own SQL, mutates
anything, or calls services/agentguard/evaluate.py. Gated by
apps/api/auth.py's require_merchant, a single static bearer token distinct
from customer session tokens (see that function's own docstring for why a
customer session is the wrong tool here) -- not a new authentication
*system*, the same bearer-token mechanics reused for a second principal.
"""

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import Connection

from apps.api.auth import require_merchant
from apps.api.db import get_connection
from apps.api.schemas.dashboard import (
    AgentGuardSummaryOut,
    AgentInfoOut,
    AuditEventsPageOut,
    DecisionsPageOut,
    InventoryOut,
    OrderDetailOut,
    RevenuePeriodOut,
    SummaryOut,
)
from services.analytics import service as analytics_service

router = APIRouter(tags=["dashboard"], dependencies=[Depends(require_merchant)])


def _get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


@router.get("/dashboard/summary")
def get_summary(conn: Connection = Depends(_get_db)) -> SummaryOut:
    return SummaryOut.model_validate(vars(analytics_service.get_summary(conn)))


@router.get("/dashboard/revenue")
def get_revenue(
    group_by: str = Query(default="day"), conn: Connection = Depends(_get_db),
) -> list[RevenuePeriodOut]:
    try:
        periods = analytics_service.get_revenue_series(conn, group_by=group_by)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return [RevenuePeriodOut.model_validate(vars(p)) for p in periods]


@router.get("/dashboard/agentguard")
def get_agentguard_summary(conn: Connection = Depends(_get_db)) -> AgentGuardSummaryOut:
    summary = analytics_service.get_agentguard_summary(conn)
    return AgentGuardSummaryOut.model_validate(
        {**vars(summary), "top_block_reasons": summary.top_block_reasons}
    )


@router.get("/dashboard/decisions")
def get_decisions(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    sort: str = Query(default="created_at_desc"),
    conn: Connection = Depends(_get_db),
) -> DecisionsPageOut:
    try:
        page = analytics_service.get_decisions(conn, limit=limit, offset=offset, sort=sort)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return DecisionsPageOut.model_validate(
        {
            "decisions": [vars(d) for d in page.decisions],
            "total_count": page.total_count,
        }
    )


@router.get("/dashboard/inventory")
def get_inventory(conn: Connection = Depends(_get_db)) -> InventoryOut:
    inventory = analytics_service.get_inventory(conn)
    return InventoryOut.model_validate(
        {
            "items": [vars(item) for item in inventory.items],
            "low_stock_threshold": inventory.low_stock_threshold,
        }
    )


@router.get("/dashboard/agents")
def get_agents(conn: Connection = Depends(_get_db)) -> list[AgentInfoOut]:
    return [AgentInfoOut.model_validate(vars(agent)) for agent in analytics_service.get_agents(conn)]


@router.get("/dashboard/audit-events")
def get_audit_events(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    conn: Connection = Depends(_get_db),
) -> AuditEventsPageOut:
    page = analytics_service.get_audit_events(conn, limit=limit, offset=offset)
    return AuditEventsPageOut.model_validate(
        {"events": [vars(e) for e in page.events], "total_count": page.total_count}
    )


@router.get("/dashboard/orders/{order_id}")
def get_order(order_id: str, conn: Connection = Depends(_get_db)) -> OrderDetailOut:
    try:
        detail = analytics_service.get_order_detail(conn, order_id)
    except analytics_service.OrderNotFoundError:
        raise HTTPException(status_code=404, detail="order not found")
    return OrderDetailOut.model_validate(
        {
            **vars(detail),
            "items": [vars(i) for i in detail.items],
            "audit_events": [vars(e) for e in detail.audit_events],
        }
    )
