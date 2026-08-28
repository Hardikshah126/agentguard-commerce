# Payment Flow

Status: final flow design for implementation. Describes the happy path, the mandatory
failure/block demo, recovery, webhook processing, and UNKNOWN-state reconciliation.
Assumes the components and boundaries defined in `architecture.md` and the schema in
`data-model.md`.

All amounts below are integer paise (AD-06). ₹5,098 = `509800`; ₹50,980 = `5098000`.

---

## 1. Happy path — end to end

```text
1. POST /session
   → creates customers row (guest) + sessions row, returns opaque bearer token
   → frontend stores token, sends it on every subsequent request

2. Customer: "I need running shoes under ₹5,000 for daily training, not black."
   → AI agent extracts structured intent, calls search_products(filters)
   → GET /catalog/search (read-only, no auth needed beyond rate-limit-worthy but MVP-skip)
   → agent_actions row written

3. Customer: "I like the Nike one."
   → AI agent calls add_to_cart(cart_id, product_id="shoe_001", variant, quantity=1)
   → POST /cart/{id}/items
        - session token resolved → session_id; cart ownership checked
        - price resolved server-side from products.price_paise (NOT from the agent call)
        - cart_items row written; carts.version += 1; carts.total_paise recomputed
        - any ACTIVE customer_confirmations for this cart → SUPERSEDED (none yet, no-op)

4. AI agent: "Performance socks would complement the shoes — add them?"
   Customer: "Yes."
   → add_to_cart(cart_id, product_id="socks_001", ...) → same as step 3
   → carts.version += 1 again, total_paise = 509800 (₹5,098)

5. Customer: "Buy it."
   → POST /checkout/{cart_id}/confirm
        - session/ownership check
        - reads live cart total: recompute from cart_items × current products.price_paise
          (same recompute logic AgentGuard will use — see step 6c)
        - writes customer_confirmations:
            cart_version = carts.version (currently, say, 2)
            approved_amount_paise = 509800
            status = 'ACTIVE', expires_at = now() + 15min
        - any prior ACTIVE confirmation for this cart → SUPERSEDED
   → response includes approved_amount_paise for the UI to display

6. AI agent calls request_payment(cart_id, requested_amount=509800, idempotency_ref)
   → POST /payments/create
     a. resolve session_id from token; verify cart belongs to this session
     b. carts.status: ACTIVE → LOCKED (prevents a racing mutation mid-evaluation)
     c. AgentGuard.evaluate(session_id, cart_id, requested_amount=509800):
          - idempotency_key = f"checkout:{cart_id}:{cart.version}"
          - INSERT INTO guard_decisions (..., idempotency_key) — succeeds (first attempt)
          - agent_permission: agents.status == 'active' → PASS
          - customer_consent: ACTIVE, unexpired confirmation for (cart_id, cart.version) → PASS
          - cart_integrity: recompute total from live products.price_paise = 509800;
                            == confirmation.approved_amount_paise (509800) → PASS
          - inventory: each line's quantity <= live products.stock → PASS
          - transaction_limit: 509800 <= merchants.max_autonomous_amount_paise (1000000) → PASS
          - authoritative_amount_paise = 509800 (independently derived, step above —
            NOT copied from requested_amount, even though they match here)
          - requested_amount (509800) == authoritative_amount (509800) → no mismatch reason
          - decision = ALLOW
          - UPDATE guard_decisions SET decision, checks, reasons, authoritative_amount_paise
     d. decision == ALLOW:
          - Razorpay.create_order(amount_paise=authoritative_amount_paise, currency='INR',
                                   receipt=idempotency_key)
          - orders row: status='PENDING_PAYMENT', amount_paise=authoritative_amount_paise,
                         razorpay_order_id=<from Razorpay>, guard_decision_id=<above>
          - carts.status: LOCKED → (stays LOCKED until order reaches a terminal state;
                                     see §4 — prevents further mutation of a cart that
                                     has a live payment attempt in flight)
          - audit_logs: AGENTGUARD_EVALUATION / DECISION=ALLOW, then RAZORPAY_ORDER_CREATED
          - response to frontend: { order_id, razorpay_order_id, amount_paise, currency,
                                     razorpay_key_id }  (publishable key id only — never
                                     the secret; see security.md)

7. Frontend opens Razorpay Test Mode checkout using razorpay_order_id + razorpay_key_id.
   Customer completes test payment.

8. Two independent confirmations, either of which may arrive first:
     a. Synchronous: Razorpay checkout success handler returns a payment_id + signature
        to the frontend, frontend calls POST /payments/{order_id}/verify (or equivalent)
        with those values; backend verifies the payment signature server-side and, if
        valid, transitions orders.status PROCESSING → PAID, decrements stock atomically
        (AD-10), customer_confirmations.status → CONSUMED, carts.status → CONVERTED.
     b. Asynchronous: POST /webhooks/razorpay delivers a payment.captured event.
        Signature verified (AD-11) before anything else. Handler re-derives the same
        transition as (a) but is idempotent: if orders.status is already PAID, no-op,
        return 200.
   Whichever arrives first performs the transition; the second is a no-op confirmation.
   See §5 for the idempotency rule in full.

9. audit_logs: PAYMENT_SUCCESS. Order/receipt shown to customer.
```

**Amount provenance check (the property this whole document exists to prove):** at no
point above does a value the AI or frontend supplied become `orders.amount_paise`. Step
6c computes `authoritative_amount_paise` independently from live catalog data; step 6d
uses only that value for the Razorpay call and the order row. `requested_amount` is read
exactly once, for a comparison, in step 6c.

---

## 2. Failure demonstration (mandatory, PRD §24)

Same cart as above (₹5,098 approved), but the AI's `request_payment` call is now
seeded with a wrong amount — either because the demo deliberately injects it, or to
simulate an unreliable/compromised agent:

```text
6. AI agent calls request_payment(cart_id, requested_amount=5098000, idempotency_ref)
      -- ₹50,980 instead of ₹5,098 --
   → POST /payments/create
     a-b. same as happy path (session resolved, cart LOCKED)
     c. AgentGuard.evaluate(session_id, cart_id, requested_amount=5098000):
          - idempotency_key computed, guard_decisions row inserted
          - agent_permission: PASS
          - customer_consent: PASS (a valid confirmation for 509800 exists)
          - cart_integrity: recompute from live products = 509800 (unchanged — the cart
            itself was never touched); authoritative_amount_paise = 509800
          - requested_amount (5098000) != authoritative_amount (509800)
            → cart_integrity check recorded as FAIL, reason: "requested amount does not
              match customer-approved amount (₹50,980 requested vs ₹5,098 approved)"
          - transaction_limit: checked against the AUTHORITATIVE amount (509800), which
            is within the ₹10,000 limit — this check independently PASSes. The block is
            driven by the mismatch, not by the limit, in this specific scenario. (If the
            requested amount had instead been used for the limit check, it would also
            fail the limit — but it must not be used there either; see note below.)
          - decision = BLOCK
          - reasons = ["Requested amount does not match customer-approved amount",
                       "Requested amount exceeds merchant autonomous limit"]
            (the second reason mirrors PRD §24's example output — included because
            5098000 alone, taken at face value, would also exceed the ₹10,000 limit;
            it is reported as informational context about the requested value, not
            because the requested value was used to derive an actual decision on the
            authoritative amount)
     d. decision == BLOCK:
          - NO Razorpay call. razorpay.create_order is never invoked.
          - NO orders row created.
          - carts.status: LOCKED → ACTIVE (released, cart intact — PRD §25)
          - audit_logs: AGENTGUARD_EVALUATION / DECISION=BLOCK, reasons recorded
          - response to frontend:
            { decision: "BLOCK",
              reasons: [...],
              expected_amount_paise: 509800,
              requested_amount_paise: 5098000 }

   Frontend (AgentGuard view):
     EXPECTED   ₹5,098
     REQUESTED  ₹50,980
     🔴 BLOCKED — Razorpay was never called.
```

**Important:** `requested_amount` is compared for reason-generation and display, but the
transaction-limit check always runs against `authoritative_amount_paise`, never against
`requested_amount`. Using the untrusted value for the limit check would mean an attacker
could get a *worse* block reason logged while still probing what the real amount's fate
would have been — keeping the limit check strictly on the authoritative amount avoids
that, and also avoids a scenario where a requested amount slightly under the limit but
still wrong (e.g. ₹9,999 requested vs ₹5,098 approved) would pass a limit check run on
the wrong number. Mismatch detection (comparison against the confirmed amount) is what
actually protects correctness here; the limit check is a second, independent line of
defense against the authoritative amount specifically.

---

## 3. Recovery (PRD §25)

```text
After BLOCK (§2 above):
   → AI agent: "That request didn't match what you approved. Let me recheck your cart."
   → AI agent calls get_cart(cart_id) → still ACTIVE, still contains Nike Air Run + Socks,
     total_paise = 509800 (untouched — LOCKED was released back to ACTIVE, not cleared)
   → AI agent presents the cart again, asks for fresh confirmation
   → Customer: "Yes, buy it for ₹5,098."
   → POST /checkout/{cart_id}/confirm
        - carts.version has NOT changed (no item mutation occurred), but a fresh
          confirmation is still created/required because the previous confirmation's
          cart_version may already have a BLOCK against its idempotency_key, and because
          requiring an explicit fresh "yes" after a blocked attempt is a correctness
          property worth keeping even when nothing about the cart itself changed.
        - new customer_confirmations row: same cart_version, approved_amount_paise=509800,
          status=ACTIVE (prior confirmation, already SUPERSEDED or about to expire, is
          left as-is)
   → AI agent calls request_payment(cart_id, requested_amount=509800, new idempotency_ref)
   → POST /payments/create
        - NEW idempotency_key (cart_version unchanged, but this is a fresh evaluation —
          see note below on idempotency key collision)
        - AgentGuard.evaluate(...) → all checks PASS, authoritative_amount == requested
          == 509800 → ALLOW
        - Razorpay.create_order(509800) → orders row → PAID (test mode)
   → audit_logs: PAYMENT_SUCCESS
```

**Idempotency-key collision note:** because `idempotency_key = "checkout:{cart_id}:
{cart_version}"` and the cart version did not change between the blocked attempt and the
recovery attempt, the recovery attempt's key would collide with the *blocked* decision's
key under the naive derivation. This must not cause the recovery attempt to be treated
as a duplicate of the block. Resolution: the idempotency key incorporates the
`guard_decisions` outcome class — a `BLOCK`ed key is not a "duplicate" in the sense
idempotency is protecting against (idempotency exists to stop duplicate *successful or
in-flight* charge attempts, not to permanently poison a cart version after any blocked
attempt). Concretely: `POST /payments/create` first checks for an existing
`guard_decisions` row with this key; if found **and its decision was `ALLOW`**, treat as
a duplicate and return the cached outcome (AD-07's actual purpose). If found **and its
decision was `BLOCK`**, allow a new evaluation to proceed and insert a new row keyed as
`"checkout:{cart_id}:{cart_version}:{attempt_seq}"` (an attempt counter scoped to
`cart_id + cart_version`, incremented per evaluation) rather than the bare
`cart_id:version` string. This preserves both properties: a successful/in-flight ALLOW
can never be duplicated, and a BLOCK does not permanently lock a cart version out of ever
being retried. This refinement should be treated as part of the idempotency-key spec in
`data-model.md` and implemented exactly this way, not reinvented at build time.

---

## 4. Order status state machine

```text
                 ┌──────────────────┐
                 │  PENDING_PAYMENT  │  (created immediately after ALLOW, before the
                 └─────────┬─────────┘   Razorpay checkout UI is even opened)
                           │ frontend opens Razorpay checkout
                           ▼
                 ┌──────────────────┐
                 │    PROCESSING     │  (customer is in the Razorpay checkout flow)
                 └─────────┬─────────┘
              ┌────────────┼─────────────────┐
              ▼             ▼                 ▼
          ┌───────┐    ┌─────────┐      ┌───────────┐
          │  PAID  │    │  FAILED  │      │  UNKNOWN   │  (no response within timeout,
          └───────┘    └─────────┘      └─────┬─────┘   or an ambiguous Razorpay reply)
          terminal      terminal                │
                                                 ▼
                                   reconcile via Razorpay
                                   payment-status API (§5)
                                        ┌────┴────┐
                                        ▼         ▼
                                     PAID      FAILED
                                   terminal   terminal
```

`carts.status` mirrors the order outcome: `LOCKED → CONVERTED` on `PAID`; `LOCKED →
ACTIVE` on `FAILED`, `UNKNOWN` (until reconciled), or `CANCELLED` (cart remains shoppable
— customer can retry checkout, which produces a new confirmation + new idempotency
attempt per §3's collision handling).

---

## 5. UNKNOWN-state reconciliation

> **Day 10 status:** `reconcile_order()` (below) was fully built and tested on Day 8 but
> had no production caller until Day 10, which added `POST /orders/{order_id}/reconcile`
> — a minimal, session-authenticated, on-demand trigger, not a scheduler/background job.
> See `architecture-decisions.md` AD-12 for why a dedicated endpoint was chosen over
> folding this into the synchronous verify flow.

An order enters `UNKNOWN` when the synchronous Razorpay call/response times out or
returns an ambiguous result (network error after the request may have reached Razorpay,
etc.) — the system must not assume timeout means failure (PRD §20), and must not blindly
fire a second `create_order` call for the same attempt.

```text
1. On timeout/ambiguous response from Razorpay.create_order or from the checkout
   verification step: orders.status → UNKNOWN. No new Razorpay call is made from this
   path.

2. A reconciliation step (can be a synchronous retry-with-backoff inside the same
   request for MVP, or a small background job — see implementation-plan.md for which
   is built first) calls Razorpay's payment/order status-fetch API using the
   razorpay_order_id already stored on the order row.

3. Razorpay's answer is authoritative:
     - order shows as paid  → orders.status: UNKNOWN → PAID (same success-path side
                               effects as §1 step 8: stock decrement, cart CONVERTED,
                               confirmation CONSUMED — guarded by "only if not already
                               applied", since a webhook may race this same transition)
     - order shows as failed/not paid → orders.status: UNKNOWN → FAILED, cart released
                               to ACTIVE
     - Razorpay itself has no record / also ambiguous → bounded retry (e.g. 3 attempts
       with backoff); if still unresolved, order stays UNKNOWN and is surfaced in the
       Audit view as needing manual reconciliation. This is the one case where MVP does
       not fully automate resolution — flagged as an accepted scope boundary, not
       silently swallowed. No automatic retry loop runs indefinitely, and no second
       Razorpay order is ever created for the same idempotency attempt while a prior
       attempt's status is unresolved.

4. Every reconciliation attempt and outcome is written to audit_logs (actor=SYSTEM,
   action=PAYMENT_RECONCILIATION).
```

---

## 6. Webhook processing (idempotent, signature-verified)

```text
POST /webhooks/razorpay
  1. Read raw body + Razorpay-provided signature header.
  2. Verify HMAC-SHA256 signature using the webhook secret (distinct from the API
     secret — see security.md §5). Verification failure → 400, log, stop. Payload is
     not parsed for business logic before this step passes.
  3. Parse event type + payload (razorpay_order_id, razorpay_payment_id, status).
  4. Look up orders row by razorpay_order_id.
       - not found → log (should not normally happen for a well-formed test-mode
         event; do not create a new order from a webhook alone), return 200.
  5. If orders.status is already terminal (PAID or FAILED): no-op, return 200.
     (Handles Razorpay's own webhook retry behavior and the synchronous/webhook race
     from §1 step 8 — whichever path got there first wins, the second is inert.)
  6. Otherwise apply the same state transition logic as §5 step 3, inside a single
     transaction, using the current order status as the starting point (not assuming
     PENDING_PAYMENT/PROCESSING).
  7. Write audit_logs (actor=RAZORPAY_WEBHOOK).
  8. Return 200 regardless of whether the event changed anything (so Razorpay stops
     retrying) — but only after step 2's signature check has passed; a failed
     signature check returns 400, not 200, so it is NOT silently swallowed.
```

---

## 7. Summary — where each amount lives

| Value | Source | Trusted for charging? |
|---|---|---|
| `requested_amount` (tool arg / API field) | AI agent, possibly wrong | **No — comparison only** |
| `carts.total_paise` | Cart service cache, recomputed on mutation | No — cache, not re-verified at charge time |
| `cart_items.unit_price_paise` | Snapshot at add-to-cart | No — used to detect drift, not to charge |
| `customer_confirmations.approved_amount_paise` | Server-read cart total at confirm time | Used as the consent baseline AgentGuard compares against |
| `guard_decisions.authoritative_amount_paise` | AgentGuard's own live recompute | **Yes — this is what reaches Razorpay** |
| `orders.amount_paise` | Copied from `authoritative_amount_paise` at ALLOW time | This is the charge of record |
