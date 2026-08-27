"""AgentGuard: the deterministic financial control plane.

See evaluate.py for the real implementation (Day 6).

Architectural constraint (see docs/architecture-decisions.md AD-01, AD-02):
this module is called as an in-process function from inside the
POST /payments/create request handler. It is never exposed as its own
HTTP route (no "/guard/evaluate" endpoint), and it never calls an LLM.
It also never imports Razorpay or services.payments -- the Razorpay call,
if any, happens strictly after this module returns ALLOW, in
services/payments/service.py.
"""
