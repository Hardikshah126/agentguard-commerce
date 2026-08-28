# Architecture Decisions

This document records the decisions made after the PRD architecture review, and the
reasoning behind each one. It is the short version — `architecture.md`, `security.md`,
`data-model.md`, and `payment-flow.md` describe the resulting system in full.

Every decision below is judged against one test:

> **AI can request a financial action. AI cannot authorize or execute it.**

If a proposal doesn't make that property easier to guarantee or easier to verify, it
was cut, regardless of how "correct" it looked in isolation. This is a 13-day build,
not a production payments platform.

---

### AD-01: AgentGuard is an in-process module, not a service

**Decision:** AgentGuard is a Python module (`services/agentguard/`) called as a
function from inside the checkout/payment request handler, in the same process, same
request, same DB transaction as the order write. It is never invoked over HTTP as an
authorization step.

**Why:** A network call to a separate "guard" service creates a gap between "ask
permission" and "act" — two calls that something can race, skip, or reorder. A function
call has no such gap: the caller cannot reach Razorpay without passing through the
function's return value, because they're the same call stack. This closes the bypass
class entirely rather than mitigating it with policy ("callers must always check first").

**Rejected alternative:** AgentGuard as its own microservice with `POST
/guard/evaluate`, as the PRD's repo layout implied. Rejected because nothing forces
`/payments/create` to actually call it, and enforcing that by convention is exactly the
kind of thing that breaks under deadline pressure. See AD-02.

---

### AD-02: One endpoint performs the payment attempt; evaluation is not separately triggerable

**Decision:** There is exactly one endpoint that can cause money to move:
`POST /payments/create`. It internally calls the AgentGuard module, and only calls
Razorpay if the module returns `ALLOW`. There is no endpoint that performs an
authorization check as a standalone, externally-triggerable step.

A separate `GET /guard/decisions/{id}` endpoint exists, but it is **read-only** — it
returns a decision that was already made and persisted; calling it cannot cause a
decision to be made or a payment to be attempted. It exists purely so the AgentGuard UI
view can display the checks.

**Why:** The PRD's `POST /guard/evaluate` + `POST /payments/create` as two independently
callable endpoints is a bypass surface: nothing described stops a client from calling
`/payments/create` directly and skipping evaluation. Collapsing them into one endpoint
with one internal code path removes the question entirely — there is no second door.

---

### AD-03: `requested_amount` is kept, but demoted to "untrusted comparison input"

**Decision:** `request_payment()` (agent tool) and `POST /payments/create` (API) both
still accept `requested_amount`, per the explicit instruction to preserve the
₹5,098 → ₹50,980 failure demo. But it is used for exactly one thing: comparison against
AgentGuard's own recomputed amount, for the purpose of producing a `BLOCK` decision and
a mismatch reason string. It is never assigned to `orders.amount_paise`, never passed to
Razorpay, and never used to compute anything.

**Why this doesn't weaken AD-01/AD-02:** the property being protected is "the AI cannot
cause money to move for an amount it chose." That property holds regardless of whether
`requested_amount` exists in the request payload, because the amount that actually
reaches Razorpay is always `AgentGuard.derive_authoritative_amount(cart)` — a value the
AI has no path to influence. `requested_amount` becomes inert data used only to decide
ALLOW vs BLOCK, not an input to the charge.

**Alternative considered and rejected:** removing `requested_amount` from the tool
signature entirely, so amount-hallucination is structurally impossible rather than
caught after the fact. This is arguably the stronger design in isolation, but it deletes
the failure demo the PRD requires. Given the explicit instruction to keep the demo, this
document keeps the parameter but neutralizes it — the demo stays, the security property
doesn't depend on the AI behaving.

---

### AD-04: AgentGuard always recomputes the authoritative amount from live data

**Decision:** On every evaluation, AgentGuard reads `cart_items` and joins against
**live** `products.price_paise` (not the cached `cart.total_paise` column, not the
`cart_items.unit_price_paise` snapshot) to compute the authoritative amount. If the live
price differs from the item's snapshot price, that's a cart-integrity failure —
`BLOCK`, with a reason of `PRICE_DRIFT`, requiring the cart to be refreshed and
reconfirmed.

**Why:** `cart.total_paise` is a denormalized cache written by the cart service. Trusting
a cache as the authorization source just moves the trust problem one layer down instead
of removing it. Recomputing from products at evaluation time means a merchant price
change between "cart built" and "checkout" is caught, not silently charged either way.

---

### AD-05: Cart mutation invalidation has no "material change" judgment call

**Decision:** Any write to `cart_items` (add, remove, quantity change) unconditionally
increments `carts.version` and transitions any `ACTIVE` `customer_confirmations` row for
that cart to `SUPERSEDED`. There is no concept of an "immaterial" mutation that skips
invalidation.

**Why:** "Material" is a judgment call, and judgment calls are exactly what should not
sit on the path to "was this purchase actually approved." An unconditional rule is one
line of code and cannot be argued with. The cost — a customer occasionally having to
reconfirm after a trivial edit — is negligible next to the cost of a class of confirmation-bypass bugs.

Confirmations also carry a TTL (default 15 minutes, configurable) independent of cart
mutation, so a confirmation on an *unchanged* cart from an abandoned session can't be
replayed indefinitely. See `data-model.md` for the state machine.

---

### AD-06: Money is integer paise everywhere, with no conversion at the Razorpay boundary

**Decision:** `products.price_paise`, all cart/order amount columns, and every amount
compared or logged inside AgentGuard are integers in paise. Razorpay's Orders API
already expects amounts in the smallest currency unit (paise for INR), so **no
conversion happens at the Razorpay boundary at all** — the integer is passed through
unchanged. The only place a division by 100 / rupee formatting happens is the frontend
display layer.

**Why:** Floating-point money math is a well-known bug source, and a rupees/paise unit
mismatch at the Razorpay call is exactly the kind of error that would silently 100x or
1/100x a real charge. Storing paise natively removes the conversion step (and the bug
class) rather than adding a conversion step and hoping it's always applied correctly. It
also means AgentGuard's amount comparisons are always exact integer equality — no
epsilon/tolerance logic, which would otherwise be a way for a rounding "tolerance" to
accidentally launder a mismatch into an `ALLOW`.

---

### AD-07: Idempotency is a unique constraint, not a separate check-then-write table

**Decision:** The PRD's `idempotency_records` table is dropped. Idempotency is enforced
by a `UNIQUE` constraint on `guard_decisions.idempotency_key`, where
`idempotency_key = "checkout:{cart_id}:{cart_version}"`, computed server-side — never
supplied by the client or the AI. `POST /payments/create` attempts an insert; on a
unique-constraint conflict, it does not re-evaluate or re-call Razorpay — it fetches the
existing decision (and the order it produced, if any) and returns that outcome.

**Why:** A separate table checked with `SELECT ... then INSERT` races under concurrent
duplicate requests (double-click, retried request, two browser tabs) — both requests can
pass the `SELECT` before either commits the `INSERT`. A `UNIQUE` constraint makes the
database itself the race referee: exactly one insert wins, and the loser's conflict is
the idempotency signal, not a self-reported flag. Deriving the key from
`cart_id + version` (rather than accepting a client-generated key) also means the *same
logical checkout attempt* always collapses to the same key even if the client's own
retry logic is buggy or absent.

---

### AD-08: `REVIEW` is removed from the MVP decision model

**Decision:** AgentGuard returns exactly `ALLOW` or `BLOCK`. Requests above the merchant
transaction limit are `BLOCK`, full stop. There is no manual-review queue, no
`REVIEW` order state, no reviewer UI.

**Why:** The PRD introduced `REVIEW` in the transaction-limits example but never
specified a workflow, a UI, a data model field, or an acceptance criterion for it — it's
scaffolding for a feature that was never finished being specified. Building a
half-implemented third state is worse than not having it: it adds a state nothing
consumes, and "not fully handled" states are exactly where demo-day bugs live. `REVIEW`
can be reintroduced post-MVP if a real reviewer workflow is scoped.

---

### AD-09: Minimal auth — session tokens for customers, no network identity for the agent

**Decision:**
- **Customer/session:** an opaque bearer token is issued when a session is created,
  stored server-side as a hash bound to `session_id`. Every cart/checkout/confirm
  request must present it; the backend resolves `session_id` from the token and checks
  that the resource being touched (`cart_id`, etc.) belongs to that session. A
  client-supplied `session_id` or `customer_id` in a request body is never trusted for
  authorization — only the token is.
- **Agent identity:** the AI agent is **not a separate network principal**. It runs as
  server-side orchestration code inside the same backend process that handles the
  customer's request; its "tool calls" are ordinary Python function calls, not
  authenticated HTTP calls from an external caller. There is no network hop for an
  attacker to impersonate, so there is no agent credential to steal or spoof.
  `agent_id` is used for policy lookup and audit attribution (which merchant's agent,
  what permissions, what to write to `agent_actions`), not as an authentication
  mechanism — because for MVP scope (single merchant, single agent, no third-party
  agent integrations), there is nothing on the other side of a network boundary to
  authenticate.

**Why:** The PRD's "unauthorized agent" concern assumes the agent is a callable network
service with a spoofable identity. That's true if you build it as a microservice; it's
not true if the agent is just code the backend runs on the customer's behalf. Choosing
the latter removes the entire attack surface instead of building a token scheme to
defend a boundary that doesn't need to exist for this MVP. If a future version exposes
the agent as an external, independently-deployed service (e.g. a third-party AI buyer
per the PRD's non-goals), it would need real service-to-service auth (mTLS or signed
service tokens) at that point — explicitly out of scope now.

**Explicitly not built:** password auth, OAuth, multi-factor, role-based access control
beyond "is this the session that owns this cart." This is a guest-checkout-style model
consistent with the PRD's non-goal of "full authentication system."

---

### AD-10: Stock is revalidated at evaluation time and decremented atomically on success, not reserved on add-to-cart

**Decision:** Adding an item to a cart does not touch `products.stock`. At AgentGuard
evaluation time, each cart line is checked against **current** `products.stock`; if any
line's quantity exceeds available stock, the decision is `BLOCK` with reason
`OUT_OF_STOCK`. Stock is decremented only once, at the point an order is confirmed
`PAID`, using a single atomic conditional update
(`UPDATE products SET stock = stock - qty WHERE id = ... AND stock >= qty`), inside the
same transaction as the order's status transition.

**Why:** A reservation/hold system (decrement on add-to-cart, release on abandonment) is
the theoretically "correct" e-commerce answer, but it's a meaningfully larger feature —
expiring holds, release-on-timeout, hold visibility in the UI — for a problem the MVP
doesn't need to solve. The conditional atomic update at the point of actual payment
success prevents overselling (two concurrent last-unit checkouts: only one `UPDATE`
succeeds; the DB, not application logic, decides the winner) without a holds system.
The accepted tradeoff: a customer can add an item to their cart that later turns out to
be sold out by the time they confirm — this is caught and surfaced at evaluation time,
not silently allowed through.

---

### AD-11: Webhook signature verification is mandatory, added explicitly

**Decision:** `POST /webhooks/razorpay` verifies Razorpay's HMAC-SHA256 webhook
signature (using the webhook secret, distinct from the API key secret) before parsing
or acting on the payload. Requests that fail verification are rejected with 400 and
logged; they never reach order-state-transition logic.

**Why:** This was entirely absent from the original PRD despite being a named concern in
the review. Without it, `POST /webhooks/razorpay` is an unauthenticated endpoint that can
flip any order to `PAID`. It's a small addition with a large blast radius if skipped.

---

### AD-12: Reconciliation gets a dedicated, session-authenticated endpoint, not a hook inside the synchronous verify flow

**Decision:** `reconcile_order()` (`services/payments/service.py`, Day 8) was fully implemented and tested but had no production caller until Day 10. The fix is a new, minimal `POST /orders/{order_id}/reconcile`, session-authenticated the same way every other customer-facing endpoint is (bearer token → ownership check against the order's cart), calling `reconcile_order()` unmodified. No scheduler, no background worker, no new architecture layer.

**Rejected alternative:** folding the reconciliation call into `verify_and_mark_paid`'s invalid-checkout-signature branch (the approach this document's own Day 10 instructions named as preferred, pending inspection). Investigated and rejected: `verify_checkout_signature` is a purely local HMAC comparison (`razorpay_client.py`'s own docstring: "involves no network call to Razorpay at all") — it cannot itself time out or return an ambiguous *Razorpay* response, so it doesn't match payment-flow.md §5's actual trigger condition ("timeout/ambiguous response from... the checkout verification step"). More importantly, this codebase already has a deliberate, tested security invariant that an invalid/forged checkout signature causes **zero state change** (`tests/api/test_payments.py::test_verify_with_invalid_signature_makes_no_state_change` — order stays `PENDING_PAYMENT`, cart stays `LOCKED`, stock untouched). Routing a failed signature check into a live Razorpay lookup would silently weaken that invariant — an attacker-supplied garbage signature would now trigger a real network call and potentially a real state transition. Preserving a pre-existing, tested security property took priority over the suggested integration point once the two were shown to conflict.

**Why this doesn't need a scheduler:** the one other place a genuinely ambiguous Razorpay response could occur — `create_order()` timing out during `POST /payments/create` — already has its own correct handling (`RazorpayOrderCreationError`; no `orders` row is ever created for that attempt, so there is nothing to reconcile against). The only order state a real customer session can be looking at without a definitive answer is "I have an order id, and I don't know if it's paid" — exactly what the new endpoint answers, on demand, without needing to run for orders nobody is asking about.

---

### AD-13: `agent_actions` table (data-model.md) is not built

**Decision:** Deferred, not built. `data-model.md` fully specifies this table (per-tool-call log: `agent_id`, `session_id`, `tool`, `arguments`, `result`) but no migration creates it and nothing writes to it.

**Why:** No Day 1-9 deliverable actually required a per-tool-call audit trail — every money-relevant event is already captured in `guard_decisions` (the AgentGuard decision itself, with `checks`/`reasons`/both amounts) and `audit_logs` (the payment lifecycle). Building `agent_actions` properly also means building `security.md` §4's redaction rule for real (arbitrary LLM-influenced argument dicts, unlike the payments module's own hand-built, fixed-shape audit inputs) — genuine, non-trivial, additive work, not a hardening fix. Reintroduce if a future scope genuinely needs a tool-call-level trace.

---

### AD-14: `policies` table (data-model.md) is not built

**Decision:** Deferred, not built. Matches `data-model.md`'s own stated intent for this table: the one policy value AgentGuard actually reads (`max_autonomous_amount`) is deliberately sourced from `merchants.max_autonomous_amount_paise` directly, not this table, because it's on evaluate()'s hot path. `data-model.md` itself already predicts the table may go unused: "kept... because the PRD names it and it costs nothing to have, but it is not on AgentGuard's critical path for MVP." Its absence changes nothing functionally.

---

### AD-15: Standalone AgentGuard view, Audit view, and `GET /guard/decisions/{id}` are not built

**Decision:** Deferred. `architecture.md` §1 names three frontend views (Customer Shopping, AgentGuard, Audit) and §5 lists a read-only `GET /guard/decisions/{id}`; only the shopping view exists, with the AgentGuard ✓/✗ decision rendered inline (`apps/web/src/components/PaymentPanel.tsx`) rather than as its own page, and no Audit view or decision-read endpoint exists.

**Why this is not a Day 10 gap:** `implementation-plan.md` itself schedules "AgentGuard decision screen polish" and "Audit trail view polish" for **Day 12** (UI + documentation polish), not Day 1-10. The underlying data both views would render (`guard_decisions`, `audit_logs`) is fully captured today — this is a rendering/routing gap, not a missing-data gap — and the live decision is already fully visible during the actual Day 9 failure-demo/recovery flow, which is what the demo requires. Build if Day 12 is reached; not a hardening item.

---

### AD-16: The full `audit_logs` example trace (CUSTOMER_INTENT / CATALOG_SEARCH / CART_UPDATED / AGENTGUARD_EVALUATION) is not persisted

**Decision:** Deferred. `data-model.md`'s `audit_logs` section names a fuller example trace; only `PAYMENT_SUCCESS`, `PAYMENT_FAILED`, and `PAYMENT_RECONCILIATION` are ever written, from `services/payments/service.py` only. This is not an oversight — the Day 8 migration's own header comment already scopes this table's Day 8 work to "exactly the payment lifecycle... not a general-purpose event log."

**Why:** AgentGuard's own ALLOW/BLOCK decision is not lost — it's fully recorded in `guard_decisions`, arguably in a more useful shape for that specific event (checks/reasons/both amounts already broken out) than a generic `audit_logs` row would be. Writing `CUSTOMER_INTENT`/`CATALOG_SEARCH`/`CART_UPDATED`/`AGENTGUARD_EVALUATION` rows would mean adding write call sites in `services/agent/orchestrator.py`'s tool loop and `apps/api/routes/payments.py`'s handler — real, scoped feature work appropriate for a future audit-trail deliverable, not a Day 10 fix to an existing broken behavior (nothing is broken; the data just isn't duplicated into a second table).

---

### AD-17: `orders.status` never explicitly transitions through `PROCESSING`

**Decision:** Left as-is. `data-model.md`/`payment-flow.md`'s legal-transitions diagram lists `PENDING_PAYMENT → PROCESSING → PAID/FAILED/UNKNOWN`; the implementation goes straight from `PENDING_PAYMENT` to a terminal/`UNKNOWN` status. The `orders.status` `CHECK` constraint still permits `PROCESSING` as a value.

**Why:** No code anywhere branches on `PROCESSING` being set, so this is a cosmetic gap in the literal state-diagram realization, not a functional one. Writing it explicitly would require picking a single, correctly-owned moment to set it (frontend opening the Razorpay checkout modal? first webhook delivery? the synchronous verify call itself?) that has no obvious, uniquely-correct owner in the current request/response-shaped architecture — inventing one is exactly the kind of new-architecture decision Day 10's hardening-only scope should not make unilaterally.

---

### AD-18: Webhook signature failures are not written to `audit_logs` (reaffirmed, unchanged)

**Decision:** Preserved as-is, per explicit Day 10 instruction. `audit_logs.session_id` is `NOT NULL` (`data-model.md`), and a pre-signature-verification webhook request has no associated session — so `apps/api/routes/webhooks.py` logs a signature failure via the server logger only (`logger.warning`, already documented in that file's own "KNOWN DEVIATION" docstring), never fabricates a session id, and never attempts the `audit_logs` insert.

**Why this is safe to leave alone:** the endpoint still returns 400 on a bad signature and never reaches order-state-transition logic (AD-11 fully holds) — this is an observability gap in the Audit trail (a rejected webhook is visible in server logs, not in the Audit view), not a security or correctness gap. Fixing it for real means an explicit schema decision (making `audit_logs.session_id` nullable, or introducing a sentinel/system session) that `data-model.md` does not currently sanction — exactly the kind of ambiguous, spec-affecting change Day 10's instructions say to report rather than silently make.

---

## Summary table

| # | Area | Decision |
|---|---|---|
| AD-01 | AgentGuard placement | In-process module, not a service |
| AD-02 | Authorization endpoint | One payment endpoint; evaluation not separately callable |
| AD-03 | `requested_amount` | Kept for the demo; untrusted, comparison-only, never authoritative |
| AD-04 | Authoritative amount | Recomputed live from `products` at evaluation time |
| AD-05 | Cart invalidation | Any mutation invalidates confirmation, unconditionally; + TTL |
| AD-06 | Money representation | Integer paise everywhere; no boundary conversion |
| AD-07 | Idempotency | DB unique constraint, server-derived key from cart+version |
| AD-08 | Decision model | `ALLOW` / `BLOCK` only; `REVIEW` removed |
| AD-09 | Auth model | Session token for customers; agent has no network identity |
| AD-10 | Inventory | Revalidate at evaluation; atomic conditional decrement on success |
| AD-11 | Webhooks | Mandatory signature verification |
| AD-12 | Reconciliation trigger (Day 10) | Dedicated `POST /orders/{order_id}/reconcile`, not folded into sync verify |
| AD-13 | `agent_actions` table (Day 10) | Deferred — not built, no Day 1-9 deliverable needed it |
| AD-14 | `policies` table (Day 10) | Deferred — not built, matches data-model.md's own stated intent |
| AD-15 | AgentGuard/Audit standalone views (Day 10) | Deferred to Day 12 per implementation-plan.md; decision itself already visible inline |
| AD-16 | Full `audit_logs` event trace (Day 10) | Deferred — payment lifecycle only; AgentGuard decision fully captured in `guard_decisions` |
| AD-17 | `orders.status` `PROCESSING` (Day 10) | Left unwritten — cosmetic gap, no code depends on it |
| AD-18 | Webhook signature failures + `audit_logs` (Day 10) | Reaffirmed as-is — server-log only, per `data-model.md`'s NOT NULL `session_id` |
