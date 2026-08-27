-- Day 5: customer confirmation -- binds an explicit "yes, buy it" to a
-- specific cart_id + cart_version + authoritative amount, so it can later
-- be consumed by AgentGuard (not built yet -- Day 6+).
-- Source of truth: docs/data-model.md ("customer_confirmations").
--
-- Money convention (AD-06) unchanged: approved_amount_paise is BIGINT,
-- integer paise.

CREATE TABLE customer_confirmations (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    cart_id               uuid NOT NULL REFERENCES carts(id),
    cart_version          int NOT NULL,
    customer_id           uuid NOT NULL REFERENCES customers(id),
    session_id            uuid NOT NULL REFERENCES sessions(id),
    approved_amount_paise bigint NOT NULL,
    currency              char(3) NOT NULL DEFAULT 'INR',
    status                text NOT NULL CHECK (status IN ('ACTIVE', 'CONSUMED', 'EXPIRED', 'SUPERSEDED')),
    confirmed_at          timestamptz NOT NULL DEFAULT now(),
    expires_at            timestamptz NOT NULL
);

-- "At most one live confirmation per cart" -- exactly as specified in
-- docs/data-model.md. This is also what makes create_confirmation's
-- "supersede the existing ACTIVE row, then insert a fresh one" sequence
-- necessary rather than optional: a second concurrent INSERT of an ACTIVE
-- row for the same cart would violate this index.
CREATE UNIQUE INDEX one_active_confirmation_per_cart
  ON customer_confirmations (cart_id)
  WHERE status = 'ACTIVE';

-- Not one of data-model.md's explicitly-listed indexes, but the same
-- lookup pattern as carts_session_id_idx (Day 4): "does this cart have a
-- confirmation, active or not" is the hot path for checkout initiation.
CREATE INDEX customer_confirmations_cart_id_idx ON customer_confirmations (cart_id);
