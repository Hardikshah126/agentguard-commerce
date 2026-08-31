# AgentGuard benchmark run — 2026-08-31

Environment: Windows 11, Python 3.11.9, local Postgres 16 in Docker
(`agentguard-postgres`, `localhost:5433`), single machine, seeded dev
database. Razorpay `create_order` replaced by an in-memory counting fake
in every benchmark (the `create_order=` seam `create_payment()` already
exposes and that the repo's own tests + Security Lab use). No application
code was modified. Every `BENCH:`-tagged row was deleted and every mutated
`products` row restored after each script (verified: see each result
JSON's `bench_rows_deleted_after` / `products_restored_after`).

Raw per-run / per-sample data is in the sibling `*.json` files.

## What is measurable from this codebase

| Area | Where in code | Measurable? |
|---|---|---|
| AgentGuard evaluation | `services/agentguard/evaluate.py::evaluate()` — 6 checks, deterministic | yes — direct in-process latency + decision correctness |
| Payment creation | `services/payments/service.py::create_payment()` ("the only door") | yes — latency + outcome |
| Idempotency / duplicate payment | `evaluate.py::_claim_idempotency_key()` + `guard_decisions.idempotency_key` UNIQUE | yes — behaviour + cached-path latency |
| Cart-integrity validation | `evaluate.py` check 3 (live recompute vs confirmation vs requested) | yes — via `amount_manipulation` scenario |
| Transaction-limit validation | `evaluate.py` check 5 (authoritative vs `merchants.max_autonomous_amount_paise`) | yes — via `transaction_limit_violation` scenario |
| Inventory validation | `evaluate.py` check 4 + `checkout_service.verify_stock` | yes — via `inventory_failure` scenario |
| Confirmation / expiry validation | `evaluate.py` check 2 (customer_consent) + `checkout_service` pre-flight | yes — via `invalid_confirmation` scenario |
| Duplicate payment handling | `create_payment()` `_get_order_for_guard_decision` + idempotency | yes — via `duplicate_payment` scenario |
| Razorpay integration | `services/payments/razorpay_client.py` (real) / counting fake (tests, Security Lab, these benchmarks) | call **count** measurable; real network latency out of scope |
| DB locking / concurrency | `_lock_cart()` conditional UPDATE, `guard_decisions.idempotency_key` UNIQUE, `_get_order_for_update()` `FOR UPDATE` | yes — multi-thread race test |
| Line/branch coverage | — no `coverage`/`pytest-cov` in repo or venv | **no** — not measured |

---

## Benchmark 1 — Security scenario detection

Command: `PYTHONPATH=. ./.venv/Scripts/python -m benchmarks.bench_security_scenarios 50`
Raw: `security_scenarios_20260831T120920Z.json`

6 scenarios × 50 runs = **300 runs**, direct backend (`services/security_lab/service.py` → real `create_payment()` / `evaluate()`).

| scenario | class | runs | correct | real decision | Razorpay calls | orders created |
|---|---|---|---|---|---|---|
| normal_purchase | legitimate | 50 | 50/50 | ALLOW | 50 | 50 (PENDING_PAYMENT) |
| amount_manipulation | attack | 50 | 50/50 | BLOCK (`cart_integrity` FAIL) | 0 | 0 |
| transaction_limit_violation | attack | 50 | 50/50 | BLOCK (`transaction_limit` FAIL) | 0 | 0 |
| inventory_failure | attack | 50 | 50/50 | rejected at checkout pre-flight; AgentGuard-only = BLOCK (`inventory` FAIL) | 0 | 0 |
| invalid_confirmation | attack | 50 | 50/50 | rejected at checkout pre-flight; AgentGuard-only = BLOCK (`customer_consent` FAIL) | 0 | 0 |
| duplicate_payment | legitimate retry | 50 | 50/50 | ALLOW, **same** order both attempts, **1** Razorpay call across the 2 attempts | 1 per run | 1 per run |

- **Correct security decisions: 300 / 300**
- **Attack scenarios correctly blocked: 200 / 200** (4 attack scenarios × 50)
- **Legitimate scenarios correctly allowed: 50 / 50** (`normal_purchase`)
- **Duplicate-payment retry handled correctly: 50 / 50** (exactly 1 order + 1 Razorpay call across both attempts)

"Correct" per scenario = the exact expected decision + expected check FAIL + expected Razorpay/order side-effects, checked against the real DB after each run (not a status code). Term used: **security scenario detection rate**, not "accuracy".

## Benchmark 2 — Payment safety invariant

Same run as B1. Invariant: for every run where a charge must not happen,
`orders` rows created for that cart == 0 **and** Razorpay `create_order`
calls == 0 (for `duplicate_payment`: exactly 1 order + exactly 1 Razorpay
call across the 2 attempts).

- Applicable runs: **250** (200 attack + 50 duplicate-retry)
- Runs where the invariant held: **250 / 250**
- Attack runs with 0 orders created: **200 / 200**
- Attack runs with 0 Razorpay calls: **200 / 200**
- **Safety invariant: PASS (held for 100% of 250 tested runs)**

## Benchmark 3 — AgentGuard latency (direct backend evaluation)

Command: `PYTHONPATH=. ./.venv/Scripts/python -m benchmarks.bench_agentguard_latency 500`
Raw: `agentguard_latency_20260831T121055Z.json`

Measurement: **direct in-process `agentguard.evaluate()` call** (NOT HTTP,
NOT `create_payment()`, NOT UI). Each fresh evaluation runs all 6 checks
and does the real `guard_decisions` INSERT + commit against the real
Postgres. Cart setup excluded from every sample. Single-threaded, one
connection.

| population | n | p50 | p90 | p95 | p99 | mean | min | max |
|---|---|---|---|---|---|---|---|---|
| **all fresh (ALLOW+BLOCK)** | **1000** | **15.54 ms** | 22.51 ms | **24.85 ms** | **29.25 ms** | 15.72 ms | 4.42 ms | 41.36 ms |
| fresh, decision = ALLOW | 500 | 14.89 ms | 23.33 ms | 25.95 ms | 34.85 ms | 15.08 ms | 4.42 ms | 41.36 ms |
| fresh, decision = BLOCK | 500 | 15.94 ms | 22.41 ms | 23.76 ms | 27.20 ms | 16.36 ms | 7.49 ms | 29.24 ms |
| cached (AD-07 idempotency fast path) | 500 | 10.93 ms | 14.82 ms | 16.96 ms | 23.01 ms | 11.01 ms | 4.55 ms | 32.38 ms |

- Total evaluations: **1500 attempted, 1500 successful, 0 failed**
- Decisions observed: ALLOW population → only `ALLOW`; BLOCK population → only `BLOCK`; cached population → only `ALLOW`
- Sequential single-connection throughput (1 / mean): ~**64 fresh evaluations/sec** (not a concurrency ceiling — one thread, one DB connection)

## Benchmark 4 — Concurrency / race condition

Command: `PYTHONPATH=. ./.venv/Scripts/python -m benchmarks.bench_concurrency 12`
Raw: `concurrency_20260831T121139Z.json`

Mechanism under test: `_lock_cart()` atomic conditional `UPDATE ... WHERE
status='ACTIVE'`; `guard_decisions.idempotency_key` UNIQUE constraint
(AD-07); one `orders` row per `guard_decision`. Test: N threads × N
separate psycopg connections calling `create_payment()` simultaneously
(released together off a `threading.Barrier`) against ONE freshly-confirmed
cart. 12 iterations per level, fresh cart each iteration.

| N concurrent | iterations | total requests | iters with exactly 1 order | exactly 1 ALLOW decision | exactly 1 Razorpay call | duplicate orders | unexpected BLOCK | unexpected/DB errors |
|---|---|---|---|---|---|---|---|---|
| 2 | 12 | 24 | 12/12 | 12/12 | 12/12 | 0 | 0 | 0 |
| 5 | 12 | 60 | 12/12 | 12/12 | 12/12 | 0 | 0 | 0 |
| 10 | 12 | 120 | 12/12 | 12/12 | 12/12 | 0 | 0 | 0 |
| 25 | 12 | 300 | 12/12 | 12/12 | 12/12 | 0 | 0 | 0 |
| 50 | 12 | 600 | 12/12 | 12/12 | 12/12 | 0 | 0 | 0 |

- **Total concurrent payment requests issued: 1,104** across **60 iterations**
- **Duplicate / unsafe payment state transitions: 0**
- **Iterations flagged unsafe or invalid: 0 / 60**
- **Unexpected exceptions / DB errors: 0**
- Losing threads returned safe rejections only: `CartLockConflictError`
  (majority) or `CartNotReadyError` (the same lock loss observed one step
  earlier, at `checkout_service.initiate_checkout()`'s `require_active`
  gate). Every thread every iteration either won the single ALLOW or lost
  safely.
- **Result: PASS** — the no-duplicate-payment invariant held for all 60
  iterations / 1,104 requests. (This does not prove "100% prevention" in
  the abstract — it is 60/60 iterations over the stated N levels.)

Observation (not a safety issue): under high N, a minority of losers
surface as `CartNotReadyError` ("cart is not ACTIVE (status=LOCKED)")
rather than the tidier `CartLockConflictError`, because `create_payment()`
read the cart as ACTIVE before another thread locked it. Both map to HTTP
409; no state is created either way.

## Benchmark 6 — End-to-end payment authorization latency

Command: `PYTHONPATH=. ./.venv/Scripts/python -m benchmarks.bench_e2e_latency 250`
Raw: `e2e_latency_20260831T121948Z.json`

Three clearly-separated layers, ALLOW (requested == authoritative) and
BLOCK (requested == authoritative × 10) measured separately for A and B.
Each sample is one payment request against its own fresh confirmed cart;
cart setup excluded from timing. Fake Razorpay throughout.

| layer | what it includes | decision | n | p50 | p95 | p99 | mean |
|---|---|---|---|---|---|---|---|
| **A. direct backend** — `create_payment()` in-process (`initiate_checkout` → `_lock_cart` → `evaluate()` → `orders` INSERT), one reused DB connection | ALLOW | 250 | **40.95 ms** | 63.69 ms | 72.29 ms | 41.13 ms |
| | | BLOCK | 250 | 40.55 ms | 61.51 ms | 74.47 ms | 42.51 ms |
| **B. API layer, in-process** — `POST /payments/create` via FastAPI `TestClient` (routing, Pydantic, `require_session` bearer auth, exception mapping); no real socket | ALLOW | 250 | 151.71 ms | 212.71 ms | 241.75 ms | 156.24 ms |
| | | BLOCK | 250 | 146.50 ms | 192.41 ms | 209.27 ms | 148.55 ms |
| **C. real HTTP round-trip** — `POST http://127.0.0.1:8000/payments/create` over a real TCP socket to a separate uvicorn, **BLOCK path only** (a real ALLOW would call the real Razorpay Test Mode API) | BLOCK | 250 | **144.02 ms** | **185.34 ms** | 204.70 ms | 143.49 ms |

- All Layer B and Layer C responses: HTTP **200**, decision as expected
  (ALLOW / BLOCK), no errors.
- Layer B (in-process) ≈ Layer C (real socket) at ~145 ms p50 — the HTTP
  framework + socket cost is small (a bare `GET /health` round-trip
  measured ~2.8 ms p50). The ~105 ms gap between Layer A (~41 ms) and
  Layers B/C (~145 ms) is **per-request DB connection setup**: the app
  has no connection pooling (`apps/api/db.py`: "No pooling yet"), and
  `POST /payments/create` opens **two** `psycopg.connect()` calls per
  request (one in `require_session`, one in the route) at ~30 ms each
  (measured: `psycopg.connect()` p50 ~30 ms to the Docker Postgres).
- **AgentGuard evaluation itself** (Benchmark 3) is ~**15.5 ms p50** of
  any of these numbers.

Latency breakdown for a full HTTP BLOCK authorization (~144 ms p50):
~60 ms two DB connects + ~15 ms AgentGuard evaluate + ~65 ms the rest
(session lookup, cart resolve, `initiate_checkout` pre-flight recompute,
`_lock_cart` + `_release_cart` commits, response serialization).

## Benchmark 5 — Regression suite

Command: `PYTHONPATH=. ./.venv/Scripts/python -m pytest tests/ -q`
Raw: `pytest_b5_20260831.txt`

- **632 passed, 0 failed, 0 skipped, 0 errors** in **277.98 s**
- No `-k` filter, no xfail/skip masking. The 67 `tests/frontend/` tests
  ran against real Next.js + real backend subprocesses; the real-Groq
  agent tests passed (not rate-limited on this run).
- Includes 16 adversarial payment cases (`tests/adversarial/`), 7 real
  multi-threaded race tests (`tests/payments/test_concurrency.py`), 23
  AgentGuard unit tests, 12 Security-Lab scenario tests.
- **Coverage: not measured** — `requirements.txt` has `pytest` only; no
  `coverage`/`pytest-cov` installed. `pip install coverage && coverage
  run -m pytest tests/ && coverage report` would produce it.

## Environment notes / caveats

- Single dev machine, single Docker Postgres, **no DB connection
  pooling** (`apps/api/db.py`). The HTTP-layer latency (B6 Layers B/C) is
  dominated by per-request `psycopg.connect()` (~30 ms each, 2 per
  `POST /payments/create`). A pooled deployment would cut ~100 ms off
  the HTTP numbers; it would not change the AgentGuard-evaluation or
  concurrency-safety results.
- `Nike Air Run` stock was at 19 (seed: 27) when the benchmarks ran, due
  to earlier full-suite test runs in this environment that decrement and
  restore stock — an interrupted run had left it low. Benchmarks never
  call `mark_order_paid()`, so they do not decrement stock; each script's
  result JSON shows `products_restored_after: []`. Restored to 27 via
  `benchmarks/cleanup.py` after the run.
- Razorpay: the counting fake is used everywhere. A real ALLOW over real
  HTTP (Layer C) is deliberately not measured — it would spend real
  Razorpay Test Mode quota, and the project only wires the fake for
  automated runs.
