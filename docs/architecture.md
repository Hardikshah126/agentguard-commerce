# AgentGuard Commerce — Architecture

Status: final architecture for implementation (post-review, v2)
Companion documents: `security.md`, `data-model.md`, `payment-flow.md`,
`implementation-plan.md`, `architecture-decisions.md`

## Core property

> **AI can request a financial action. AI cannot authorize or execute it.**

Every decision in this document is derived from that sentence. Where the original PRD's
architecture left a gap in it, this document closes the gap rather than describing the
gap. See `architecture-decisions.md` for the reasoning behind each change.

---

## 1. Components and responsibilities

```text
┌────────────────────────────────────────────────────────────────────┐
│                         SINGLE BACKEND PROCESS                     │
│                                                                     │
│   ┌───────────────┐   function    ┌───────────────┐               │
│   │  AI Commerce   │────calls─────▶│   Cart /      │               │
│   │  Agent         │◀──results─────│   Catalog     │               │
│   │  (orchestrator)│               │   services    │               │
│   └───────┬───────┘               └───────────────┘               │
│           │                                                        │
│           │ request_payment(cart_id, requested_amount, ...)        │
│           ▼                                                        │
│   ┌────────────────────────────────────────────────────┐          │
│   │        POST /payments/create  (the only door)       │          │
│   │                                                      │          │
│   │   1. resolve session → customer_id (auth)            │          │
│   │   2. call AgentGuard.evaluate(...)  ── in-process ──┐│          │
│   │   3. if ALLOW: call Razorpay, write order            ││          │
│   │   4. if BLOCK: return decision, no Razorpay call     ││          │
│   └────────────────────────────────────────────────────┘│          │
│                                                            │          │
│           ┌────────────────────────────────────────────┘          │
│           ▼                                                        │
│   ┌───────────────────┐                                            │
│   │    AgentGuard      │  deterministic, no LLM call, no network   │
│   │    (module, not    │  hop. Pure function of DB state + inputs. │
│   │    a service)      │                                           │
│   └─────────┬──────────┘                                            │
│             │ ALLOW only                                            │
│             ▼                                                       │
│   ┌───────────────────┐                                            │
│   │  Razorpay client   │  holds the secret key. Never imported     │
│   │  wrapper           │  or reachable from agent/LLM code paths.  │
│   └─────────┬──────────┘                                            │
└─────────────┼────────────────────────────────────────────────────┘
              ▼
          Razorpay Test Mode
```

The AI agent, AgentGuard, and the Razorpay client wrapper are **modules inside one
backend process**, not independently deployed services. This is a deliberate departure
from the PRD's `services/agentguard/` microservice layout — see AD-01 in
`architecture-decisions.md`.

### AI Commerce Agent

- Orchestrates the conversation: intent extraction, catalog search, recommendation,
  upsell, cart building, confirmation prompting.
- Calls a fixed, small set of backend functions ("tools") — see §4.
- Has no code path to Razorpay, no code path to the DB that isn't mediated by a tool
  function, and no access to Razorpay credentials in its context or prompt.
- Runs entirely server-side. It is invoked by the backend when handling a customer chat
  message; it is never itself the target of an inbound network request. This is what
  makes "unauthorized agent" a non-issue for MVP — there's no network identity to
  impersonate (AD-09).

### AgentGuard

- A deterministic module: `services/agentguard/evaluate.py` (or equivalent), exposing
  one function, roughly:
  ```text
  evaluate(session, cart_id, requested_amount, idempotency_key) -> Decision
  ```
- Never calls an LLM. Never makes a probabilistic decision. Given the same DB state and
  inputs, always returns the same decision.
- Performs, in order (short-circuiting on first failure isn't required, but every check
  result is recorded regardless — see `data-model.md` `guard_decisions.checks`):
  1. **Agent permission** — agent is registered, `status = active`, action is within its
     allowed tool set.
  2. **Customer consent** — an `ACTIVE`, unexpired `customer_confirmations` row exists
     for this exact `cart_id` + `cart_version`.
  3. **Cart integrity** — recompute the cart total from live `products.price_paise`
     (AD-04); must equal the confirmation's `approved_amount_paise` exactly (integer
     equality, no tolerance — AD-06).
  4. **Inventory** — every cart line's quantity is available in current
     `products.stock` (AD-10).
  5. **Transaction limit** — authoritative amount ≤ merchant's configured autonomous
     limit.
  6. **Idempotency** — insert-or-conflict on `guard_decisions.idempotency_key` (AD-07).
  7. `requested_amount` (untrusted) is compared against the authoritative amount **only**
     to produce a mismatch reason string if they differ — it does not participate in any
     of checks 1–6 and is never assigned to the amount that gets charged (AD-03).
- Returns `ALLOW` or `BLOCK` only (AD-08). Never `REVIEW`.
- The **authoritative amount it derives internally is the only amount that ever reaches
  the Razorpay client wrapper.**

### Razorpay client wrapper

- The only code in the system that imports Razorpay credentials.
- Exposes `create_order(amount_paise, currency, receipt)`,
  `verify_webhook_signature(payload, signature)`, `fetch_payment_status(payment_id)`.
- Called **only** from the `ALLOW` branch of `POST /payments/create`, and from the
  webhook handler / reconciliation job.
- Not imported by, or reachable from, agent/orchestration code.

### Cart / Catalog services

- Ordinary CRUD + deterministic total calculation. No AI, no authorization logic — that
  all lives in AgentGuard. The cart service's job is to make `carts.total_paise` a good
  *cache* of the truth; AgentGuard's job is to never trust that cache for authorization
  (AD-04).

### Frontend (Next.js)

- Three views per PRD §32: Customer Shopping, AgentGuard (read-only decision display),
  Audit. **Day 10 status:** only Customer Shopping is a standalone view; the AgentGuard
  decision is rendered inline within it (`PaymentPanel.tsx`) and no separate Audit view
  exists — deferred to Day 12 per `implementation-plan.md`, see
  `architecture-decisions.md` AD-15. No view, and no frontend code path, holds Razorpay secret credentials or
  constructs a payment amount that gets sent as authoritative — the frontend can display
  `requested_amount` for the failure demo, but the backend never derives the real charge
  from anything the frontend sends.

---

## 2. Trust boundaries

```text
UNTRUSTED                    │  TRUSTED (validated / computed server-side)
──────────────────────────────┼──────────────────────────────────────────
Customer chat text            │  Session token → session_id/customer_id
AI-extracted intent (JSON)    │  cart_items rows (server writes, price
requested_amount (AI or       │    server-resolved, not client-supplied)
  client supplied)             │  Recomputed cart total (AgentGuard)
Product IDs/qty in tool calls │  customer_confirmations.approved_amount
  (validated against catalog)  │    (server-read from cart at confirm time)
Razorpay webhook payload      │  Razorpay webhook payload, AFTER signature
  (before verification)        │    verification passes
                               │  guard_decisions.decision (AgentGuard only)
                               │  Razorpay secret key (server env only)
```

The single rule that falls out of this table: **nothing on the left side of this table
is ever assigned directly to a column or variable that participates in "what does
Razorpay get charged."** Every left-side value either gets validated into a right-side
value first, or is used only for comparison/logging.

---

## 3. Request flow — happy path (abbreviated; full detail in `payment-flow.md`)

```text
Customer message
   → AI agent (intent, search, recommend, upsell — all read-only or cart-scoped)
   → Customer: "buy it"
   → POST /checkout/{cart_id}/confirm
        - resolves session_id from token
        - reads live cart, computes total server-side
        - writes customer_confirmations (cart_id, cart_version, approved_amount_paise)
   → AI agent calls request_payment(cart_id, requested_amount, idempotency_ref)
   → POST /payments/create
        - AgentGuard.evaluate(...) [in-process, synchronous, same DB transaction as
          the idempotency-key insert]
        - ALLOW → Razorpay.create_order(authoritative_amount_paise) → orders row
                  (status = PENDING_PAYMENT) → return checkout params to frontend
        - BLOCK → return decision + reasons, no Razorpay call, cart untouched
   → Frontend completes Razorpay checkout (test mode) → Razorpay redirects/callbacks
   → Webhook (signature verified) and/or synchronous payment-verify call
     → order status → PAID (or FAILED / UNKNOWN → reconciliation)
   → audit_logs entries written at every step above
```

---

## 4. Agent tool surface (unchanged in shape from PRD §33, tightened in signature)

```text
search_products(filters)              → read-only, catalog service
get_product(product_id)               → read-only
recommend_products(requirements)      → read-only, ranks catalog results
add_to_cart(cart_id, product_id,
            variant, quantity)        → NO price/amount parameter. Price is
                                         resolved server-side from products.price_paise.
remove_from_cart(cart_id, item_id)    → ownership-checked against session
get_cart(cart_id)                     → read-only
create_checkout(cart_id)              → creates/returns confirmation prompt state;
                                         does not itself charge anything
request_payment(cart_id,
                 requested_amount,    → the ONLY tool that can trigger money movement.
                 idempotency_ref)       Calls POST /payments/create. requested_amount
                                         is untrusted (AD-03).
```

No tool accepts a price, discount, or authoritative amount as an argument. This is the
mechanism behind PRD Rules #2 ("never invent prices") and #9/#10 ("never call Razorpay
directly", "never bypass AgentGuard") — it is enforced by the tool schema, not by asking
the model nicely in a system prompt.

---

## 5. API surface

See `payment-flow.md` for full request/response shapes. Summary of what's
externally callable and what isn't:

| Endpoint | Auth | Can it move money? |
|---|---|---|
| `GET /catalog/search`, `GET /products/{id}` | none (public catalog) | no |
| `POST /session` | none (issues the token) | no |
| `POST /cart`, `GET /cart/{id}`, `POST /cart/{id}/items`, `DELETE /cart/{id}/items/{id}` | session token, ownership-checked | no |
| `POST /checkout/{cart_id}/confirm` | session token, ownership-checked | no — writes a confirmation, not a charge |
| `POST /payments/create` | session token, ownership-checked | **yes — the only one.** Internally gated by AgentGuard. |
| `GET /payments/{id}` | session token | no (read) |
| `GET /guard/decisions/{id}` | session token | no (read-only, display only — see AD-02). **Day 10: not built** — see AD-15; the decision is shown inline by `POST /payments/create`'s own response instead. |
| `POST /webhooks/razorpay` | Razorpay signature (not session) | updates order state from a Razorpay-originated event only |
| `POST /orders/{order_id}/reconcile` | session token, ownership-checked | no (re-derives PAID/FAILED/UNKNOWN from Razorpay's own records; never creates a second Razorpay order — see AD-12, Day 10) |

There is deliberately **no** `POST /guard/evaluate` endpoint. AgentGuard is invoked as a
function call inside `POST /payments/create`'s handler, not as a separately reachable
route. See AD-02.

---

## 5a. Machine-facing commerce clients

`apps/api/routes/commerce.py` (`/commerce/*`) lets an external AI agent — not this
merchant's own shopping agent, and not a human's browser — act as a real client of the
same commerce system:

```text
External AI Agent
   ↓
POST /commerce/session, /commerce/cart, /commerce/cart/{id}/items,
  /commerce/cart/{id}/confirm, /commerce/cart/{id}/pay
   ↓
the EXISTING services.session/cart/checkout/payments functions
   ↓
services/agentguard/evaluate.py (the same one door, unchanged)
   ↓
services/payments/razorpay_client.py (the same one client, unchanged)
```

This is additive, not a parallel architecture:

- The external AI is **untrusted**, exactly like the in-process shopping agent (§4) — its
  `requested_amount_paise` on `/commerce/cart/{id}/pay` is comparison-only, never
  authoritative, via the same `create_payment()` every other caller uses (AD-02/AD-03).
- **AgentGuard remains the single authorization boundary.** `/commerce/*` introduces no
  second `evaluate()`, no second decision model, no `REVIEW` state.
- **Machine commerce reuses the existing checkout/payment services** — `create_cart`,
  `add_item`, `create_confirmation`, `create_payment` are called unmodified; no route in
  this file runs its own SQL against `orders`, `products`, or `guard_decisions`.
- **Razorpay stays behind the existing payment service.** `commerce.py` never imports the
  raw SDK and never calls `razorpay_client.create_order` itself — its `get_create_order()`
  dependency-injection default (identical in shape to `payments.py`'s own) exists only to
  hand `create_payment()` its already-injectable parameter, the same override point
  `apps/api/routes/payments.py` and `services/security_lab/service.py` already use. See
  `tests/payments/test_single_razorpay_path.py`'s repo-wide structural proof.
- **No second payment path exists.** `POST /payments/create` (human-facing),
  `services/agent/tools.py`'s `request_payment` (the in-process shopping agent), and
  `POST /commerce/cart/{id}/pay` (an external AI) are three callers of the exact same
  `services/payments/service.py::create_payment()` function.

**Auth is additive, not a new system** (see `security.md` §2's AD-09 note that a
network-reachable agent integration would eventually need real service-to-service auth):
every `/commerce/*` route requires `MACHINE_API_TOKEN` (header `X-Machine-Token`,
`apps/api/auth.py`'s `require_machine_client`) — proves the caller is a registered
machine client of the API at all, checked the same constant-time way as
`DASHBOARD_TOKEN`/`require_merchant`. The four routes that touch a specific cart
additionally require an ordinary session bearer token (`require_session`, `Authorization`
header) obtained from `POST /commerce/session` — the same guest-session model §2's table
already describes, not a new credential type. The two headers are independent: a machine
token proves "this is an authorized machine client"; a session token proves "this client
owns this cart" — neither substitutes for the other.

**Deliberately not built:** `guard_decisions`/`audit_logs` do not gain a
machine-vs-human origin column — no schema change was made for this upgrade (see the
Machine-Facing Commerce API upgrade's own report for why). The merchant Command Center's
"Machine Commerce" entry point therefore links to a live demo rather than showing
historical machine-commerce analytics that don't exist yet.

---

## 5b. External AI / MCP Commerce

`apps/mcp/` adds a [Model Context Protocol](https://modelcontextprotocol.io) interface
so a genuinely external MCP-capable AI client (Claude Desktop or an equivalent) can
discover and transact with this merchant directly:

```text
External AI (MCP client)
   ↓
apps/mcp/server.py  (FastMCP tools: search_products, get_product,
                      create_shopping_session, create_cart, add_to_cart,
                      confirm_cart, request_payment)
   ↓
apps/mcp/client.py  (plain HTTP calls, X-Machine-Token + session bearer token)
   ↓
the EXISTING /commerce/* API (§5a above, entirely unmodified)
   ↓
AgentGuard → Razorpay (unmodified)
```

**The MCP interface is a client adapter, not an authorization layer.** `apps/mcp/`
imports no `services.*` module, no database driver, and no Razorpay client at all —
`apps/mcp/client.py` is a plain `httpx` HTTP client of `/commerce/*`, and
`apps/mcp/server.py`'s tools are one-to-one wrappers over it. Every "the AI cannot X"
property in §5a holds here for the same reason: there is nothing in this layer capable
of bypassing `/commerce/*`. See `tests/payments/test_single_razorpay_path.py`'s
`test_apps_mcp_never_imports_razorpay_or_calls_create_order_directly` for the
structural proof.

`request_payment`'s own tool description states the security model in the words the
calling AI actually reads: *"This requests payment... The amount supplied by the AI is
untrusted... You cannot authorize your own payment, and you cannot choose the amount
that actually gets charged."* The tool never promises success — it returns the real
`ALLOW`/`BLOCK` response `/commerce/cart/{id}/pay` produced, unchanged.

**Session model preserved, not weakened for the demo:** `create_shopping_session` calls
the same `services.session.service.create_session()` every human session uses, and its
raw bearer token is kept inside the MCP server process (keyed by the non-secret
`session_id` returned to the AI) — never handed to the calling AI's context. The
existing customer-confirmation model (§1, `confirm_cart` → `checkout_service.
create_confirmation`) is not bypassed or shortened for this integration.

**Honest MVP limitations, stated explicitly rather than implied away:**

- **Tested client:** a scripted MCP client (`scripts/mcp_manual_demo.py`, using the
  official `mcp` Python SDK's client APIs) driving the real stdio transport and the
  real running backend — not an actual LLM-driven client. Claude Desktop was not
  installed on, and could not be installed or driven from, the environment this was
  built in. See `apps/mcp/README.md` for exactly what this does and does not prove,
  and how to verify the Claude-Desktop-specific part yourself.
- **Transport:** stdio only. The SSE/Streamable-HTTP transports FastMCP also supports
  are never invoked.
- **Payment completion still needs a browser.** `request_payment`'s `ALLOW` response
  means AgentGuard approved the request and a real Razorpay order now exists — it does
  not mean the customer has paid. Razorpay Test Mode checkout is a browser-based flow
  in this project (§1); the external AI can *request* payment autonomously, but cannot
  *complete* it without a human finishing checkout in a browser, the same limitation
  the human-facing flow already has.
- **Not ACP/AP2/x402-compliant.** This is a small, project-specific MCP adapter over
  an existing REST API, not an implementation of any of those emerging agent-commerce
  protocols. No claim of compliance with any of them is made anywhere in this project.

---

## 6. What changed vs. the original PRD architecture, and why

| PRD proposal | This architecture | Reason |
|---|---|---|
| `services/agentguard/` as a peer microservice | In-process module | AD-01 |
| `POST /guard/evaluate` then `POST /payments/create` | One endpoint, evaluation internal | AD-02 |
| `cart.total` trusted as the authorization amount | Recomputed live from `products` every evaluation | AD-04 |
| "material change" invalidates confirmation | Any mutation invalidates, unconditionally + TTL | AD-05 |
| Amounts implied as rupee integers | Integer paise throughout, no boundary conversion | AD-06 |
| `idempotency_records` table, app-level check | Unique constraint on `guard_decisions.idempotency_key` | AD-07 |
| `ALLOW` / `REVIEW` / `BLOCK` | `ALLOW` / `BLOCK` only | AD-08 |
| No auth model specified | Session token (customer) + no network identity (agent) | AD-09 |
| No stock revalidation mechanism | Revalidate at evaluation, atomic decrement on success | AD-10 |
| No webhook signature verification | Mandatory | AD-11 |

The user-facing product (chat → catalog → cart → upsell → confirm → AgentGuard →
Razorpay → audit trail) and the demo script (block on ₹50,980, recover, succeed) are
**unchanged**. Everything above is internal-boundary hardening; none of it changes what
the demo looks like on screen.
