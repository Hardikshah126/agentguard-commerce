# Security Model

Status: final security design for implementation. This is a **minimal, buildathon-scoped**
auth and threat model — not a production security architecture. Explicitly not built:
passwords, OAuth, MFA, RBAC beyond cart ownership, rate limiting, WAF-level protections.
Those are out of scope per the PRD's non-goals and this document does not pretend
otherwise.

---

## 1. What is being protected

The one property that matters:

> **AI can request a financial action. AI cannot authorize or execute it.**

Every control in this document exists to defend either (a) that property directly, or
(b) the data AgentGuard reads in order to make a correct decision (cart contents, prices,
consent). Controls that don't serve one of those two things are out of scope for MVP.

---

## 2. Authentication model

### Customer / session

- `POST /session` creates a `customers` row (guest — no signup) and a `sessions` row,
  generates a random opaque token (e.g. 32 bytes, base64), stores only
  `sha256(token)` as `sessions.session_token_hash`, and returns the raw token to the
  client once.
- Every subsequent request that touches a cart, confirmation, or payment must include
  the token (bearer header or httpOnly cookie — either is fine for MVP; cookie is
  slightly better default since the frontend never needs to handle the raw token in JS).
- The backend resolves `session_id` by hashing the presented token and looking it up.
  **`session_id` or `customer_id` appearing in a request body or URL is never used for
  authorization by itself** — every handler that mutates or reads a cart/confirmation/
  order first resolves the session from the token, then checks that the resource
  (`cart.session_id`, `order.customer_id`, etc.) actually belongs to that session. A
  mismatch is a 403, not a 404 (avoid leaking existence, cheap to do, not a big deal
  either way for MVP but free).
- Session `expires_at` gives a natural TTL; expired sessions are rejected the same as
  invalid tokens.

**What this defends against:** arbitrary cart access / cart tampering by ID guessing —
a client cannot act on a `cart_id` it doesn't own, regardless of whether it can guess or
enumerate UUIDs, because ownership is checked against the authenticated session, not
against whatever ID appears in the request.

### Agent identity

- The AI agent is not a network principal (AD-09). It executes as server-side code
  inside the same process handling the customer's authenticated request — its "tool
  calls" are function calls, not HTTP calls from an external caller.
- Consequently, there is no agent bearer token, no agent API key, and no agent-side
  request to authenticate. `agents.id` / `agents.status` are used for **policy lookup**
  (is this merchant's agent active, what's it allowed to do) and **audit attribution**
  (which agent config produced this action), not for authenticating a network request.
- **This is a scope-bound decision.** It holds because the MVP has exactly one agent
  per merchant, invoked only by the backend's own request handlers. If a future version
  exposes agent invocation over a network boundary (a third-party AI buyer calling in,
  per the PRD's explicit non-goals), that boundary needs real service-to-service auth
  (signed service tokens or mTLS) at that point — this is called out here so it isn't
  silently forgotten, not because it needs building now.

### Razorpay webhook

- Authenticated by Razorpay's HMAC-SHA256 webhook signature (§5), not by session token
  — the caller is Razorpay's servers, not a logged-in customer.

---

## 3. Credential handling

- Razorpay **secret key** and **webhook secret** live in server-side environment
  configuration only (`.env`, never committed — `.env.example` documents the required
  variable names with placeholder values).
- Razorpay **publishable key id** (`razorpay_key_id`) is not secret by Razorpay's own
  design (it's meant to be used by frontend checkout widgets) but is still only ever
  returned to the frontend at the moment a specific `orders` row needs it (in the
  `POST /payments/create` ALLOW response) — not embedded in a general config endpoint or
  exposed earlier in the flow than necessary.
- The Razorpay secret key is imported in exactly one module (`services/payments/razorpay_client.py`
  or equivalent). No other module — and specifically, no module reachable from the AI
  agent's code path or its tool implementations — imports it, references the env var
  name, or receives it as a parameter.
- The Razorpay secret key never appears in:
  - the LLM's system prompt, context window, or any tool description/schema
  - any `agent_actions.arguments` / `agent_actions.result` value
  - any frontend bundle, response body, or client-visible config
- **Enforcement, not just convention:** this should be verifiable by grep — searching
  the codebase for the secret-key env var name should only ever match the payments
  module and the environment-loading code. A code-review checklist item worth keeping
  through the build: "does this PR add a new place that reads the Razorpay secret?"

---

## 4. Logging / redaction rule

`agent_actions.arguments`, `agent_actions.result`, and `audit_logs.input` store JSON
blobs derived from tool calls and request payloads. Before any such value is persisted,
it passes through a redaction step that:

- drops any key matching a credential-shaped name (`*_secret`, `*_key`, `authorization`,
  `signature`, `token`) regardless of which object it appears on — a blanket rule, not a
  per-endpoint allowlist, so a new field added later doesn't silently leak by omission.
- is applied once, centrally (a single serialization helper used by both
  `agent_actions` and `audit_logs` writers), not reimplemented per call site.

This is cheap insurance against the realistic failure mode: a future tool or endpoint
accidentally includes a credential-shaped field in its arguments/response, and it gets
logged verbatim into an audit table that the Audit View later renders to the screen.

---

## 5. Webhook signature verification (AD-11)

```text
POST /webhooks/razorpay
  1. Read raw request body (verification must be over the exact raw bytes Razorpay
     signed — do not re-serialize a parsed JSON object and verify that instead, which
     can produce a different byte sequence and false-reject valid webhooks, or worse,
     be worked around).
  2. Compute HMAC-SHA256(webhook_secret, raw_body).
  3. Constant-time compare against the X-Razorpay-Signature header.
  4. Mismatch → 400, log the failure (actor=SYSTEM, action=WEBHOOK_SIGNATURE_INVALID),
     stop. The payload is not parsed or used for any state transition.
  5. Match → proceed to §6 of payment-flow.md.
```

`webhook_secret` is a distinct credential from the API secret key (Razorpay issues them
separately) and is stored the same way — server-side env config only.

---

## 6. Threat scenarios and mitigations

| # | Scenario | Mitigation | Where specified |
|---|---|---|---|
| 1 | AI/attacker sends a manipulated `requested_amount` to charge more/less than the cart | AgentGuard derives the authoritative amount independently from live catalog data; `requested_amount` is comparison-only and never reaches Razorpay | `architecture.md` §1, `payment-flow.md` §1/§2, AD-03/AD-04 |
| 2 | Stale confirmation replayed after the cart changed | Any cart mutation unconditionally invalidates the confirmation (version bump + SUPERSEDED); confirmations also carry a TTL | `data-model.md` (`customer_confirmations`), AD-05 |
| 3 | Replay/duplicate checkout (double-click, retried request, two tabs) | DB unique constraint on `guard_decisions.idempotency_key`, server-derived key; duplicate insert conflicts instead of racing through to a second Razorpay call | `data-model.md` (`guard_decisions`), `payment-flow.md` §1 step 6c, AD-07 |
| 4 | Cart tampering — acting on a `cart_id` the caller doesn't own | Every cart-touching request resolves session from token first, then checks resource ownership against that session | §2 above |
| 5 | Unauthorized/spoofed agent identity | No network identity exists for the agent to spoof (AD-09) — agent code runs inside the authenticated customer request, not as an independently callable principal | §2 above |
| 6 | Credential exposure (Razorpay secret reaching the LLM, frontend, or logs) | Single import site; never in prompt/tool schema/frontend response; redaction rule on all logged JSON | §3, §4 |
| 7 | Webhook spoofing (forging a `payment.captured` event) | Mandatory signature verification before any state change; invalid signature → 400, no parse | §5, AD-11 |
| 8 | Guard/payment endpoint split allowing a bypass of AgentGuard | Collapsed into one endpoint; AgentGuard is an in-process function call inside it, not a separately reachable route | `architecture.md` §1/§5, AD-01/AD-02 |
| 9 | Price drift between cart-build time and checkout time (merchant changes a price, or a bug leaves a stale snapshot) | AgentGuard's cart-integrity check compares live `products.price_paise` against the confirmed amount on every evaluation, not just once at add-to-cart | `data-model.md` (`cart_items`), AD-04 |
| 10 | Overselling — two concurrent checkouts for the last unit of a product | Atomic conditional stock decrement (`WHERE stock >= qty`) inside the same transaction as the `PAID` transition; only one of two concurrent attempts can win | `data-model.md`/`payment-flow.md`, AD-10 |
| 11 | Webhook or reconciliation double-applies a `PAID` transition (webhook + synchronous verify both arrive) | Transition is a no-op if the order is already in a terminal state; checked before any side effect (stock decrement, cart conversion) runs | `payment-flow.md` §6 |
| 12 | Payment left in an ambiguous state after a timeout, and the system naively retries by creating a second Razorpay order | UNKNOWN state + bounded reconciliation via Razorpay's status API using the already-stored `razorpay_order_id`; no second `create_order` call is ever made for the same idempotency attempt | `payment-flow.md` §5 |
| 13 | Prompt injection (via product descriptions or customer messages) causing the agent to attempt a financial action outside its intent | Structural, not prompt-based: no tool the agent can call accepts a price, discount, or authoritative amount argument — injected text can influence *which* tool is called or *what* gets said, but every financial value in the actual charge path is server-derived regardless of what the agent "intends" | `architecture.md` §4 |

---

## 7. What is explicitly out of scope for this MVP

Stated here so it's a deliberate omission, not a forgotten one:

- Rate limiting / abuse throttling on public endpoints (`/catalog/search`, `/session`).
- CSRF protection beyond same-site cookie defaults (relevant only if using cookie-based
  session tokens; bearer-header tokens sidestep CSRF entirely, which is a reason to lean
  that way in implementation).
- Refund/cancellation flows for completed test-mode orders.
- Any defense against a compromised/malicious Razorpay account or MITM prior to TLS
  termination — out of scope given Razorpay Test Mode over HTTPS.
- Multi-tenant credential isolation (single merchant for MVP — the non-goal explicitly
  excludes a marketplace).
- Formal secrets management (Vault, KMS) — `.env` is acceptable for a 13-day buildathon
  as long as it's git-ignored and never logged.
