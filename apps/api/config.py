"""Environment configuration.

Loaded once via pydantic-settings. Nothing here is required for the health
endpoint to respond — Day 1 explicitly must not require Razorpay credentials
(or even a reachable database) just to start the process. Fields that later
phases depend on are Optional here; the code path that actually needs them
(services/payments, apps/api/db.py) is responsible for failing loudly if it's
missing at the point of use, not at import time.
"""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str | None = None

    # Never logged, never passed to the AI agent or the frontend — see
    # docs/security.md §3. Only services/payments (Day 8+) and
    # scripts/spike_razorpay.py (Day 1, standalone) may read these.
    # services/agent (the LLM-driven code) must never import this Settings
    # field, and there is no code path from services/agent to Razorpay.
    razorpay_key_id: str | None = None
    razorpay_key_secret: str | None = None
    razorpay_webhook_secret: str | None = None

    # Read only by services/agent/llm.py. A separate credential from the
    # Razorpay keys above -- the LLM has no financial authority and no path
    # to Razorpay, so there is no reason these two credential sets ever need
    # to be visible to the same module. Groq (GroqCloud, groq.com), not
    # xAI's Grok -- a different provider entirely; see
    # services/agent/llm.py's module docstring for the provider history
    # (Anthropic -> Gemini -> Groq).
    groq_api_key: str | None = None
    groq_model: str = "openai/gpt-oss-120b"

    # Day 11: the merchant dashboard's only credential. Deliberately not a
    # second authentication *system* -- same bearer-token mechanics as
    # sessions.session_token_hash (apps/api/auth.py), just a second
    # principal (the merchant, not a customer) compared against a single
    # static shared secret rather than a per-row DB lookup, since this MVP
    # has exactly one merchant and no merchant login/signup flow at all
    # (docs/security.md section 2 only ever specifies customer/session and
    # Razorpay-webhook auth). Read only by apps/api/auth.py's
    # require_merchant. Never logged, never returned to the frontend, never
    # passed to the AI agent -- same isolation discipline as the Razorpay
    # keys above.
    dashboard_token: str | None = None

    # Machine-facing commerce API (apps/api/routes/commerce.py). A distinct
    # credential from dashboard_token above -- proves "this caller is a
    # registered machine client of the commerce API", a different claim
    # from "this caller is the merchant" (dashboard_token) or "this caller
    # owns this cart" (a session token). Read only by apps/api/auth.py's
    # require_machine_client. Same isolation discipline as every other
    # secret in this file: never logged, never returned to a response body,
    # never passed to the AI agent.
    machine_api_token: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
