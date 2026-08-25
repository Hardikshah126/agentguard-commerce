"""Razorpay client wrapper and order/payment state management.

Not implemented yet as part of the application — see docs/implementation-plan.md,
Day 8 (webhooks + state machine) and Day 5 (first live payment, using the Razorpay
client proven standalone by scripts/spike_razorpay.py on Day 1).

Architectural constraint (see docs/security.md §3): this is the ONLY module
that may import the Razorpay secret key. It must never be imported by
services/agent.
"""
