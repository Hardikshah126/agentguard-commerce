# Data Model

Status: final schema design for implementation (no migrations written yet — this is the
spec migrations should be written against).

Conventions used throughout:
- All money columns are `BIGINT`, integer **paise** (AD-06). No `NUMERIC`/`FLOAT` money
  columns anywhere. A helper/type alias (`type Paise = int`) should be used in code so
  the convention is visible at call sites, not just in the DB.
- All primary keys are UUIDs unless noted.
- Every table that represents a real-world event or state has an explicit enum with a
  `CHECK` constraint (Postgres) — no free-text status columns.
- `created_at` / `updated_at` are `timestamptz`, `default now()`.

---

## Entity overview

```text
merchants ──< agents
merchants ──< products
merchants ──< policies
merchants ──< customers ──< sessions ──< carts ──< cart_items >── products
                              │             │
                              │             └──< customer_confirmations
                              │
                              └──< guard_decisions ──> orders
                                         │
                                         └── (webhook updates) ──> orders.status

agent_actions, audit_logs: append-only, reference session_id + relevant entity ids
```

---

## `merchants`

```sql
id                          uuid PRIMARY KEY DEFAULT gen_random_uuid()
name                        text NOT NULL
currency                    char(3) NOT NULL DEFAULT 'INR'
razorpay_key_id             text NOT NULL        -- public key id, not secret
max_autonomous_amount_paise bigint NOT NULL DEFAULT 1000000  -- ₹10,000 default
created_at                  timestamptz NOT NULL DEFAULT now()
```

`razorpay_key_id` is the publishable key id (safe to reference server-side; still never
sent to the frontend or LLM — see `security.md`). The secret key lives in environment
config, not in this table, and not in any table.

`max_autonomous_amount_paise` is stored directly on `merchants` rather than solely in the
generic `policies` table below — it is read on every single AgentGuard evaluation, so it
gets a first-class column instead of a JSON lookup. See note under `policies`.

---

## `agents`

```sql
id          text PRIMARY KEY               -- e.g. "urban-kicks-agent-001"
merchant_id uuid NOT NULL REFERENCES merchants(id)
role        text NOT NULL DEFAULT 'commerce_agent'
status      text NOT NULL CHECK (status IN ('active','disabled'))
created_at  timestamptz NOT NULL DEFAULT now()
```

No credential/secret column. As decided in AD-09, the agent has no network identity to
authenticate — this row exists for policy lookup (is this agent allowed to operate, for
which merchant) and audit attribution, not authentication. `AgentGuard`'s "agent
permission" check reads `status = 'active'` from this row.

---

## `customers`

```sql
id          uuid PRIMARY KEY DEFAULT gen_random_uuid()
merchant_id uuid NOT NULL REFERENCES merchants(id)
name        text
email       text
created_at  timestamptz NOT NULL DEFAULT now()
```

Created implicitly on session start (guest-checkout model, AD-09) — `name`/`email` are
optional and may be captured later (e.g. at confirmation) if the UI asks for them.

---

## `sessions`

```sql
id                 uuid PRIMARY KEY DEFAULT gen_random_uuid()
customer_id        uuid NOT NULL REFERENCES customers(id)
agent_id           text NOT NULL REFERENCES agents(id)
session_token_hash text NOT NULL UNIQUE   -- sha256 of the opaque bearer token
status             text NOT NULL CHECK (status IN ('active','closed'))
created_at         timestamptz NOT NULL DEFAULT now()
expires_at         timestamptz NOT NULL
```

The raw token is generated server-side, returned once to the client at session creation,
and never stored raw (`session_token_hash` only). Every authenticated request resolves
`session_id` by hashing the presented token and looking it up here — see `security.md`
§2.

---

## `products`

```sql
id          uuid PRIMARY KEY DEFAULT gen_random_uuid()
merchant_id uuid NOT NULL REFERENCES merchants(id)
name        text NOT NULL
brand       text
description text
category    text
price_paise bigint NOT NULL CHECK (price_paise >= 0)
currency    char(3) NOT NULL DEFAULT 'INR'
stock       int NOT NULL CHECK (stock >= 0)
images      jsonb NOT NULL DEFAULT '[]'
variants    jsonb NOT NULL DEFAULT '[]'
metadata    jsonb NOT NULL DEFAULT '{}'
active      boolean NOT NULL DEFAULT true
```

Index: `(merchant_id, category)`, `(merchant_id, active)` for catalog search/filtering.

---

## `carts`

```sql
id             uuid PRIMARY KEY DEFAULT gen_random_uuid()
session_id     uuid NOT NULL REFERENCES sessions(id)
status         text NOT NULL CHECK (status IN ('ACTIVE','LOCKED','CONVERTED','ABANDONED'))
version        int  NOT NULL DEFAULT 0
subtotal_paise bigint NOT NULL DEFAULT 0
discount_paise bigint NOT NULL DEFAULT 0
tax_paise      bigint NOT NULL DEFAULT 0
total_paise    bigint NOT NULL DEFAULT 0   -- CACHE ONLY. Never trusted by AgentGuard.
currency       char(3) NOT NULL DEFAULT 'INR'
created_at     timestamptz NOT NULL DEFAULT now()
updated_at     timestamptz NOT NULL DEFAULT now()
```

**Cart status meaning:**
- `ACTIVE` — mutable, customer is shopping.
- `LOCKED` — a `POST /payments/create` call is in flight for this cart (prevents a
  concurrent mutation racing an in-progress checkout attempt). Released back to `ACTIVE`
  on `BLOCK`, or moved to `CONVERTED` on `PAID`.
- `CONVERTED` — a successful order exists for this cart. Immutable from here on.
- `ABANDONED` — session expired/closed without conversion. Not actively used by MVP
  logic; useful for metrics/cleanup only.

**Version rule (AD-05):** every write to `cart_items` for this cart, inside the same
transaction, executes `UPDATE carts SET version = version + 1, updated_at = now() WHERE
id = :cart_id` and transitions any `ACTIVE` row in `customer_confirmations` for this
`cart_id` to `SUPERSEDED`. This is not conditional on the size or nature of the edit.

`total_paise` is recalculated by the cart service on every mutation (so the UI has
something fast to render) but is **never** read by AgentGuard for authorization — see
`cart_integrity` check in `architecture.md` §1 and AD-04.

---

## `cart_items`

```sql
id               uuid PRIMARY KEY DEFAULT gen_random_uuid()
cart_id          uuid NOT NULL REFERENCES carts(id)
product_id       uuid NOT NULL REFERENCES products(id)
variant          jsonb
quantity         int NOT NULL CHECK (quantity > 0)
unit_price_paise bigint NOT NULL      -- snapshot of products.price_paise at add time
line_total_paise bigint NOT NULL      -- quantity * unit_price_paise, server-computed
UNIQUE (cart_id, product_id, variant)
```

`unit_price_paise` is a snapshot for display/receipt purposes only. It is **not** what
AgentGuard uses to authorize — AgentGuard re-reads `products.price_paise` live at
evaluation time (AD-04) and flags any drift from this snapshot as a `PRICE_DRIFT`
cart-integrity failure rather than silently using either value.

`add_to_cart` never accepts a price argument (see `architecture.md` §4) — this column is
always populated server-side from the catalog.

---

## `customer_confirmations`

```sql
id                    uuid PRIMARY KEY DEFAULT gen_random_uuid()
cart_id               uuid NOT NULL REFERENCES carts(id)
cart_version          int NOT NULL          -- snapshot of carts.version at confirm time
customer_id           uuid NOT NULL REFERENCES customers(id)
session_id            uuid NOT NULL REFERENCES sessions(id)
approved_amount_paise bigint NOT NULL       -- read from server cart total, never client-supplied
currency              char(3) NOT NULL DEFAULT 'INR'
status                text NOT NULL CHECK (status IN ('ACTIVE','CONSUMED','EXPIRED','SUPERSEDED'))
confirmed_at          timestamptz NOT NULL DEFAULT now()
expires_at            timestamptz NOT NULL  -- confirmed_at + TTL (default 15 min)
```

Partial unique index enforcing "at most one live confirmation per cart":

```sql
CREATE UNIQUE INDEX one_active_confirmation_per_cart
  ON customer_confirmations (cart_id)
  WHERE status = 'ACTIVE';
```

**State meaning:**
- `ACTIVE` — usable by AgentGuard's consent check, if also unexpired (`expires_at > now()`).
- `CONSUMED` — the order it authorized reached `PAID`.
- `EXPIRED` — TTL elapsed without being consumed (checked at read time; a periodic
  sweep is a nice-to-have, not required for MVP).
- `SUPERSEDED` — cart mutated after this confirmation was recorded (AD-05).

`AgentGuard`'s consent check requires: a row exists for this exact `(cart_id,
cart_version)`, `status = 'ACTIVE'`, and `expires_at > now()`. Any other state → `BLOCK`
with reason `NO_VALID_CONFIRMATION` (or `CONFIRMATION_EXPIRED` /
`CONFIRMATION_SUPERSEDED` for a more specific audit trail).

---

## `orders`

```sql
id                  uuid PRIMARY KEY DEFAULT gen_random_uuid()
merchant_id         uuid NOT NULL REFERENCES merchants(id)
customer_id         uuid NOT NULL REFERENCES customers(id)
cart_id             uuid NOT NULL REFERENCES carts(id)
confirmation_id     uuid NOT NULL REFERENCES customer_confirmations(id)
guard_decision_id   uuid NOT NULL REFERENCES guard_decisions(id)
amount_paise        bigint NOT NULL   -- == guard_decisions.authoritative_amount_paise, always
currency            char(3) NOT NULL DEFAULT 'INR'
status              text NOT NULL CHECK (status IN
                       ('PENDING_PAYMENT','PROCESSING','PAID','FAILED','UNKNOWN','CANCELLED'))
razorpay_order_id   text UNIQUE
razorpay_payment_id text UNIQUE
created_at          timestamptz NOT NULL DEFAULT now()
updated_at          timestamptz NOT NULL DEFAULT now()
```

An `orders` row is only ever created after AgentGuard returns `ALLOW` — a `BLOCK`
decision produces a `guard_decisions` row and no `orders` row (nothing to charge, so
nothing to track). `amount_paise` is assigned once, at creation, directly from
AgentGuard's authoritative amount — never from `requested_amount`.

**Legal transitions** (see `payment-flow.md` for the full diagram):

```text
PENDING_PAYMENT → PROCESSING → PAID           (happy path)
PENDING_PAYMENT → PROCESSING → FAILED          (declined/cancelled at Razorpay)
PENDING_PAYMENT → PROCESSING → UNKNOWN → PAID  (reconciled after timeout)
PENDING_PAYMENT → PROCESSING → UNKNOWN → FAILED (reconciled after timeout)
PENDING_PAYMENT → CANCELLED                    (order created but Razorpay call itself
                                                  never completed / errored before any
                                                  customer-facing checkout started)
```

`PAID` and `FAILED` are terminal. A webhook or reconciliation result arriving for an
order already in a terminal state is a no-op (idempotent handling — AD-11 / `security.md`).

> **Day 10 status:** the implementation never explicitly writes `PROCESSING` — orders go
> straight from `PENDING_PAYMENT` to a terminal/`UNKNOWN` status. See
> `architecture-decisions.md` AD-17. The `CHECK` constraint still permits the value.

---

## `agent_actions`

> **Day 10 status: not built for this buildathon.** See `architecture-decisions.md`
> AD-13 — no Day 1-9 deliverable required a per-tool-call trace; `guard_decisions` and
> `audit_logs` already capture every money-relevant event. This spec is left below
> unchanged as the design to build against if this table is picked up later.

```sql
id         uuid PRIMARY KEY DEFAULT gen_random_uuid()
agent_id   text NOT NULL REFERENCES agents(id)
session_id uuid NOT NULL REFERENCES sessions(id)
tool       text NOT NULL
arguments  jsonb NOT NULL   -- redacted: no secrets ever land here (see security.md)
result     jsonb
timestamp  timestamptz NOT NULL DEFAULT now()
```

Logs every tool call the agent makes (§4 of `architecture.md`). `arguments`/`result` pass
through a redaction step before insert — see `security.md` §4 for the redaction rule.

---

## `policies`

> **Day 10 status: not built for this buildathon.** See `architecture-decisions.md`
> AD-14 — matches this section's own note below that `max_autonomous_amount` is read
> from `merchants` directly, not this table; its absence changes nothing functionally.

```sql
id          uuid PRIMARY KEY DEFAULT gen_random_uuid()
merchant_id uuid NOT NULL REFERENCES merchants(id)
name        text NOT NULL
type        text NOT NULL
value       jsonb NOT NULL
enabled     boolean NOT NULL DEFAULT true
```

For MVP, this table is intentionally underused. Only one policy type is actually
data-driven: `max_autonomous_amount` — and as noted under `merchants`, that value is
read from `merchants.max_autonomous_amount_paise` directly rather than via a JSON lookup
in this table, because it's on the hot path of every evaluation. The other three
PRD-listed "policies" —

- customer confirmation required before payment
- cart/amount mismatch → block
- duplicate checkout → block

— are not configurable toggles; they are unconditional AgentGuard behavior, not data. A
generic policy-engine that can turn financial-safety checks on/off is out of scope for
MVP (and arguably undesirable — a misconfigured policy row should not be able to disable
consent checking). `policies` is kept as a table because the PRD names it and it costs
nothing to have, but it is not on AgentGuard's critical path for MVP beyond the limit
value, which — again — is read from `merchants`, not this table. If it turns out
genuinely useful, promote it later; don't build the general case now.

---

## `guard_decisions`

```sql
id                          uuid PRIMARY KEY DEFAULT gen_random_uuid()
session_id                  uuid NOT NULL REFERENCES sessions(id)
cart_id                     uuid NOT NULL REFERENCES carts(id)
cart_version                int NOT NULL
agent_id                    text NOT NULL REFERENCES agents(id)
customer_id                 uuid NOT NULL REFERENCES customers(id)
requested_amount_paise      bigint            -- untrusted, logged for audit/demo display only
authoritative_amount_paise  bigint NOT NULL   -- AgentGuard's own recomputed amount
decision                    text NOT NULL CHECK (decision IN ('ALLOW','BLOCK'))
checks                      jsonb NOT NULL    -- {agent_permission, customer_consent,
                                               --  cart_integrity, inventory,
                                               --  transaction_limit, idempotency} → PASS/FAIL
reasons                     jsonb NOT NULL DEFAULT '[]'
idempotency_key             text NOT NULL UNIQUE   -- "checkout:{cart_id}:{cart_version}"
created_at                  timestamptz NOT NULL DEFAULT now()
```

**This table is where idempotency actually lives (AD-07).** There is no separate
`idempotency_records` table. `POST /payments/create`'s handler attempts to insert a row
here with the computed `idempotency_key` as the first step inside its transaction; on a
unique-constraint conflict it does not re-run any checks or call Razorpay — it fetches
the existing row and returns that decision (and the associated order's current status,
if one exists) as the response. This makes "duplicate concurrent requests must not
create duplicate payments" a database guarantee, not an application-logic promise.

`checks` records the pass/fail of every individual check regardless of overall decision
— this is what the AgentGuard UI view (PRD §32) renders as the ✓/✗ list, and it's also
what makes `requested_amount_paise` vs `authoritative_amount_paise` visible for the
failure-demo screen without needing a separate table.

---

## `audit_logs`

```sql
id         uuid PRIMARY KEY DEFAULT gen_random_uuid()
session_id uuid NOT NULL REFERENCES sessions(id)
actor      text NOT NULL CHECK (actor IN ('CUSTOMER','AI_AGENT','AGENTGUARD','SYSTEM','RAZORPAY_WEBHOOK'))
action     text NOT NULL
input      jsonb    -- redacted (security.md §4)
decision   text
reason     text
timestamp  timestamptz NOT NULL DEFAULT now()
```

Append-only. Every row in the PRD §23 example trace (`CUSTOMER_INTENT`,
`CATALOG_SEARCH`, `CART_UPDATED`, `AGENTGUARD_EVALUATION`, `PAYMENT_SUCCESS`, ...) is one
row here. This is the source for the Audit View.

> **Day 10 status:** only the payment lifecycle (`PAYMENT_SUCCESS`, `PAYMENT_FAILED`,
> `PAYMENT_RECONCILIATION`) is actually written, from `services/payments/service.py`
> only — see `architecture-decisions.md` AD-16. `CUSTOMER_INTENT`/`CATALOG_SEARCH`/
> `CART_UPDATED`/`AGENTGUARD_EVALUATION` rows are not written; the AgentGuard decision
> itself is fully captured in `guard_decisions` instead. Also see AD-18: webhook
> signature failures are never written here at all (server log only), since this
> table's `session_id` is `NOT NULL` and a pre-verification webhook request has none.

---

## Indexes (beyond PKs/FKs/uniques already listed above)

```sql
CREATE INDEX ON cart_items (cart_id);
CREATE INDEX ON customer_confirmations (cart_id, status);
CREATE INDEX ON guard_decisions (session_id);
CREATE INDEX ON guard_decisions (cart_id);
CREATE INDEX ON orders (customer_id);
CREATE INDEX ON audit_logs (session_id, timestamp);
CREATE INDEX ON agent_actions (session_id, timestamp);
```

## Invariants enforced by the database, not application code

1. `guard_decisions.idempotency_key` UNIQUE — duplicate checkout attempts cannot both
   proceed (AD-07).
2. `orders.razorpay_order_id` / `razorpay_payment_id` UNIQUE — a Razorpay object can
   back at most one order row.
3. One `ACTIVE` `customer_confirmations` row per `cart_id` (partial unique index) —
   makes "supersede the old one" a real constraint, not just an application convention.
4. `cart_items` quantity `> 0`, `products.stock >= 0`, `products.price_paise >= 0` —
   negative-quantity/negative-price data is rejected at the schema level, not just
   validated in a handler that might have a bug.
5. All `status`/`decision`/`actor` columns are `CHECK`-constrained enums — an invalid
   state string cannot be written, full stop.
