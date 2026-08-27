"""Razorpay client wrapper and payment orchestration.

razorpay_client.py: the ONLY module that may import the Razorpay secret
key (docs/security.md section 3).

service.py: create_payment() -- "the only door" (AD-01/AD-02). Called from
apps/api/routes/payments.py (HTTP) and services/agent/tools.py's
execute_request_payment (the only AI tool that can reach it) -- both call
this SAME function, not separate implementations.
"""
