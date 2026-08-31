# AgentGuard Benchmark Report

Run: 2026-08-31, single machine (Windows 11, Python 3.11.9), real local
Postgres 16 (`docker agentguard-postgres`, `localhost:5433`), seeded dev
database. All benchmarks call the **real** application code
(`services/agentguard/evaluate.py`, `services/payments/service.py`,
`services/security_lab/service.py`). The only test double is the Razorpay
`create_order` network call → an in-memory counting fake, via the
`create_order=` parameter `create_payment()` already exposes (the same
seam the repo's own test suite and Security Lab use). **No application
code was modified.** Every benchmark deletes the rows it created and
restores any product it mutated (verified in each result JSON).

Scripts + raw per-run JSON: `benchmarks/` and `benchmarks/results/`.

---

## Repository map — what each path does

| Concern | Implementation |
|---|---|
| AgentGuard evaluation | `services/agentguard/evaluate.py::evaluate(conn, *, session_id, cart_id, requested_amount_paise)` — deterministic, 6 checks (`agent_permission`, `customer_consent`, `cart_integrity`, `inventory`, `transaction_limit`, `idempotency`), never calls an LLM, never imports Razorpay |
| Payment creation | `services/payments/service.py::create_payment()` — "the only door" (AD-01/02); called by `apps/api/routes/payments.py` and `services/agent/tools.py::execute_request_payment` |
| Idempotency | `evaluate.py::_claim_idempotency_key()` builds `checkout:{cart_id}:{cart_version}`; INSERT into `guard_decisions` with a UNIQUE constraint on `idempotency_key` as the race referee (AD-07); loser catches `UniqueViolation` and returns the winner's row |
| Cart-integrity validation | `evaluate.py` check 3: live recompute via `cart_service.get_authoritative_cart_total()` (from live `products.price_paise`) vs the confirmation's `approved_amount_paise` **and** vs the untrusted `requested_amount_paise` |
| Transaction-limit validation | `evaluate.py` check 5: `authoritative_amount_paise <= merchants.max_autonomous_amount_paise` (seeded 1,000,000 paise); always the authoritative amount, never the requested one |
| Inventory validation | `evaluate.py` check 4 + `checkout_service.verify_stock()` |
| Confirmation / expiry validation | `evaluate.py` check 2 (`customer_consent`: ACTIVE, unexpired, session-owned, matching `cart_version`) + `checkout_service.initiate_checkout()` pre-flight gate inside `create_payment()` |
| Duplicate payment handling | `create_payment()`: `_get_order_for_guard_decision()` returns the existing order for a repeat ALLOW; idempotency key prevents a second `guard_decisions` row / Razorpay call |
| Razorpay integration | real: `services/payments/razorpay_client.py::create_order()`; fake: counting double in tests / Security Lab / these benchmarks |
| DB locking / concurrency | `create_payment::_lock_cart()` — atomic `UPDATE carts SET status='LOCKED' WHERE id=%s AND status='ACTIVE'`; `guard_decisions.idempotency_key` UNIQUE; `_get_order_for_update()` — `SELECT ... FOR UPDATE OF o` for `mark_order_paid/failed`; stock decrement — `UPDATE products SET stock=stock-%s WHERE id=%s AND stock>=%s` |
| Existing tests | 632 collected (`pytest.ini` → `testpaths = tests`). Incl. `tests/adversarial/test_agentguard_adversarial.py` (16 adversarial cases), `tests/payments/test_concurrency.py` (7 real multi-thread race tests), `tests/security_lab/test_service.py`, `tests/agentguard/test_evaluate.py` |
| Coverage tooling | **none** — `requirements.txt` has `pytest` only; no `coverage`/`pytest-cov` in the venv |

### Metrics that can be measured here
Security-scenario decision correctness; blocked-attack side-effect counts
(Razorpay calls, order rows); direct `evaluate()` latency (percentiles);
`create_payment()` latency; API round-trip latency (BLOCK path);
concurrency safety under N-way simultaneous requests; existing-suite
pass/fail.

### Metrics that CANNOT be measured reliably here
- **Line/branch coverage** — no coverage tooling installed.
- **Real Razorpay network latency / real ALLOW over HTTP** — would spend
  real Razorpay Test Mode quota; the project only wires a fake for
  automated runs. Only the BLOCK path (no Razorpay call) is measured over
  a real socket.
- **Production-representative throughput** — single dev machine, single
  Docker Postgres with no connection pooling; numbers are for *this*
  environment.

---

# 1. Security Detection

Command: `PYTHONPATH=. ./.venv/Scripts/python -m benchmarks.bench_security_scenarios 50`
Raw: `benchmarks/results/security_scenarios_20260831T120920Z.json`
Measurement: **direct backend** — `security_lab.run_scenario()` → real `create_payment()` / `evaluate()`.

Scenarios tested:
6  (normal_purchase, amount_manipulation, transaction_limit_violation, inventory_failure, invalid_confirmation, duplicate_payment) × 50 runs = 300 runs

Correct decisions:
300/300

Attack scenarios blocked:
200/200   (amount_manipulation, transaction_limit_violation, inventory_failure, invalid_confirmation — 50 each; "blocked" = 0 orders **and** 0 Razorpay calls)

Legitimate scenarios allowed:
50/50   (normal_purchase → ALLOW + order PENDING_PAYMENT + 1 Razorpay call)

Duplicate-payment retries handled correctly:
50/50   (2nd attempt returns the SAME order; exactly 1 Razorpay call across both attempts)

Per-scenario execution time (real `time.perf_counter` around the `create_payment()` call, from the run JSON): normal_purchase mean 33.8 ms; amount_manipulation 34.8 ms; transaction_limit_violation 32.3 ms; inventory_failure 9.1 ms; invalid_confirmation 12.0 ms (the last two are rejected at the checkout pre-flight gate, before locking/evaluate/order-insert).

# 2. Payment Safety

Same run as §1. Invariant: a run where money must not move ⇒ `orders`
rows for that cart == 0 AND Razorpay `create_order` calls == 0 (duplicate_payment: exactly 1 order + 1 Razorpay call across 2 attempts).

Blocked attempts:
250   (200 attack runs + 50 duplicate-retry runs)

Razorpay calls on blocked attempts:
0   (attack runs: 0/200 made any Razorpay call)

Razorpay orders on blocked attempts:
0   (attack runs: 0/200 created any order row)

Safety invariant:
PASS   (held for 250/250 runs)

# 3. AgentGuard Latency

Command: `PYTHONPATH=. ./.venv/Scripts/python -m benchmarks.bench_agentguard_latency 500`
Raw: `benchmarks/results/agentguard_latency_20260831T121055Z.json`
Measurement: **direct backend evaluation** — in-process `agentguard.evaluate()`; not HTTP, not `create_payment()`, not UI. Each fresh call runs all 6 checks + the real `guard_decisions` INSERT/commit. Cart setup excluded. Single thread, one connection.

Evaluations:
1500 attempted, 1500 successful, 0 failed   (1000 fresh + 500 cached)

p50:
15.54 ms   (all 1000 fresh; ALLOW-only 14.89 ms, BLOCK-only 15.94 ms)

p95:
24.85 ms   (fresh)

p99:
29.25 ms   (fresh)

Average:
15.72 ms   (fresh);   min 4.42 ms, max 41.36 ms

Throughput:
~64 evaluations/sec   (= 1 / mean, single-threaded sequential — NOT a concurrency ceiling)

Cached (AD-07 idempotency fast path), n=500: p50 10.93 ms, p95 16.96 ms, mean 11.01 ms.

# 4. Concurrency

Command: `PYTHONPATH=. ./.venv/Scripts/python -m benchmarks.bench_concurrency 12`
Raw: `benchmarks/results/concurrency_20260831T121139Z.json`
Measurement: **direct backend** — N threads × N separate psycopg connections calling `create_payment()` on ONE shared freshly-confirmed cart, released together off a `threading.Barrier`. Post-state verified on a fresh connection each iteration.

Concurrent requests tested:
2, 5, 10, 25, 50 — 12 iterations each = 60 iterations, **1,104 total concurrent requests**

Duplicate/unsafe transitions:
0   (every iteration: exactly 1 `orders` row, exactly 1 `guard_decisions` ALLOW row, exactly 1 Razorpay call, cart LOCKED)

Failures:
0 unexpected exceptions / 0 DB errors / 0 unexpected BLOCK decisions.
Losing threads returned safe rejections only — `CartLockConflictError` (majority) or `CartNotReadyError` (same lock loss seen one step earlier at `initiate_checkout()`'s `require_active` gate; still HTTP 409, still no state created).

Result:
PASS   (invariant held for 60/60 iterations across N = 2…50). This is 60/60 over the stated levels — not a proof of "100% prevention" in the abstract.

# 5. Test Suite

Command: `PYTHONPATH=. ./.venv/Scripts/python -m pytest tests/ -q`
Raw: `benchmarks/results/pytest_b5_20260831.txt`

Tests:
632

Passed:
632

Failed:
0

Skipped:
0   (also 0 errors)

Execution time:
277.98 s (4 min 37 s)

Coverage:
Not measured — no `coverage`/`pytest-cov` in the repo or venv. To measure: `pip install coverage && coverage run -m pytest tests/ && coverage report`.

Includes (existing, not written for this task): `tests/adversarial/test_agentguard_adversarial.py` — 16 adversarial payment cases; `tests/payments/test_concurrency.py` — 7 real multi-threaded race-condition tests; `tests/agentguard/test_evaluate.py` — 23 AgentGuard unit tests; `tests/security_lab/test_service.py` — 12 Security-Lab scenario tests. The 3 benchmark-specific test files added by earlier work in this repo (`tests/frontend/test_payment_checkpoint_security.py`, `tests/frontend/test_payment_proxy_preserves_requested_amount.py`, `tests/agent/test_system_prompt.py`) are part of the 632 and also pass.

# 6. End-to-End

Command: `PYTHONPATH=. ./.venv/Scripts/python -m benchmarks.bench_e2e_latency 250`
Raw: `benchmarks/results/e2e_latency_20260831T121948Z.json`

Requests:
250 per cell — Layer A (direct `create_payment()`) ALLOW + BLOCK; Layer B (in-process `POST /payments/create`) ALLOW + BLOCK; Layer C (real HTTP `POST http://127.0.0.1:8000/payments/create`) BLOCK only.

p50:
- Layer A direct `create_payment()`: 40.95 ms (ALLOW) / 40.55 ms (BLOCK)
- Layer B in-process API: 151.71 ms (ALLOW) / 146.50 ms (BLOCK)
- **Layer C real HTTP round-trip (BLOCK): 144.02 ms**

p95:
- Layer A: 63.69 ms (ALLOW) / 61.51 ms (BLOCK)
- Layer B: 212.71 ms (ALLOW) / 192.41 ms (BLOCK)
- **Layer C real HTTP (BLOCK): 185.34 ms**

Separation of latency:
- AgentGuard `evaluate()` alone: ~15.5 ms p50 (§3)
- full in-process authorization (`create_payment()`): ~41 ms p50
- full HTTP authorization: ~144 ms p50 — the extra ~100 ms is **unpooled
  per-request DB connections** (`apps/api/db.py`: "No pooling yet";
  `POST /payments/create` opens 2 `psycopg.connect()` at ~30 ms each).
  Bare `GET /health` round-trip ≈ 2.8 ms p50, so framework/socket cost is
  negligible.
All Layer B/C responses were HTTP 200 with the expected ALLOW/BLOCK.

---

# 7. Resume-Worthy Metrics

Only numbers with a raw result file behind them.

### 1. 100% correct authorization decisions across 6 adversarial payment scenarios (300 runs)
- **Number:** 300 / 300 correct; attack scenarios 200/200 blocked; legitimate 50/50 allowed.
- **Measured:** real `create_payment()`/`AgentGuard.evaluate()` decision + the resulting DB side-effects (order rows, `guard_decisions`, Razorpay call count) checked after each run — not HTTP status codes.
- **Command:** `python -m benchmarks.bench_security_scenarios 50` → `security_scenarios_20260831T120920Z.json`
- **Defensible because:** scenarios are the repo's own Security Lab (amount manipulation, transaction-limit bypass, post-confirmation inventory loss, expired confirmation, duplicate charge); real Postgres; every decision comes from the real code, none hardcoded; 50 repetitions each.

### 2. Payment-safety invariant: 0 gateway calls / 0 orders on 250/250 blocked attempts
- **Number:** 250 / 250 runs held the invariant; attack runs specifically: 0/200 Razorpay calls, 0/200 order rows.
- **Measured:** counting fake records every `create_order` call; `orders` table queried directly per run.
- **Command:** same run as metric 1.
- **Defensible because:** it is a hard binary property (a blocked attack cannot reach the payment gateway or create an order), verified against the database, repeated 250 times with zero exceptions.

### 3. AgentGuard evaluation latency: p50 15.5 ms / p95 24.8 ms / p99 29.2 ms over 1,000 evaluations
- **Number:** p50 15.54 ms, p95 24.85 ms, p99 29.25 ms, mean 15.72 ms; 1000/1000 successful.
- **Measured:** direct in-process `agentguard.evaluate()` timed with `perf_counter`, including the real `guard_decisions` INSERT; setup excluded; percentiles computed from the 1000 raw samples.
- **Command:** `python -m benchmarks.bench_agentguard_latency 500` → `agentguard_latency_20260831T121055Z.json`
- **Defensible because:** narrow, well-defined unit (one function call), large sample, real DB, raw samples saved; ALLOW vs BLOCK measured separately and differ by <1 ms p50 (all 6 checks always run).

### 4. 1,104 concurrent payment requests, 0 duplicate orders / 0 unsafe state transitions
- **Number:** 60 iterations at N = 2/5/10/25/50 (12 each), 1,104 total simultaneous `create_payment()` calls; 0 duplicate orders, 0 unsafe/invalid iterations, 0 unexpected errors.
- **Measured:** real OS threads, one real psycopg connection per thread, `threading.Barrier` release; post-state (`orders` count, `guard_decisions` count, cart status, Razorpay call count) read on a fresh connection after each iteration.
- **Command:** `python -m benchmarks.bench_concurrency 12` → `concurrency_20260831T121139Z.json`
- **Defensible because:** it exercises a real race (`_lock_cart` conditional UPDATE + `guard_decisions.idempotency_key` UNIQUE) with genuine parallelism, and the invariant is checked from the database, not from return values alone. Claim it as "60/60 iterations at up to 50-way concurrency", not "100% in all cases".

### 5. Full regression suite green: 632 / 632 tests passing
- **Number:** 632 passed, 0 failed, 0 skipped, 0 errors, 277.98 s.
- **Measured:** `pytest tests/` against the real seeded Postgres (and, for the 67 frontend tests, real Next.js + real backend subprocesses).
- **Command:** `python -m pytest tests/ -q` → `benchmarks/results/pytest_b5_20260831.txt`
- **Defensible because:** it is the project's own suite, run in full, with no `-k` filter, no xfail/skip masking; the count includes 16 adversarial payment cases and 7 real multi-threaded race tests. State it as "632-test suite, 100% pass" — coverage % is *not* measured, so don't imply it.

---

## Strongest single metric

**Software / AI engineering resume → Metric 4 (concurrency).**
"Stress-tested 1,104 concurrent payment authorizations (up to 50-way) with
0 duplicate orders / unsafe state transitions, backed by a Postgres
conditional-lock + UNIQUE-constraint idempotency design." It shows you
identified a hard systems problem (payment race conditions), designed a
specific mechanism, and *proved* it under real parallelism — rarer and
more senior-signal than a latency number.

**Cybersecurity / fintech resume → Metric 2 (payment-safety invariant).**
"Enforced and verified a payment-authorization boundary where every
blocked adversarial attempt (250/250) resulted in zero payment-gateway
calls and zero order creation." It is the exact property a fintech
security reviewer cares about — a failed/again authorization check cannot
move money — stated as a measured invariant, not an aspiration. Pair it
with Metric 1 for the scenario coverage (amount manipulation, limit
bypass, stale authorization, inventory, duplicate charge).
