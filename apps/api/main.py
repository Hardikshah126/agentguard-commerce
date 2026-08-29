"""AgentGuard Commerce — FastAPI entrypoint.

Single backend process. Per docs/architecture.md, AgentGuard, the AI agent,
and the Razorpay client wrapper are in-process modules called from route
handlers — never separate services, never separately reachable HTTP routes.
Day 1 wires up only /health; every other route belongs to a later phase.
"""

import logging

from fastapi import FastAPI

from apps.api.routes import (
    agent, cart, catalog, checkout, commerce, dashboard, health, payments, security_lab, session,
    webhooks,
)

# Minimal logging config so INFO-level records (e.g.
# services/cart/service.py's upsell_shown/upsell_accepted lines) actually
# reach stdout -- without this, uvicorn's default logging setup leaves the
# root logger at WARNING and every plain getLogger(__name__).info() call is
# silently dropped. A buildathon-appropriate substitute for real structured
# logging/metrics (implementation-plan.md Day 11), not a replacement for it.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

app = FastAPI(title="AgentGuard Commerce API")

app.include_router(health.router)
app.include_router(catalog.router)
app.include_router(session.router)
app.include_router(cart.router)
app.include_router(checkout.router)
app.include_router(payments.router)
app.include_router(agent.router)
app.include_router(webhooks.router)
app.include_router(dashboard.router)
app.include_router(security_lab.router)
app.include_router(commerce.router)
