-- Day 1 foundation schema.
-- Source of truth: docs/data-model.md ("merchants", "agents", "customers",
-- "products"). Only these four tables. Everything else in data-model.md
-- (sessions, carts, cart_items, customer_confirmations, orders,
-- agent_actions, policies, guard_decisions, audit_logs) belongs to later
-- migrations, per docs/implementation-plan.md.
--
-- Money convention (AD-06): every amount column is BIGINT, integer paise.
-- No NUMERIC/FLOAT money columns anywhere in this schema.

CREATE EXTENSION IF NOT EXISTS pgcrypto;
-- gen_random_uuid() is built into Postgres core as of v13, but this is kept
-- as a defensive no-op so the migration doesn't depend on the exact server
-- version having it natively.

CREATE TABLE merchants (
    id                          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name                        text NOT NULL,
    currency                    char(3) NOT NULL DEFAULT 'INR',
    razorpay_key_id             text NOT NULL,        -- public key id, not secret
    max_autonomous_amount_paise bigint NOT NULL DEFAULT 1000000,  -- Rs 10,000 default
    created_at                  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE agents (
    id          text PRIMARY KEY,               -- e.g. "urban-kicks-agent-001"
    merchant_id uuid NOT NULL REFERENCES merchants(id),
    role        text NOT NULL DEFAULT 'commerce_agent',
    status      text NOT NULL CHECK (status IN ('active', 'disabled')),
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE customers (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    merchant_id uuid NOT NULL REFERENCES merchants(id),
    name        text,
    email       text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE products (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    merchant_id uuid NOT NULL REFERENCES merchants(id),
    name        text NOT NULL,
    brand       text,
    description text,
    category    text,
    price_paise bigint NOT NULL CHECK (price_paise >= 0),
    currency    char(3) NOT NULL DEFAULT 'INR',
    stock       int NOT NULL CHECK (stock >= 0),
    images      jsonb NOT NULL DEFAULT '[]',
    variants    jsonb NOT NULL DEFAULT '[]',
    metadata    jsonb NOT NULL DEFAULT '{}',
    active      boolean NOT NULL DEFAULT true
);

CREATE INDEX products_merchant_category_idx ON products (merchant_id, category);
CREATE INDEX products_merchant_active_idx ON products (merchant_id, active);
