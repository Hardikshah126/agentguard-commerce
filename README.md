# AgentGuard Commerce

AI can sell. AI cannot authorize itself.

A small online shoe store where an AI assistant helps you shop and can ask to charge your card, but a separate, non-AI check decides whether that charge is allowed. If the check fails, no money moves and no order is created.

Built for a buildathon. This is a working demo, not a production system. See the "What is real and what is a demo" section below.

## The problem it addresses

AI shopping agents are starting to place real orders and make real payments. That creates a few risks:

- A confused or manipulated agent asks to charge the wrong amount.
- The agent makes up a price that is not the real one.
- The agent retries and charges twice.
- The agent spends more than the customer actually agreed to.

AgentGuard puts a deterministic check between the agent saying "charge this" and the payment actually happening. The agent can request a payment. It cannot approve or run one.

## How the check works

Every payment request goes through one function, `create_payment()`. Before any charge, `AgentGuard.evaluate()` runs six checks. It never calls an AI model and never makes a network call. It is a plain function of the database state and the request.

| Check | What it confirms |
| --- | --- |
| Agent permission | The agent tied to this session is active |
| Customer consent | An unexpired confirmation exists for this exact cart and cart version, owned by this session |
| Cart integrity | The live recomputed total still matches the confirmed amount, and the amount the agent asked for matches that total |
| Inventory | Every item in the cart is still in stock |
| Transaction limit | The real total is within the merchant's allowed amount for an autonomous purchase |
| Idempotency | This is a new attempt, not a duplicate, decided by a unique database constraint |

If all six pass, the result is ALLOW: the code calls Razorpay and writes an order row. The amount charged is always the amount AgentGuard recomputed from live product prices, never the amount the agent sent.

If any check fails, the result is BLOCK: the cart is released, nothing is written, Razorpay is not called.

## Architecture

```mermaid
flowchart TB
    subgraph people [People and agents]
        CUST[Customer in a web browser]
        MERCH[Merchant in a web browser]
        EXT[External AI agent<br/>Claude Desktop or similar]
    end

    subgraph front [Frontend - Next.js]
        SHOP[Storefront and chat]
        DASH[Merchant dashboard<br/>and Security Lab]
    end

    subgraph mcpbox [MCP server - runs over stdio]
        MCP[7 tools, thin wrapper<br/>over the Commerce API]
    end

    subgraph back [Backend - one FastAPI process]
        AGENT[AI shopping agent<br/>orchestrator]
        CORE[Catalog, Cart, Checkout services]
        COMM[Commerce API<br/>machine clients, token gated]
        REPORT[Dashboard API<br/>read only]
        PAY[Payments service<br/>the one door for charges]
        GUARD[[AgentGuard<br/>6 deterministic checks<br/>no AI, no network]]
        RZPC[Razorpay client<br/>holds the secret key]
    end

    GROQ[Groq API<br/>language model]
    DB[(PostgreSQL)]
    RAZOR[Razorpay Test Mode]

    CUST --> SHOP
    MERCH --> DASH
    EXT --> MCP

    SHOP --> AGENT
    SHOP --> CORE
    SHOP -- Pay Now --> PAY
    DASH --> REPORT
    MCP --> COMM

    AGENT --> GROQ
    AGENT --> CORE
    AGENT -- request_payment --> PAY
    COMM --> CORE
    COMM --> PAY

    PAY --> GUARD
    GUARD -- ALLOW only --> RZPC
    RZPC --> RAZOR

    CORE --- DB
    GUARD --- DB
    PAY --- DB
    REPORT --- DB
```

Notes:

- The AI agent, AgentGuard, and the Razorpay client are modules inside one backend process, not separate servers.
- The agent code has no import path to the Razorpay client. The only way to a charge is `create_payment()`, which always calls AgentGuard first.
- The external AI path (MCP) reaches the same `create_payment()` through the Commerce API. It gets the same checks for the same reason.

### Payment request flow

```mermaid
flowchart TD
    A[Agent or customer requests payment] --> B[Resolve session and the session's active cart]
    B --> C[Pre-flight checkout gate<br/>ownership, cart valid, stock, confirmation valid]
    C -->|fails| R1[Reject, no charge, no order]
    C -->|passes| D[Lock the cart<br/>conditional update, one winner]
    D --> E[AgentGuard.evaluate<br/>run all 6 checks]
    E -->|BLOCK| R2[Release cart<br/>no Razorpay call, no order row]
    E -->|ALLOW| F[Create Razorpay order<br/>using the recomputed amount]
    F --> G[Write order row as PENDING_PAYMENT]
    G --> H[Customer completes payment in Razorpay]
    H --> I[Verify signature server side, then mark the order PAID]
```

## Tech stack

- Backend: Python 3.11, FastAPI, one uvicorn process
- Frontend: Next.js 16, React 19, Tailwind CSS 4
- Database: PostgreSQL 16, run locally in Docker. Plain numbered SQL migration files, no ORM.
- Payments: Razorpay Test Mode
- AI model: Groq, called through a small provider interface in `services/agent/llm.py` so the provider can be swapped by writing one class
- External AI access: an MCP server (`apps/mcp/server.py`) that exposes the Commerce API as tools over stdio

## Project structure

```
apps/api/        FastAPI backend entry point and HTTP routes
apps/web/        Next.js frontend (storefront, chat, merchant dashboard)
apps/mcp/        MCP server and client, a thin adapter over the Commerce API
services/        Backend logic as in-process modules:
                 catalog, cart, checkout, agentguard, payments, agent,
                 session, security_lab, analytics, commerce
database/        SQL migrations and seed scripts
tests/           Test suite (632 tests)
docs/            Architecture, security, data model, payment flow, decisions
scripts/         Throwaway diagnostics, not part of the app
```

## Running it locally

You need Python 3.11 or newer, Node.js 20 or newer, and Docker.

### 1. Backend

```bash
# create the virtualenv and install Python dependencies
python -m venv .venv
./.venv/Scripts/pip install -r requirements.txt      # Windows
# .venv/bin/pip install -r requirements.txt           # macOS or Linux

# start a local Postgres container on port 5433
docker run -d --name agentguard-postgres \
  -e POSTGRES_USER=agentguard \
  -e POSTGRES_PASSWORD=agentguard_dev_password \
  -e POSTGRES_DB=agentguard \
  -p 5433:5432 postgres:16-alpine

# environment
cp .env.example .env
# set DATABASE_URL to the container above, for example:
# postgresql://agentguard:agentguard_dev_password@localhost:5433/agentguard

# run migrations and seed the catalog
./.venv/Scripts/python database/migrations/run_migrations.py
./.venv/Scripts/python database/seed/seed_day1.py
./.venv/Scripts/python database/seed/seed_day11_5_catalog_expansion.py

# start the API on port 8000
./.venv/Scripts/python -m uvicorn apps.api.main:app --reload
# check: http://127.0.0.1:8000/health  ->  {"status": "ok"}
```

### 2. Frontend

```bash
cd apps/web
npm install

# the dashboard pages fetch on the server side and need their own env file
echo "DASHBOARD_TOKEN=<same value as in the root .env>" >> .env.local
echo "API_BASE_URL=http://127.0.0.1:8000" >> .env.local

npm run dev
# open the URL it prints, using localhost (not 127.0.0.1)
```

### 3. Optional keys

- `GROQ_API_KEY` from console.groq.com. Without it the store still loads and the catalog works, but the chat assistant returns an error instead of a reply.
- `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` from the Razorpay dashboard in Test Mode. Without them the AgentGuard decision still runs and shows on screen, but an ALLOW cannot open the real Razorpay checkout.
- `DASHBOARD_TOKEN` and `MACHINE_API_TOKEN` are two separate shared secrets. Generate each with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

## Tests

```bash
./.venv/Scripts/python -m pytest tests/ -q
```

The Postgres container must be running. 632 tests. This includes an adversarial suite (16 cases such as amount manipulation, transaction limit bypass, expired confirmation, duplicate payment) and multi-threaded race condition tests that run real concurrent payment attempts against the database.

## What was tested and measured

Reproducible benchmark scripts live in `benchmarks/`. From one local run:

- 6 security scenarios, 50 runs each (300 runs total): every decision was correct. Every blocked attack resulted in zero payment gateway calls and zero orders.
- AgentGuard evaluation latency, 1000 runs: median 15.5 ms, 95th percentile 24.8 ms (direct in-process call, real database).
- 1104 concurrent payment requests against a single cart, at 2 to 50 requests at once: zero duplicate orders, zero unsafe outcomes. Exactly one order and one gateway call every time.
- Full test suite: 632 passing.

Run them with the commands in `benchmarks/README.md`.

## What is real and what is a demo

Real in this project:

- The AI agent cannot reach a payment provider directly. Money moves only through one function that always runs the checks first.
- The six checks are deterministic and run on every payment request, including requests from an external AI over MCP.
- Duplicate payments and concurrent payment attempts are handled with a database lock and a unique constraint, and this is tested with real threads.
- The amount charged is always recomputed from live prices, never taken from the request.

Demo only, not production:

- One merchant, one Postgres, no connection pooling. HTTP request latency is dominated by opening a new database connection per request.
- Razorpay Test Mode only.
- "Customer consent" is a click on a Confirm button in the UI. There is no signed mandate, no spending cap over a time window, and no autonomous agent budget.
- The guard runs in the same process as the app. Any future code path that skips `create_payment()` would skip the guard. The code is written to make that hard, but it is a structural limit.

## Docs

- `docs/architecture.md` and `docs/architecture-decisions.md` explain the design and why each decision was made
- `docs/payment-flow.md` covers the payment and verification steps in detail
- `docs/security.md` covers the threat model and the handling of secrets
- `docs/data-model.md` covers the database tables

A few things to check before you commit it:

- Confirm the two extra seed scripts are still the right ones to run (I listed seed_day1.py and seed_day11_5_catalog_expansion.py).
- The benchmarks/ numbers are from the run earlier in this session. If you rerun on another machine they will differ, so keep the "from one local run" wording.
- If your repo has a license, add a short License section at the end.
