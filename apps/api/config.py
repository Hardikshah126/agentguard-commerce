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
    razorpay_key_id: str | None = None
    razorpay_key_secret: str | None = None
    razorpay_webhook_secret: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
