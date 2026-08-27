-- Day 8: audit_logs -- exactly per docs/data-model.md ("audit_logs").
--
-- Built now (not left for a later day) because payment-flow.md and
-- security.md explicitly require writes to this table as part of Day 8's
-- own scope, not speculative future work:
--   - security.md section 5 step 4: a webhook signature mismatch must be
--     logged (actor=SYSTEM, action=WEBHOOK_SIGNATURE_INVALID).
--   - payment-flow.md section 6 step 7: a processed webhook writes
--     audit_logs (actor=RAZORPAY_WEBHOOK).
--   - payment-flow.md section 5 step 4: every reconciliation attempt and
--     outcome is written to audit_logs (actor=SYSTEM, action=PAYMENT_RECONCILIATION).
-- Scoped to exactly the payment lifecycle -- not a general-purpose event
-- log for catalog search, agent_actions, etc., which stay out of Day 8.

CREATE TABLE audit_logs (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id uuid NOT NULL REFERENCES sessions(id),
    actor      text NOT NULL CHECK (actor IN ('CUSTOMER', 'AI_AGENT', 'AGENTGUARD', 'SYSTEM', 'RAZORPAY_WEBHOOK')),
    action     text NOT NULL,
    input      jsonb,   -- redacted (security.md section 4) before insert
    decision   text,
    reason     text,
    timestamp  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX ON audit_logs (session_id, timestamp);
