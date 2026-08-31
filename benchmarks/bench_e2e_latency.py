"""BENCHMARK 6 -- End-to-end payment authorization latency, at three
clearly-separated layers.

Layer A -- DIRECT BACKEND: payments_service.create_payment() called
           in-process (full authorization path: initiate_checkout pre-flight
           -> _lock_cart -> AgentGuard.evaluate() -> orders INSERT), Razorpay
           create_order replaced by the counting fake. This is the real
           "customer confirmation -> payment request -> AgentGuard -> ALLOW/
           BLOCK -> gateway" path minus the HTTP socket and minus a real
           Razorpay network call.

Layer B -- API LAYER, IN-PROCESS: the same via FastAPI's TestClient against
           apps.api.main:app (real routing, Pydantic request/response
           models, require_session bearer-token auth, exception mapping),
           Razorpay create_order overridden via app.dependency_overrides
           exactly as tests/api/test_payments.py does. No real socket.

Layer C -- REAL HTTP ROUND-TRIP: POST http://127.0.0.1:8000/payments/create
           against a separately-running uvicorn, over a real TCP socket,
           BLOCK path only (a real ALLOW there would call the real Razorpay
           Test Mode API -- out of scope; the project only uses a fake
           Razorpay for automated runs). Skipped automatically if nothing
           is listening on :8000.

For A and B: ALLOW (requested == authoritative) and BLOCK (requested ==
authoritative * 10) measured separately. Each sample is one payment
request against its OWN fresh confirmed cart; cart setup is excluded from
the timing.

Usage:  python -m benchmarks.bench_e2e_latency [n_per_cell]
Default n_per_cell = 200.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from benchmarks._bench_lib import (
    LatencyStats,
    CountingFakeRazorpay,
    cleanup_bench_rows,
    make_confirmed_cart,
    new_connection,
    restore_products,
    snapshot_products,
    time_call,
    BENCH_TAG_PREFIX,
)
from apps.api.main import app
from apps.api.routes import payments as payments_routes
from services.payments import service as payments_service

RESULTS_DIR = Path(__file__).resolve().parent / "results"
LIVE_API = "http://127.0.0.1:8000"


def _layer_a(conn, n: int) -> dict:
    allow = LatencyStats("create_payment() direct -- ALLOW", "ms")
    block = LatencyStats("create_payment() direct -- BLOCK", "ms")
    decisions = {"allow": set(), "block": set()}
    for _ in range(n):
        cart = make_confirmed_cart(conn, label="e2e-A-allow")
        razorpay = CountingFakeRazorpay()
        ms, res = time_call(
            payments_service.create_payment, conn,
            session_id=cart["session_id"], requested_amount_paise=cart["total_paise"],
            create_order=razorpay.create_order,
        )
        allow.samples.append(ms)
        decisions["allow"].add(res["decision"])
    for _ in range(n):
        cart = make_confirmed_cart(conn, label="e2e-A-block")
        razorpay = CountingFakeRazorpay()
        ms, res = time_call(
            payments_service.create_payment, conn,
            session_id=cart["session_id"], requested_amount_paise=cart["total_paise"] * 10,
            create_order=razorpay.create_order,
        )
        block.samples.append(ms)
        decisions["block"].add(res["decision"])
    return {"allow": allow, "block": block, "decisions": {k: sorted(v) for k, v in decisions.items()}}


def _layer_b(conn, n: int) -> dict:
    """API layer, in-process. Builds each cart through a real POST /session
    so we hold a real bearer token, then times POST /payments/create.
    (`conn` is unused here -- the ASGI app opens its own connections --
    but kept for call-site symmetry with _layer_a.)"""
    from fastapi.testclient import TestClient

    fake = CountingFakeRazorpay()
    app.dependency_overrides[payments_routes.get_create_order] = lambda: fake.create_order
    client = TestClient(app)

    allow = LatencyStats("POST /payments/create (in-process ASGI, fake Razorpay) -- ALLOW", "ms")
    block = LatencyStats("POST /payments/create (in-process ASGI, fake Razorpay) -- BLOCK", "ms")
    statuses = {"allow": set(), "block": set()}
    decisions = {"allow": set(), "block": set()}
    try:
        for kind, mult, stats in (("allow", 1, allow), ("block", 10, block)):
            for _ in range(n):
                token = _api_build_confirmed_cart(client)
                ms, resp = time_call(
                    client.post, "/payments/create",
                    headers={"Authorization": f"Bearer {token['token']}"},
                    json={"requested_amount_paise": token["total_paise"] * mult},
                )
                stats.samples.append(ms)
                statuses[kind].add(resp.status_code)
                body = resp.json()
                decisions[kind].add(body.get("decision"))
    finally:
        app.dependency_overrides.pop(payments_routes.get_create_order, None)
    return {
        "allow": allow, "block": block,
        "http_status": {k: sorted(v) for k, v in statuses.items()},
        "decisions": {k: sorted(v) for k, v in decisions.items()},
    }


def _api_build_confirmed_cart(client) -> dict:
    s = client.post("/session", json={"name": f"{BENCH_TAG_PREFIX}e2e-B"}).json()
    token = s["token"]
    h = {"Authorization": f"Bearer {token}"}
    products = client.get("/catalog/search", params={"q": "Adidas Runner"}).json()
    pid = next(p["id"] for p in products["results"] if p["name"] == "Adidas Runner")
    cart_id = client.post("/cart", headers=h).json()["id"]
    cart = client.post(f"/cart/{cart_id}/items", headers=h, json={"product_id": pid, "quantity": 1}).json()
    client.post(f"/checkout/{cart_id}/confirm", headers=h)
    return {"token": token, "total_paise": cart["total_paise"]}


def _layer_c(n: int) -> dict | None:
    try:
        httpx.get(f"{LIVE_API}/health", timeout=2)
    except Exception:
        return None

    block = LatencyStats("POST /payments/create (real HTTP localhost:8000) -- BLOCK", "ms")
    statuses: set[int] = set()
    decisions: set = set()
    with httpx.Client(base_url=LIVE_API, timeout=15) as c:
        for _ in range(n):
            s = c.post("/session", json={"name": f"{BENCH_TAG_PREFIX}e2e-C"}).json()
            h = {"Authorization": f"Bearer {s['token']}"}
            products = c.get("/catalog/search", params={"q": "Adidas Runner"}).json()
            pid = next(p["id"] for p in products["results"] if p["name"] == "Adidas Runner")
            cart_id = c.post("/cart", headers=h).json()["id"]
            cart = c.post(f"/cart/{cart_id}/items", headers=h, json={"product_id": pid, "quantity": 1}).json()
            c.post(f"/checkout/{cart_id}/confirm", headers=h)
            ms, resp = time_call(
                c.post, "/payments/create", headers=h,
                json={"requested_amount_paise": cart["total_paise"] * 10},
            )
            block.samples.append(ms)
            statuses.add(resp.status_code)
            decisions.add(resp.json().get("decision"))
    return {"block": block, "http_status": sorted(statuses), "decisions": sorted(decisions)}


def _stats_out(st: LatencyStats) -> dict:
    s = st.summary()
    if s.get("count"):
        mean_s = s["mean"] / 1000
        s["requests_per_second"] = 1 / mean_s if mean_s else None
    return s


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    started_at = datetime.now(timezone.utc).isoformat()
    wall_start = time.perf_counter()

    conn = new_connection()
    products_before = snapshot_products(conn)

    try:
        a = _layer_a(conn, n)
        b = _layer_b(conn, n)
        c = _layer_c(n)
    finally:
        restored = restore_products(conn, products_before)
        deleted = cleanup_bench_rows(conn)
        conn.close()

    wall_elapsed_s = time.perf_counter() - wall_start

    report = {
        "benchmark": "e2e_latency (B6)",
        "started_at": started_at,
        "wall_elapsed_seconds": wall_elapsed_s,
        "n_per_cell": n,
        "razorpay": "counting fake for all layers (Layer A: create_order param; Layer B: app.dependency_overrides; Layer C: BLOCK path only, makes no Razorpay call at all)",
        "layer_A_direct_backend_create_payment": {
            "decisions_observed": a["decisions"],
            "ALLOW": _stats_out(a["allow"]),
            "BLOCK": _stats_out(a["block"]),
        },
        "layer_B_api_in_process_ASGI": {
            "http_status_observed": b["http_status"],
            "decisions_observed": b["decisions"],
            "ALLOW": _stats_out(b["allow"]),
            "BLOCK": _stats_out(b["block"]),
        },
        "layer_C_real_http_localhost_8000": (
            {
                "http_status_observed": c["http_status"],
                "decisions_observed": c["decisions"],
                "BLOCK": _stats_out(c["block"]),
                "note": "BLOCK path only -- a real ALLOW here would call the real Razorpay Test Mode API",
            }
            if c else {"skipped": "nothing listening on 127.0.0.1:8000"}
        ),
        "raw_samples_ms": {
            "A_allow": a["allow"].samples, "A_block": a["block"].samples,
            "B_allow": b["allow"].samples, "B_block": b["block"].samples,
            "C_block": (c["block"].samples if c else []),
        },
        "products_restored_after": restored,
        "bench_rows_deleted_after": deleted,
    }

    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = RESULTS_DIR / f"e2e_latency_{stamp}.json"
    out_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    def line(tag, st):
        if not st.get("count"):
            return f"  {tag:<48} (no samples)"
        return (f"  {tag:<48} n={st['count']:<4} p50={st['median_p50']:.2f}  "
                f"p95={st['p95']:.2f}  p99={st['p99']:.2f}  mean={st['mean']:.2f} ms")

    print(f"\n=== BENCHMARK 6 :: end-to-end payment authorization latency "
          f"[{wall_elapsed_s:.1f}s wall, n={n}/cell] ===")
    print(line("A. create_payment() direct  ALLOW", report["layer_A_direct_backend_create_payment"]["ALLOW"]))
    print(line("A. create_payment() direct  BLOCK", report["layer_A_direct_backend_create_payment"]["BLOCK"]))
    print(line("B. POST /payments/create in-process  ALLOW", report["layer_B_api_in_process_ASGI"]["ALLOW"]))
    print(line("B. POST /payments/create in-process  BLOCK", report["layer_B_api_in_process_ASGI"]["BLOCK"]))
    if c:
        print(line("C. POST /payments/create real HTTP   BLOCK", report["layer_C_real_http_localhost_8000"]["BLOCK"]))
        print(f"     layer C http status: {c['http_status']}  decisions: {c['decisions']}")
    else:
        print("  C. real HTTP: skipped (no server on :8000)")
    print(f"\n  layer A decisions: {a['decisions']}   layer B decisions: {b['decisions']}  status: {b['http_status']}")
    print(f"  raw results -> {out_path}")


if __name__ == "__main__":
    main()
