"""BENCHMARK 3 -- AgentGuard evaluation latency (direct backend call).

Measures services/agentguard/evaluate.py :: evaluate() directly -- NOT an
HTTP round trip, NOT the full create_payment() path, NOT any browser
rendering. Pure in-process function call latency against the real local
Postgres (each evaluate() runs all six checks and, on a fresh
cart_id/cart_version, does the real guard_decisions INSERT).

Three populations, measured separately:
  * fresh ALLOW  -- requested == authoritative, first evaluate() for that
                    (cart, version): full 6 checks + INSERT, decision ALLOW
  * fresh BLOCK  -- requested == authoritative * 10, first evaluate():
                    full 6 checks + INSERT, decision BLOCK (cart_integrity)
  * cached       -- a second evaluate() on an already-decided
                    (cart, version): the AD-07 idempotency fast path
                    (SELECT by idempotency_key, return the stored row)

Setup cost (create_session / create_cart / add_item / create_confirmation)
is EXCLUDED from every sample -- only the evaluate() call itself is timed
with time.perf_counter().

Usage:  python -m benchmarks.bench_agentguard_latency [n_per_population]
Default n_per_population = 500  (=> 1000 fresh evaluations + 500 cached).
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from benchmarks._bench_lib import (
    LatencyStats,
    cleanup_bench_rows,
    make_confirmed_cart,
    new_connection,
    restore_products,
    snapshot_products,
    time_call,
)
from services.agentguard import evaluate as agentguard

RESULTS_DIR = Path(__file__).resolve().parent / "results"


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 500
    started_at = datetime.now(timezone.utc).isoformat()
    wall_start = time.perf_counter()

    conn = new_connection()
    products_before = snapshot_products(conn)

    fresh_allow = LatencyStats("agentguard.evaluate() -- fresh, decision=ALLOW", "ms")
    fresh_block = LatencyStats("agentguard.evaluate() -- fresh, decision=BLOCK", "ms")
    cached = LatencyStats("agentguard.evaluate() -- cached (AD-07 idempotency fast path)", "ms")

    decisions_seen = {"allow_pop": set(), "block_pop": set(), "cached_pop": set()}
    errors: list[str] = []
    setup_ms: list[float] = []

    try:
        # ---- population 1: fresh ALLOW ----
        for _ in range(n):
            s_ms, cart = time_call(make_confirmed_cart, conn, label="agentguard-latency-allow")
            setup_ms.append(s_ms)
            try:
                ms, decision = time_call(
                    agentguard.evaluate,
                    conn,
                    session_id=cart["session_id"],
                    cart_id=cart["cart_id"],
                    requested_amount_paise=cart["total_paise"],
                )
                fresh_allow.samples.append(ms)
                decisions_seen["allow_pop"].add(decision.decision)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"allow_pop: {type(exc).__name__}: {exc}")

        # ---- population 2: fresh BLOCK ----
        for _ in range(n):
            s_ms, cart = time_call(make_confirmed_cart, conn, label="agentguard-latency-block")
            setup_ms.append(s_ms)
            try:
                ms, decision = time_call(
                    agentguard.evaluate,
                    conn,
                    session_id=cart["session_id"],
                    cart_id=cart["cart_id"],
                    requested_amount_paise=cart["total_paise"] * 10,
                )
                fresh_block.samples.append(ms)
                decisions_seen["block_pop"].add(decision.decision)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"block_pop: {type(exc).__name__}: {exc}")

        # ---- population 3: cached fast path ----
        for _ in range(n):
            s_ms, cart = time_call(make_confirmed_cart, conn, label="agentguard-latency-cached")
            setup_ms.append(s_ms)
            try:
                # first evaluate() establishes the guard_decisions row (ALLOW)
                agentguard.evaluate(
                    conn, session_id=cart["session_id"], cart_id=cart["cart_id"],
                    requested_amount_paise=cart["total_paise"],
                )
                # second evaluate() on the same (cart, version) -> fast path
                ms, decision = time_call(
                    agentguard.evaluate,
                    conn,
                    session_id=cart["session_id"],
                    cart_id=cart["cart_id"],
                    requested_amount_paise=cart["total_paise"],
                )
                cached.samples.append(ms)
                decisions_seen["cached_pop"].add(decision.decision)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"cached_pop: {type(exc).__name__}: {exc}")
    finally:
        restored = restore_products(conn, products_before)
        deleted = cleanup_bench_rows(conn)
        conn.close()

    wall_elapsed_s = time.perf_counter() - wall_start

    all_fresh = LatencyStats("agentguard.evaluate() -- ALL fresh evaluations (ALLOW + BLOCK)", "ms")
    all_fresh.samples = fresh_allow.samples + fresh_block.samples

    total_attempted = 3 * n
    total_ok = len(fresh_allow.samples) + len(fresh_block.samples) + len(cached.samples)

    def throughput(stats: LatencyStats) -> float | None:
        if not stats.samples:
            return None
        mean_s = (sum(stats.samples) / len(stats.samples)) / 1000
        return 1 / mean_s if mean_s > 0 else None

    report = {
        "benchmark": "agentguard_latency (B3)",
        "measurement_type": "DIRECT BACKEND EVALUATION -- in-process agentguard.evaluate() call; not HTTP, not create_payment(), not UI",
        "database": "real local Postgres (docker agentguard-postgres, port 5433)",
        "started_at": started_at,
        "wall_elapsed_seconds": wall_elapsed_s,
        "n_per_population": n,
        "total_evaluations_attempted": total_attempted,
        "total_evaluations_successful": total_ok,
        "total_evaluations_failed": len(errors),
        "errors_sample": errors[:20],
        "decisions_observed": {k: sorted(v) for k, v in decisions_seen.items()},
        "setup_excluded_from_samples": True,
        "setup_ms_mean_for_reference": (sum(setup_ms) / len(setup_ms)) if setup_ms else None,
        "stats": {
            "all_fresh": {**all_fresh.summary(), "evaluations_per_second": throughput(all_fresh)},
            "fresh_allow": {**fresh_allow.summary(), "evaluations_per_second": throughput(fresh_allow)},
            "fresh_block": {**fresh_block.summary(), "evaluations_per_second": throughput(fresh_block)},
            "cached_idempotency_fast_path": {**cached.summary(), "evaluations_per_second": throughput(cached)},
        },
        "raw_samples_ms": {
            "fresh_allow": fresh_allow.samples,
            "fresh_block": fresh_block.samples,
            "cached": cached.samples,
        },
        "products_restored_after": restored,
        "bench_rows_deleted_after": deleted,
    }

    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = RESULTS_DIR / f"agentguard_latency_{stamp}.json"
    out_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    def line(tag: str, st: dict) -> str:
        if not st.get("count"):
            return f"  {tag:<26} (no samples)"
        return (f"  {tag:<26} n={st['count']:<5} "
                f"p50={st['median_p50']:.3f}  p95={st['p95']:.3f}  p99={st['p99']:.3f}  "
                f"mean={st['mean']:.3f}  min={st['min']:.3f}  max={st['max']:.3f}  "
                f"thr={st['evaluations_per_second']:.0f}/s")

    print(f"\n=== BENCHMARK 3 :: AgentGuard direct evaluation latency (ms) "
          f"[{wall_elapsed_s:.1f}s wall] ===")
    print(f"  evaluations: {total_ok}/{total_attempted} ok, {len(errors)} failed")
    print(f"  decisions observed: {report['decisions_observed']}")
    print(line("ALL fresh (ALLOW+BLOCK)", report["stats"]["all_fresh"]))
    print(line("fresh ALLOW", report["stats"]["fresh_allow"]))
    print(line("fresh BLOCK", report["stats"]["fresh_block"]))
    print(line("cached fast path", report["stats"]["cached_idempotency_fast_path"]))
    print(f"\n  raw results -> {out_path}")


if __name__ == "__main__":
    main()
