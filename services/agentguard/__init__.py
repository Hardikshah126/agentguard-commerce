"""AgentGuard: the deterministic financial control plane.

Not implemented yet — see docs/implementation-plan.md, Day 6-7.

Architectural constraint (see docs/architecture-decisions.md AD-01, AD-02):
this module is called as an in-process function from inside the
POST /payments/create request handler. It is never exposed as its own
HTTP route (no "/guard/evaluate" endpoint), and it never calls an LLM.
"""
