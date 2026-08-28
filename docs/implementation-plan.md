# Implementation Plan (13 days)

Status: final build sequence, revised from the PRD's original day-by-day plan based on
the architecture review. Two structural changes from the PRD's plan, both reasoned about
below:

1. **Razorpay integration starts on Day 1, not Day 8.** Payment-gateway sandbox setup,
   webhook delivery (needs a local tunnel), signature verification, and test-card
   quirks are the kind of unknown-unknowns that should be de-risked with 12 days of
   runway left, not discovered with 5.
2. **A full end-to-end happy path (with a stubbed always-`ALLOW` AgentGuard) is a named
   milestone at Day 5**, before AgentGuard's real checks are built. This directly serves
   the stated priority: get the happy path working early, then build the failure demo on
   top of a proven pipe — rather than building every component in isolation and
   integrating everything for the first time near the deadline.

The failure-demo day moves earlier accordingly (Day 9, was Day 10), because once real
AgentGuard checks exist (Day 6–7), the block demo is mostly UI + feeding it a bad number
— it doesn't need its own multi-day slot separate from AgentGuard's core build.

---

## Day 1 — Foundation + Razorpay de-risking

```text
Repository structure (per architecture.md — single backend app, no agentguard
  microservice)
Backend skeleton (FastAPI), frontend skeleton (Next.js)
Database provisioned, connection configured
Environment configuration (.env.example with Razorpay key names, no real secrets)
merchants / agents / products / customers schema (data-model.md) — first migration
Seed script: UrbanKicks catalog (PRD §7), single merchant, single agent row
Razorpay Test Mode account created; key id + secret + webhook secret obtained
Throwaway script: create one Razorpay test order and complete one test payment
  end-to-end, OUTSIDE the app — proves the account/sandbox/webhook-tunnel setup works
  before anything else depends on it
Local webhook delivery path set up (tunnel to localhost) and one test webhook received
  and logged (signature verification can come later, but "a webhook reaches this
  machine at all" is worth confirming on Day 1)
```

**Exit check:** a script outside the app can create a Razorpay test order, pay it, and
receive a webhook locally. If this doesn't work, it's a Day 1 problem, not a Day 8
problem.

---

## Day 2 — Catalog

```text
products table fully seeded (10-20 items, 5+ polished, 2-3 with variants — PRD §29)
GET /catalog/search (structured filtering: category, brand, price, color)
GET /products/{id}
Frontend: product card rendering (image, name, price formatted from paise, brand,
  color, attributes, availability)
```

Customer can browse real products through the UI. No AI yet.

---

## Day 3 — Session/auth scaffolding + AI shopping

```text
POST /session (opaque token issuance, session_token_hash storage — security.md §2)
sessions / customers tables wired to real auth checks (every subsequent endpoint from
  here on requires and validates the token)
AI agent: intent extraction, search_products tool, get_product tool, recommend_products
Preference refinement (color/brand/attribute updates conversationally)
```

Demo: "Running shoes under ₹5K, not black" → real, correct products.

**Why auth lands here, not Day 1:** it has nothing to build against until the catalog
(public, no auth needed) exists; bundling it with the first authenticated flows (cart)
avoids building it speculatively.

---

## Day 4 — Cart + upsell

```text
carts / cart_items schema (data-model.md), version column, unconditional
  invalidation-on-mutation wired in from the start (AD-05) — do not build a
  "material change" special case at all, so there's nothing to remove later
add_to_cart / remove_from_cart / get_cart tools + endpoints (no price parameter,
  per architecture.md §4 — enforce this in the tool schema itself, not just the
  handler)
Deterministic total calculation (integer paise throughout — AD-06; this is the day
  the paise convention needs to be correct everywhere, since every later day builds on
  cart totals)
Upsell engine (complementary product suggestion, e.g. socks for shoes)
Cart UI
```

---

## Day 5 — Confirmation + stubbed AgentGuard + first real end-to-end payment

```text
customer_confirmations schema + POST /checkout/{cart_id}/confirm (server reads live
  cart total — never accepts an amount from the client)
A stub AgentGuard.evaluate() that performs ONLY the idempotency insert (real unique
  constraint, real dedup) and otherwise always returns ALLOW with
  authoritative_amount_paise = the live recomputed cart total (this part is NOT
  stubbed — even the stub must derive the amount independently, never from
  requested_amount, so Day 6-7 replaces logic without changing the amount-provenance
  guarantee)
POST /payments/create wired to the stub, then to the real Razorpay client module
  built/proven on Day 1
Frontend: Razorpay Test Mode checkout UI wired up
```

**Exit check (the most important milestone in the plan):** one real customer-shaped
session — chat → search → select → upsell → cart → confirm → pay — completes an actual
Razorpay Test Mode payment through the real UI, end to end. Everything from here on
replaces or adds to pieces of an already-working pipe, rather than integrating
previously-isolated pieces for the first time near the deadline.

---

## Day 6 — AgentGuard core (real checks, replacing the stub)

```text
guard_decisions schema (data-model.md)
Real checks: agent_permission, customer_consent, cart_integrity (live price recompute
  — AD-04), transaction_limit
Decision model: ALLOW / BLOCK only (AD-08 — do not add a REVIEW branch even as a stub;
  it has no consumer)
AgentGuard view (frontend): renders guard_decisions.checks as the ✓/✗ list (PRD §32)
```

---

## Day 7 — Inventory + idempotency hardening + policies

```text
Inventory check wired into AgentGuard (AD-10): live stock validation at evaluation
Atomic conditional stock decrement wired into the PAID transition (not before)
Idempotency-key derivation finalized including the attempt-sequence handling for a
  BLOCK-then-retry on the same cart_version (payment-flow.md §3's collision note —
  build this now, before the failure-demo day needs it)
merchants.max_autonomous_amount_paise wired as the live limit source (not the generic
  policies table — data-model.md's note on why)
carts.status LOCKED/ACTIVE/CONVERTED transitions wired through the full evaluate/
  ALLOW/BLOCK path
```

---

## Day 8 — Webhooks + payment state machine

```text
Webhook signature verification (security.md §5) — built against the real webhook
  secret obtained Day 1
Idempotent webhook handler (payment-flow.md §6) — no-op on already-terminal orders
orders.status state machine fully wired: PENDING_PAYMENT → PROCESSING → PAID/FAILED/
  UNKNOWN
UNKNOWN reconciliation: status-fetch call against Razorpay using the stored
  razorpay_order_id, bounded retry, terminal "needs manual reconciliation" fallback
  (payment-flow.md §5)
audit_logs integration across the full payment lifecycle
```

This lands on Day 8 (not earlier) deliberately — it's real hardening work on top of a
payment rail that's already been proven twice (Day 1 script, Day 5 first live payment),
so debugging is isolated to state-machine/webhook logic, not "is the sandbox even
reachable."

---

## Day 9 — Failure demonstration

```text
Deliberate requested_amount mismatch path wired into the UI (customer approves ₹5,098,
  AI/demo control requests ₹50,980)
AgentGuard view shows EXPECTED vs REQUESTED, ❌ per failing check, 🔴 BLOCKED
Explicit UI/log confirmation that Razorpay was never called for the blocked attempt
  (e.g. no razorpay_order_id anywhere in the trace for that attempt)
Recovery flow: recalculate, fresh confirmation, ALLOW, real Razorpay payment, SUCCESS
  (payment-flow.md §3)
```

This is mostly assembly at this point: AgentGuard's real mismatch detection has existed
since Day 6; this day is about the demo-facing presentation of a block and a recovery,
not new authorization logic.

---

## Day 10 — Hardening buffer

```text
Fix whatever Days 1-9 surfaced (there is always something)
Concurrency check: two near-simultaneous "Buy it" clicks on the same cart — confirm
  idempotency-key uniqueness actually prevents a duplicate order under a real race,
  not just sequential testing
Redaction rule (security.md §4) audit — grep the codebase for the Razorpay secret env
  var name and confirm it only appears in the payments module
```

The original PRD plan had no buffer day; this plan takes it from the days that were
freed up by moving the failure demo earlier and starting Razorpay integration sooner.

### Day 10 — actual (hardening only, filled in after a full Day 1-9 audit)

A complete Day 1-9 audit (git/DB/secrets, day-by-day, payment security, concurrency,
LLM/tools/frontend/tests) found no Critical or High findings — verdict READY FOR DAY 10.
Day 10 work was scoped to exactly what that audit surfaced:

1. **Reconciliation trigger** — `reconcile_order()` (Day 8) had zero production callers.
   Added `POST /orders/{order_id}/reconcile` (session-authenticated, on-demand, no
   scheduler) — see `architecture-decisions.md` AD-12.
2. **Documentation reconciliation** — nine doc/implementation mismatches the audit found
   were resolved by recording each as a deliberate, reasoned deferral rather than by
   building unneeded scope: AD-13 (`agent_actions`), AD-14 (`policies`), AD-15 (standalone
   AgentGuard/Audit views, `GET /guard/decisions/{id}` — both already scheduled for Day
   12, not skipped), AD-16 (full `audit_logs` trace), AD-17 (`orders.status PROCESSING`),
   AD-18 (webhook signature failures + `audit_logs.session_id`, reaffirmed unchanged).
3. **Test cleanup** — renamed a stale Gemini-era test
   (`test_chat_endpoint_returns_503_when_groq_key_not_configured`), no behavior change.
4. **Concurrency hardening (optional) — not applied.** Investigated adding a `UNIQUE`
   constraint on `orders.guard_decision_id` to close the already-safe, already-tested
   residual ALLOW-commit-to-order-insert race window. Not added: `data-model.md` does not
   specify this constraint, the existing application-level guard
   (`create_payment`'s `decision.confirmation_id is None` check) already makes a
   duplicate insert structurally unreachable — confirmed by an empty
   `orders.guard_decision_id` duplicate-count query against the live DB and by
   `tests/payments/test_concurrency.py` passing — and adding an undocumented schema
   constraint is exactly the kind of change these instructions say to report rather than
   silently make. Left as a reported, optional future item.
5. **Catalog seed (low priority) — not applied.** Only 5 of the images referenced by
   `database/seed/seed_day1.py` actually exist under `apps/web/public/products/`; adding
   more seeded products without matching real image assets would degrade the demo (broken
   images) rather than improve it, for a "10-20 items" target this doc itself marks as
   secondary to the "5+ polished" bar, which is already met. Deferred.

Every change is covered by tests; the pre-existing 354-passed/0-failed non-network
baseline was re-confirmed clean after all changes, plus new tests for the reconcile
endpoint specifically. See the Day 10 audit report and this Day 10 report for full
detail, file lists, and the commit hash.

---

## Day 11 — Metrics

```text
Synthetic benchmark: fixed set of scripted shopping intents run through control
  (traditional discovery) vs. treatment (AI agent) flows
Measure: conversion, AOV, revenue/session, upsell acceptance, time-to-purchase,
  unsafe-attempt block count — from actual logged runs of the real implementation
  (PRD §27, §39 Principle 10 — no fabricated numbers)
```

---

## Day 12 — UI + documentation polish

```text
Shopping UI polish
AgentGuard decision screen polish
Audit trail view polish
Error states (BLOCK reasons, UNKNOWN/reconciliation states, out-of-stock at checkout)
README, architecture diagram (can reuse architecture.md's diagram), demo data reset
  script
```

---

## Day 13 — Submission

```text
Full end-to-end test (all 18 Definition-of-Done steps, PRD §48)
Bug fixing
Public GitHub cleanup (confirm .env is git-ignored and was never committed — check
  history, not just the current working tree)
Architecture verification against this document set
5-minute demo video (script per PRD §44)
Pitch rehearsal
Final submission
```

---

## Summary of sequencing changes vs. the PRD's original plan

| | PRD original | This plan | Why |
|---|---|---|---|
| Razorpay first touched | Day 8 | Day 1 (sandbox spike) + Day 5 (first live payment) | De-risk the least-controllable dependency earliest |
| First full end-to-end payment | ~Day 9-10 (implied) | Day 5 (explicit milestone) | Prove the whole pipe before hardening any one link |
| Failure demo | Day 10 | Day 9 | Mostly presentation work once AgentGuard's real checks exist (Day 6-7); doesn't need its own late multi-day slot |
| Buffer day | None | Day 10 | Freed up by the above; every 13-day plan needs one |
