"""Day 1 webhook delivery smoke test.

THROWAWAY DIAGNOSTIC SCRIPT -- not the production webhook handler. Its only
job is to prove that a real Razorpay Test Mode webhook can reach this
machine at all. It does NOT verify the webhook signature (that's Day 8,
per docs/implementation-plan.md and docs/security.md section 5) -- it just logs
whatever arrives, so you can confirm delivery end-to-end before any
verification logic is built.

Uses only the Python standard library on purpose -- no framework needed for
"log every request that hits this port."

Usage:
    python scripts/webhook_listener.py [port]
        Default port: 8001 (separate from the FastAPI app's 8000, so both
        can run at once).

Then, to actually receive a real event from Razorpay, you need a public
URL pointing at this port -- see the "what you need to configure" section
in the Day 1 report for the exact ngrok command, since ngrok is not
installed in this environment and this script cannot install it for you.
"""

import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer


class WebhookLogger(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802 -- required name by BaseHTTPRequestHandler
        content_length = int(self.headers.get("Content-Length", 0))
        raw_body = self.rfile.read(content_length)

        timestamp = datetime.now(timezone.utc).isoformat()
        print(f"\n=== webhook received at {timestamp} ===")
        print(f"path: {self.path}")
        print("headers:")
        for name, value in self.headers.items():
            print(f"  {name}: {value}")
        signature = self.headers.get("X-Razorpay-Signature")
        if signature:
            print(f"\nX-Razorpay-Signature present: {signature}")
            print(
                "(NOT verified -- signature verification is Day 8 work, "
                "see docs/security.md section 5. This script only proves delivery.)"
            )
        else:
            print("\nNo X-Razorpay-Signature header on this request.")
        print(f"\nbody ({len(raw_body)} bytes):")
        print(raw_body.decode("utf-8", errors="replace"))
        print("=== end webhook ===\n")

        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"OK")

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass  # suppress default request logging; we print our own detail above


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8001
    server = HTTPServer(("0.0.0.0", port), WebhookLogger)
    print(f"Listening for webhook POSTs on http://0.0.0.0:{port}/  (Ctrl+C to stop)")
    print("This machine is not publicly reachable yet -- see the Day 1 report")
    print("for the ngrok command needed to expose this port to Razorpay.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
