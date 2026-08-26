-- Day 4: minimal session/auth prerequisite + cart schema.
-- Source of truth: docs/data-model.md ("sessions", "carts", "cart_items").
-- customer_confirmations is explicitly NOT created here -- that's Day 5.
--
-- Money convention (AD-06) unchanged: every amount column is BIGINT, integer
-- paise.

CREATE TABLE sessions (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_id        uuid NOT NULL REFERENCES customers(id),
    agent_id           text NOT NULL REFERENCES agents(id),
    session_token_hash text NOT NULL UNIQUE,   -- sha256 of the opaque bearer token
    status             text NOT NULL CHECK (status IN ('active', 'closed')),
    created_at         timestamptz NOT NULL DEFAULT now(),
    expires_at         timestamptz NOT NULL
);

CREATE TABLE carts (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id     uuid NOT NULL REFERENCES sessions(id),
    status         text NOT NULL CHECK (status IN ('ACTIVE', 'LOCKED', 'CONVERTED', 'ABANDONED')),
    version        int NOT NULL DEFAULT 0,
    subtotal_paise bigint NOT NULL DEFAULT 0,
    discount_paise bigint NOT NULL DEFAULT 0,
    tax_paise      bigint NOT NULL DEFAULT 0,
    total_paise    bigint NOT NULL DEFAULT 0,   -- cache only, see data-model.md
    currency       char(3) NOT NULL DEFAULT 'INR',
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now()
);

-- Not one of data-model.md's explicitly-listed indexes (those cover later-day
-- tables), but the same lookup pattern as products' merchant_id index: "does
-- this session own an active cart" is the hot path for every cart operation.
CREATE INDEX carts_session_id_idx ON carts (session_id);

CREATE TABLE cart_items (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    cart_id          uuid NOT NULL REFERENCES carts(id),
    product_id       uuid NOT NULL REFERENCES products(id),
    variant          jsonb,
    quantity         int NOT NULL CHECK (quantity > 0),
    unit_price_paise bigint NOT NULL,
    line_total_paise bigint NOT NULL,
    UNIQUE (cart_id, product_id, variant)
);

CREATE INDEX ON cart_items (cart_id);
