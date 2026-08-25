from fastapi.testclient import TestClient

from apps.api.config import Settings
from apps.api.main import app


def test_health_returns_200_ok():
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_settings_do_not_require_database_or_razorpay_configured():
    """Day 1 requirement: the API must be constructible without Razorpay
    credentials or a database configured at all. `_env_file=None` skips
    reading the local .env so this test reflects a genuinely empty
    environment, not this machine's dev .env file."""
    settings = Settings(_env_file=None)
    assert settings.database_url is None
    assert settings.razorpay_key_id is None
    assert settings.razorpay_key_secret is None
    assert settings.razorpay_webhook_secret is None
