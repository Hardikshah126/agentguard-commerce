"""POST /webhooks/razorpay -- Razorpay's asynchronous payment-outcome
delivery (payment-flow.md section 6, security.md section 5, AD-11).

Public: deliberately has NO require_session dependency and no other
customer-bearer-auth check -- the caller is Razorpay's own servers, not a
logged-in customer, and Razorpay holds no bearer token this codebase
issues (security.md section 2, "Authenticated by Razorpay's HMAC-SHA256
webhook signature, not by session token"). The ONLY authentication this
endpoint has is that signature, verified against the EXACT raw request
body before a single byte of the payload is trusted for anything -- never
a client-supplied "verified" flag, never parsing/trusting event contents
before verification succeeds (security.md section 5, steps 1-4).

Reads the raw body via `await request.body()`, never `await
request.json()` first -- see razorpay_client.verify_webhook_signature's
docstring for why a parsed-then-reserialized body cannot be used for this
check. The body is only parsed as JSON AFTER signature verification has
already passed.

Returns 200 for any signature-verified request, including ones this
service ultimately can't act on (unrecognized event type, unknown local
order) -- payment-flow.md step 4 explicitly says an unrecognized order
must not error the webhook, since a non-200 response makes Razorpay retry
indefinitely for a case that will never resolve. Returns 400 only for a
body that fails signature verification. Never returns any secret/crypto
detail in either case (security.md: "reject", not "explain why").

KNOWN DEVIATION (reported in the Day 8 final report, not silently
worked around): security.md section 5 step 4 says a signature mismatch
should "log the failure (actor=SYSTEM, action=WEBHOOK_SIGNATURE_INVALID)"
to audit_logs. audit_logs.session_id is NOT NULL (data-model.md) and a
pre-verification request has no associated session -- it may not belong
to any real session at all. Satisfying that FK here would require either
inventing a schema change (a nullable session_id, which data-model.md does
not specify) or fabricating a session_id, both of which this codebase's
own "do not invent schema / do not fabricate data" discipline rules out.
Signature failures are therefore logged server-side via the standard
logger only (same "log real detail server-side" discipline used
elsewhere in this codebase), not written to audit_logs."""

import json
import logging

from fastapi import APIRouter, HTTPException, Request
from psycopg import Connection

from apps.api.db import get_connection
from services.payments import razorpay_client
from services.payments import service as payments_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["webhooks"])


def _get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


@router.post("/webhooks/razorpay")
async def razorpay_webhook(request: Request) -> dict:
    raw_body = await request.body()
    signature = request.headers.get("X-Razorpay-Signature")

    if not razorpay_client.verify_webhook_signature(raw_body, signature):
        logger.warning(
            "razorpay webhook signature verification failed (body_length=%d, "
            "signature_present=%s)",
            len(raw_body), signature is not None,
        )
        raise HTTPException(status_code=400, detail="invalid webhook signature")

    try:
        event = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        # Signature matched but the body is not valid JSON -- should not
        # happen for a genuine Razorpay delivery. Logged, not persisted
        # (same reasoning as the signature-failure branch above), and
        # still a safe generic response.
        logger.warning("razorpay webhook body failed JSON parse after signature verification passed")
        raise HTTPException(status_code=400, detail="malformed webhook payload")

    conn: Connection = get_connection()
    try:
        result = payments_service.process_webhook_event(conn, event)
    finally:
        conn.close()

    logger.info("razorpay webhook processed: %s", result)
    return {"status": "ok"}
