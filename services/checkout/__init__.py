"""Customer confirmation + checkout initiation (Day 5).

Deliberately narrow: this package writes and reads `customer_confirmations`
and gates "is this cart ready for a payment attempt", nothing more. It does
NOT call AgentGuard, does NOT call Razorpay, does NOT create an `orders`
row, and does NOT write `guard_decisions` -- those are Day 6+
(docs/implementation-plan.md). No function here ever accepts a price,
subtotal, total, currency, or approved amount as a caller-supplied
argument; every financial value is read from the database (AD-04's
"recompute live from products" principle applied one step earlier than
AgentGuard will apply it).
"""
