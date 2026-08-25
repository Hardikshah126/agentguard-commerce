"""AgentGuard Commerce — FastAPI entrypoint.

Single backend process. Per docs/architecture.md, AgentGuard, the AI agent,
and the Razorpay client wrapper are in-process modules called from route
handlers — never separate services, never separately reachable HTTP routes.
Day 1 wires up only /health; every other route belongs to a later phase.
"""

from fastapi import FastAPI

from apps.api.routes import agent, catalog, health

app = FastAPI(title="AgentGuard Commerce API")

app.include_router(health.router)
app.include_router(catalog.router)
app.include_router(agent.router)
