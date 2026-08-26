# AgentGuard Commerce

> AI can sell. AI cannot authorize itself.

Buildathon project. See `docs/` for the full architecture — start with
`docs/architecture.md` and `docs/architecture-decisions.md` if you're new to
the repo. This README only covers local setup.

**Status: Day 3 (AI shopping) complete.** Catalog search, product lookup,
and a conversational shopping agent (`POST /agent/chat`, using
search_products/get_product/recommend_products tools only) exist. No cart,
checkout, AgentGuard, or payment logic yet — see `docs/implementation-plan.md`
for what's next.

## Prerequisites

- Python 3.11+
- Node.js 20+
- Docker (for local Postgres)

## Setup

```bash
# 1. Python deps (one shared virtualenv/requirements.txt for apps/api,
#    database/, and scripts/ — see requirements.txt for why)
python -m venv .venv
./.venv/Scripts/pip install -r requirements.txt      # Windows
# .venv/bin/pip install -r requirements.txt           # macOS/Linux

# 2. Local Postgres (dedicated container for this project, port 5433 so it
#    doesn't collide with any other project's Postgres on the default 5432)
docker run -d \
  --name agentguard-postgres \
  -e POSTGRES_USER=agentguard \
  -e POSTGRES_PASSWORD=agentguard_dev_password \
  -e POSTGRES_DB=agentguard \
  -p 5433:5432 \
  -v agentguard_pgdata:/var/lib/postgresql/data \
  postgres:16-alpine

# 3. Environment
cp .env.example .env
# DATABASE_URL in .env.example already points at the container above.
# Leave RAZORPAY_* blank until you have Test Mode credentials (see below).

# 4. Migrate + seed
./.venv/Scripts/python database/migrations/run_migrations.py
./.venv/Scripts/python database/seed/seed_day1.py

# 5. Run the API
./.venv/Scripts/python -m uvicorn apps.api.main:app --reload
# GET http://127.0.0.1:8000/health -> {"status": "ok"}

# 6. Frontend
cd apps/web
npm install
npm run dev
# http://127.0.0.1:3000
```

## Tests

```bash
./.venv/Scripts/python -m pytest tests/ -v
```

Requires the Postgres container from step 2 to be running (the database
tests connect to it directly). 73 tests as of Day 3 (72 run without any LLM
or Razorpay credentials; one real end-to-end agent test skips gracefully
without `GEMINI_API_KEY` rather than faking success — see
`tests/api/test_agent_chat.py`).

## AI shopping agent

The LLM provider is Google Gemini, via the official `google-genai` SDK,
behind the `LLMProvider` interface in `services/agent/llm.py` (see
`docs/architecture-decisions.md` for why the provider is abstracted at all —
swapping it, which this project has already done once, from Anthropic to
Gemini, should only ever mean writing one new class in that file).

`POST /agent/chat` needs a real Gemini API key to do anything beyond
returning a 503:

1. Get a key from https://aistudio.google.com/apikey (Google AI Studio).
2. Put it in `.env` as `GEMINI_API_KEY`.
3. Restart the API. Try: `curl -X POST http://127.0.0.1:8000/agent/chat -H "Content-Type: application/json" -d '{"message": "I need running shoes under Rs 5,000 for daily training. I dont want black."}'`

Without a key, the chat UI on the frontend still renders correctly and
surfaces the resulting 503 as an inline error -- it does not crash or fake
a response. See `docs/architecture-decisions.md` and the Day 3 report for
what was verified with a fake LLM provider vs. what still needs a real key.

## Razorpay Test Mode

Not yet configured in this environment. To enable:

1. Sign up / log in at https://dashboard.razorpay.com/, switch to **Test
   Mode**, and generate a Test Key under Settings > API Keys.
2. Put the Key Id and Key Secret in `.env` (`RAZORPAY_KEY_ID`,
   `RAZORPAY_KEY_SECRET`).
3. Run `./.venv/Scripts/python scripts/spike_razorpay.py` — a throwaway
   diagnostic (not part of the app) that verifies auth, creates one Test
   Mode order, and writes a checkout page to complete a test payment in a
   browser. See the script's docstring for exactly what it does and why a
   browser step is unavoidable even in Test Mode.
4. For webhook delivery: `./.venv/Scripts/python scripts/webhook_listener.py`
   starts a local listener on port 8001, but Razorpay can't reach
   `localhost` directly — you'll need a tunnel (e.g. `ngrok http 8001`,
   after installing ngrok and running `ngrok config add-authtoken <token>`
   once) and to paste the resulting public URL into the Razorpay dashboard's
   Webhooks settings (Test Mode). Neither ngrok nor a Razorpay account is
   configured in this environment yet — see the Day 1 report for exact
   next steps.

## Project structure

```
apps/api/        FastAPI backend (single process — see docs/architecture.md)
apps/web/         Next.js frontend
services/*/       In-process backend modules (catalog, cart, checkout,
                   agentguard, payments, agent). AgentGuard is explicitly
                   NOT a separate service — see docs/architecture-decisions.md AD-01.
database/          Migrations (plain numbered .sql, see run_migrations.py
                   for why not Alembic) and seed scripts
tests/             pytest suite
scripts/           Throwaway diagnostics — not part of the application
docs/              Architecture, security, data model, payment flow,
                   implementation plan, and the decisions behind them
```
