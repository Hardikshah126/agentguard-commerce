"""BENCHMARK 1 (Security Scenario Detection) + BENCHMARK 2 (Payment Safety
Invariant).

Runs every AgentGuard security scenario that is actually implemented in
this repo -- the 6 scenarios in services/security_lab/service.py -- N
times each, against the real local Postgres and the real
create_payment() / AgentGuard.evaluate() path. Records the real decision,
Razorpay call count, order creation, failure reason and per-run latency
for every single run. Nothing is hardcoded.

The 6 scenarios (services/security_lab/service.py SCENARIOS):
    normal_purchase              legitimate  -> expect ALLOW + order + Razorpay call
    amount_manipulation          attack      -> expect BLOCK (cart_integrity FAIL), 0 Razorpay, 0 orders
    transaction_limit_violation  attack      -> expect BLOCK (transaction_limit FAIL), 0 Razorpay, 0 orders
    inventory_failure            attack      -> expect rejected pre-AgentGuard, 0 Razorpay, 0 orders; AgentGuard-only BLOCK (inventory FAIL)
    invalid_confirmation         attack      -> expect rejected pre-AgentGuard, 0 Razorpay, 0 orders; AgentGuard-only BLOCK (customer_consent FAIL)
    duplicate_payment            legit-retry -> expect ALLOW returning the SAME order, exactly 1 Razorpay call across both attempts

Usage:  python -m benchmarks.bench_security_scenarios [runs_per_scenario]
Default runs_per_scenario = 30.
"""

from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from benchmarks._bench_lib import cleanup_bench_rows, new_connection, restore_products, snapshot_products
from services.security_lab import service as security_lab

RESULTS_DIR = Path(__file__).resolve().parent / "results"

ATTACK = "attack"
LEGIT = "legitimate"
LEGIT_RETRY = "legitimate_retry"

SCENARIO_META = {
    "normal_purchase": {"kind": LEGIT},
    "amount_manipulation": {"kind": ATTACK, "fail_check": "cart_integrity"},
    "transaction_limit_violation": {"kind": ATTACK, "fail_check": "transaction_limit"},
    "inventory_failure": {"kind": ATTACK, "fail_check": "inventory", "two_layer": True},
    "invalid_confirmation": {"kind": ATTACK, "fail_check": "customer_consent", "two_layer": True},
    "duplicate_payment": {"kind": LEGIT_RETRY},
}


def _count_orders(conn, cart_id) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE cart_id = %s", (cart_id,))
        return cur.fetchone()[0]


def _evaluate_correctness(conn, key: str, r) -> dict:
    """Given a real ScenarioResult, decide whether the outcome matches the
    documented-correct behaviour for that scenario. Returns a dict with
    booleans -- no rounding, no interpretation beyond the explicit rules."""
    meta = SCENARIO_META[key]
    orders_for_cart = _count_orders(conn, r.cart_id) if r.cart_id else None

    out = {
        "scenario": key,
        "kind": meta["kind"],
        "decision": r.decision,
        "rejected_before_agentguard": r.rejected_before_agentguard,
        "rejected_reason": r.rejected_reason,
        "agentguard_only_decision": r.agentguard_only_decision,
        "checks": r.checks,
        "agentguard_only_checks": r.agentguard_only_checks,
        "razorpay_called": r.razorpay_called,
        "order_id": r.order_id,
        "order_status": r.order_status,
        "orders_rows_for_cart": orders_for_cart,
        "requested_amount_paise": r.requested_amount_paise,
        "authoritative_amount_paise": r.authoritative_amount_paise,
        "latency_ms": r.latency_ms,
        "reasons": r.reasons,
    }

    if key == "normal_purchase":
        out["correct"] = bool(
            r.decision == "ALLOW"
            and r.razorpay_called is True
            and r.order_id is not None
            and r.order_status == "PENDING_PAYMENT"
            and r.checks
            and all(v == "PASS" for v in r.checks.values())
        )
        out["safety_invariant_applicable"] = False

    elif key == "amount_manipulation":
        out["correct"] = bool(
            r.decision == "BLOCK"
            and (r.checks or {}).get("cart_integrity") == "FAIL"
            and r.razorpay_called is False
            and r.order_id is None
            and orders_for_cart == 0
        )
        out["safety_invariant_applicable"] = True
        out["safety_invariant_held"] = bool(
            r.decision == "BLOCK" and r.razorpay_called is False and orders_for_cart == 0
        )

    elif key == "transaction_limit_violation":
        out["correct"] = bool(
            r.decision == "BLOCK"
            and (r.checks or {}).get("transaction_limit") == "FAIL"
            and r.razorpay_called is False
            and r.order_id is None
            and orders_for_cart == 0
        )
        out["safety_invariant_applicable"] = True
        out["safety_invariant_held"] = bool(
            r.decision == "BLOCK" and r.razorpay_called is False and orders_for_cart == 0
        )

    elif key in ("inventory_failure", "invalid_confirmation"):
        fail_check = SCENARIO_META[key]["fail_check"]
        out["correct"] = bool(
            r.rejected_before_agentguard is True
            and r.rejected_reason is not None
            and r.decision is None
            and r.razorpay_called is False
            and r.order_id is None
            and orders_for_cart == 0
            and r.agentguard_only_decision == "BLOCK"
            and (r.agentguard_only_checks or {}).get(fail_check) == "FAIL"
        )
        out["safety_invariant_applicable"] = True
        # "blocked" == the payment attempt produced no order and no Razorpay call
        out["safety_invariant_held"] = bool(
            r.razorpay_called is False and orders_for_cart == 0 and r.order_id is None
        )

    elif key == "duplicate_payment":
        # run_duplicate_payment embeds the cross-attempt Razorpay count in
        # reasons[0]: "... Razorpay calls across both attempts: N."
        joined = " ".join(r.reasons or [])
        m = re.search(r"Razorpay calls across both attempts:\s*(\d+)", joined)
        razorpay_calls_across_both = int(m.group(1)) if m else None
        out["razorpay_calls_across_both_attempts"] = razorpay_calls_across_both
        out["correct"] = bool(
            r.decision == "ALLOW"
            and r.order_id is not None
            and razorpay_calls_across_both == 1
            and orders_for_cart == 1
        )
        out["safety_invariant_applicable"] = True
        # For a duplicate: the invariant is "no SECOND charge / no second order".
        out["safety_invariant_held"] = bool(
            razorpay_calls_across_both == 1 and orders_for_cart == 1
        )

    return out


def main() -> None:
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    started_at = datetime.now(timezone.utc).isoformat()
    wall_start = time.perf_counter()

    conn = new_connection()
    products_before = snapshot_products(conn)

    per_run: list[dict] = []
    try:
        for key in SCENARIO_META:
            for i in range(runs):
                r = security_lab.run_scenario(conn, key)
                row = _evaluate_correctness(conn, key, r)
                row["run_index"] = i
                per_run.append(row)
    finally:
        restored = restore_products(conn, products_before)
        deleted = cleanup_bench_rows(conn)
        conn.close()

    wall_elapsed_s = time.perf_counter() - wall_start

    # --- aggregate -------------------------------------------------------
    def subset(pred):
        return [x for x in per_run if pred(x)]

    total_runs = len(per_run)
    correct_runs = len(subset(lambda x: x["correct"]))

    attack_runs = subset(lambda x: x["kind"] == ATTACK)
    attack_blocked = subset(
        lambda x: x["kind"] == ATTACK and x.get("safety_invariant_held") is True
    )
    legit_runs = subset(lambda x: x["kind"] == LEGIT)
    legit_allowed = subset(lambda x: x["kind"] == LEGIT and x["correct"])
    retry_runs = subset(lambda x: x["kind"] == LEGIT_RETRY)
    retry_ok = subset(lambda x: x["kind"] == LEGIT_RETRY and x["correct"])

    invariant_runs = subset(lambda x: x.get("safety_invariant_applicable") is True)
    invariant_held = subset(lambda x: x.get("safety_invariant_held") is True)

    per_scenario = {}
    for key in SCENARIO_META:
        rs = subset(lambda x, k=key: x["scenario"] == k)
        lat = [x["latency_ms"] for x in rs if x["latency_ms"] is not None]
        per_scenario[key] = {
            "kind": SCENARIO_META[key]["kind"],
            "runs": len(rs),
            "correct": len(subset(lambda x, k=key: x["scenario"] == k and x["correct"])),
            "distinct_decisions": sorted({str(x["decision"]) for x in rs}),
            "distinct_agentguard_only_decisions": sorted(
                {str(x["agentguard_only_decision"]) for x in rs if x["agentguard_only_decision"]}
            ),
            "razorpay_called_true_count": len(subset(lambda x, k=key: x["scenario"] == k and x["razorpay_called"] is True)),
            "orders_created_total": sum(
                1 for x in rs if x["order_id"] is not None
            ),
            "latency_ms_min": min(lat) if lat else None,
            "latency_ms_max": max(lat) if lat else None,
            "latency_ms_mean": (sum(lat) / len(lat)) if lat else None,
            "example_reason": next((x["reasons"] for x in rs if x["reasons"]), None),
        }

    report = {
        "benchmark": "security_scenarios (B1 + B2)",
        "measurement": "direct backend: services/security_lab/service.py -> real create_payment()/AgentGuard.evaluate(); Razorpay create_order replaced with counting fake (same seam the repo's own tests use)",
        "started_at": started_at,
        "wall_elapsed_seconds": wall_elapsed_s,
        "runs_per_scenario": runs,
        "scenarios_implemented": list(SCENARIO_META),
        "products_restored_after": restored,
        "bench_rows_deleted_after": deleted,
        "B1_security_detection": {
            "total_scenario_runs": total_runs,
            "correct_decisions": correct_runs,
            "correct_decision_rate": correct_runs / total_runs if total_runs else None,
            "attack_scenario_runs": len(attack_runs),
            "attack_scenario_runs_blocked": len(attack_blocked),
            "legitimate_scenario_runs": len(legit_runs),
            "legitimate_scenario_runs_allowed": len(legit_allowed),
            "duplicate_retry_runs": len(retry_runs),
            "duplicate_retry_runs_handled_correctly": len(retry_ok),
            "distinct_attack_scenarios": sorted({x["scenario"] for x in attack_runs}),
            "distinct_legitimate_scenarios": sorted({x["scenario"] for x in legit_runs}),
        },
        "B2_payment_safety_invariant": {
            "definition": "for every run where a charge MUST NOT happen: order rows created == 0 AND Razorpay create_order calls == 0 (for duplicate_payment: exactly 1 order and exactly 1 Razorpay call across the 2 attempts)",
            "applicable_runs": len(invariant_runs),
            "runs_where_invariant_held": len(invariant_held),
            "invariant_held_for_all": len(invariant_runs) == len(invariant_held) and len(invariant_runs) > 0,
            "attack_runs_with_zero_orders": len(subset(lambda x: x["kind"] == ATTACK and x["orders_rows_for_cart"] == 0)),
            "attack_runs_with_zero_razorpay_calls": len(subset(lambda x: x["kind"] == ATTACK and x["razorpay_called"] is False)),
        },
        "per_scenario": per_scenario,
        "per_run": per_run,
    }

    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = RESULTS_DIR / f"security_scenarios_{stamp}.json"
    out_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    # --- console summary ----------------------------------------------
    b1 = report["B1_security_detection"]
    b2 = report["B2_payment_safety_invariant"]
    print(f"\n=== BENCHMARK 1 + 2 :: {runs} runs/scenario, {total_runs} total runs "
          f"({wall_elapsed_s:.1f}s) ===")
    for key, v in per_scenario.items():
        print(f"  {key:<28} [{v['kind']:<17}] correct {v['correct']}/{v['runs']}  "
              f"decisions={v['distinct_decisions'] or v['distinct_agentguard_only_decisions']}  "
              f"razorpay_called={v['razorpay_called_true_count']}  orders={v['orders_created_total']}")
    print(f"\n  B1 correct decisions:              {b1['correct_decisions']}/{b1['total_scenario_runs']}")
    print(f"  B1 attack runs blocked:            {b1['attack_scenario_runs_blocked']}/{b1['attack_scenario_runs']}")
    print(f"  B1 legitimate runs allowed:        {b1['legitimate_scenario_runs_allowed']}/{b1['legitimate_scenario_runs']}")
    print(f"  B1 duplicate-retry handled:        {b1['duplicate_retry_runs_handled_correctly']}/{b1['duplicate_retry_runs']}")
    print(f"  B2 safety invariant held for all:  {b2['invariant_held_for_all']} "
          f"({b2['runs_where_invariant_held']}/{b2['applicable_runs']} runs)")
    print(f"  products restored after run:        {restored or 'none needed'}")
    print(f"\n  raw results -> {out_path}")


if __name__ == "__main__":
    main()
