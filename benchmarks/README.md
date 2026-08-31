# AgentGuard benchmarks

Reproducible performance / safety benchmarks for the AgentGuard Commerce
authorization path. Every script exercises the **real** application code
against the **real** local Postgres. The only test double is the Razorpay
`create_order` network call, replaced with an in-memory counting fake —
exactly the seam `services/payments/service.py::create_payment()` already
exposes (`create_order=` parameter) and that this repo's own test suite
and its Security Lab already use. No decision is ever fabricated.

These scripts **do not modify application code**. They create their own
throwaway sessions/carts (customer name tagged `BENCH:`) and delete every
row they create in a `finally` block; any `products` row they mutate
(the inventory / price-drift scenarios) is restored in a `finally` block.

## Prerequisites

Same as the app:

- `docker start agentguard-postgres` (Postgres on `localhost:5433`)
- the project virtualenv (`.venv`) with `requirements.txt` installed
- Benchmark 6 Layer C additionally needs a uvicorn on `127.0.0.1:8000`
  (`./.venv/Scripts/python -m uvicorn apps.api.main:app --port 8000`);
  it is skipped automatically if nothing is listening there.

Run everything with `PYTHONPATH=.` from the repo root.

## Scripts

| Script | Benchmark | What it measures |
|---|---|---|
| `bench_security_scenarios.py [runs]` | B1 + B2 | the 6 `services/security_lab/service.py` scenarios, N times each: real ALLOW/BLOCK decision, Razorpay call count, orders created, latency; detection rate + payment-safety invariant |
| `bench_agentguard_latency.py [n]` | B3 | `agentguard.evaluate()` **direct in-process call** latency — fresh ALLOW, fresh BLOCK, and cached (AD-07) populations, setup excluded |
| `bench_concurrency.py [iters]` | B4 | N threads × N connections calling `create_payment()` on one shared confirmed cart, at N = 2/5/10/25/50; checks the no-duplicate-payment invariant |
| `bench_e2e_latency.py [n]` | B6 | payment authorization latency at 3 layers: (A) `create_payment()` direct, (B) `POST /payments/create` in-process ASGI, (C) `POST /payments/create` real HTTP to `:8000` (BLOCK path only) |
| `run_all.py [--quick]` | — | runs B1–B4/B6 back-to-back, writes a manifest |
| `cleanup.py` | — | manual cleanup of `BENCH:` rows + restore product stock/price to seed values |

Benchmark 5 (regression suite) is just the existing pytest suite:

```
PYTHONPATH=. ./.venv/Scripts/python -m pytest tests/ -q | tee benchmarks/results/pytest_<stamp>.txt
```

There is no coverage tooling in the repo or venv (`requirements.txt` has
`pytest` only), so line/branch coverage is **not measured**. To add it:
`pip install coverage && coverage run -m pytest tests/ && coverage report`.

## Results

Raw JSON (every individual run/sample) is written to `benchmarks/results/`
with a UTC timestamp in the filename. `RESULTS.md` in that folder is the
human summary of the run the resume metrics are drawn from.

## Exact commands used for the reported numbers

```
docker start agentguard-postgres
./.venv/Scripts/python -m uvicorn apps.api.main:app --port 8000   # for B6 layer C

PYTHONPATH=. ./.venv/Scripts/python -m benchmarks.bench_security_scenarios 50
PYTHONPATH=. ./.venv/Scripts/python -m benchmarks.bench_agentguard_latency 500
PYTHONPATH=. ./.venv/Scripts/python -m benchmarks.bench_concurrency 12
PYTHONPATH=. ./.venv/Scripts/python -m benchmarks.bench_e2e_latency 250
PYTHONPATH=. ./.venv/Scripts/python -m pytest tests/ -q
PYTHONPATH=. ./.venv/Scripts/python -m benchmarks.cleanup
```
