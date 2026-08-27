-- Day 6: AgentGuard's decision log + orders.
-- Source of truth: docs/data-model.md ("guard_decisions", "orders").
--
-- guard_decisions.idempotency_key UNIQUE is where idempotency actually
-- lives (AD-07) -- there is no separate idempotency_records table. See
-- services/agentguard/evaluate.py for the exact key-derivation algorithm
-- (bare "checkout:{cart_id}:{cart_version}" on first attempt; a
-- ":{attempt_seq}"-suffixed key only when retrying after a prior BLOCK for
-- the same cart_id+cart_version -- payment-flow.md section 3).

CREATE TABLE guard_decisions (
    id                          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id                  uuid NOT NULL REFERENCES sessions(id),
    cart_id                     uuid NOT NULL REFERENCES carts(id),
    cart_version                int NOT NULL,
    agent_id                    text NOT NULL REFERENCES agents(id),
    customer_id                 uuid NOT NULL REFERENCES customers(id),
    requested_amount_paise      bigint,           -- untrusted, comparison/audit only (AD-03)
    authoritative_amount_paise  bigint NOT NULL,   -- AgentGuard's own recomputed amount
    decision                    text NOT NULL CHECK (decision IN ('ALLOW', 'BLOCK')),
    checks                      jsonb NOT NULL,    -- {agent_permission, customer_consent,
                                                    --  cart_integrity, inventory,
                                                    --  transaction_limit, idempotency} -> PASS/FAIL
    reasons                     jsonb NOT NULL DEFAULT '[]',
    idempotency_key             text NOT NULL UNIQUE,
    created_at                  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX ON guard_decisions (session_id);
CREATE INDEX ON guard_decisions (cart_id);

CREATE TABLE orders (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    merchant_id         uuid NOT NULL REFERENCES merchants(id),
    customer_id         uuid NOT NULL REFERENCES customers(id),
    cart_id             uuid NOT NULL REFERENCES carts(id),
    confirmation_id     uuid NOT NULL REFERENCES customer_confirmations(id),
    guard_decision_id   uuid NOT NULL REFERENCES guard_decisions(id),
    amount_paise        bigint NOT NULL,   -- == guard_decisions.authoritative_amount_paise, always
    currency            char(3) NOT NULL DEFAULT 'INR',
    status              text NOT NULL CHECK (status IN
                           ('PENDING_PAYMENT', 'PROCESSING', 'PAID', 'FAILED', 'UNKNOWN', 'CANCELLED')),
    razorpay_order_id   text UNIQUE,
    razorpay_payment_id text UNIQUE,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX ON orders (customer_id);
