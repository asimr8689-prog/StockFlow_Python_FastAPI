"""Root test configuration: force safe settings *before* the application is imported.

Unit tests (tests/unit) need no services. Integration tests (tests/integration) need
PostgreSQL; see tests/integration/conftest.py.
"""

import os

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://stockflow:stockflow@localhost:5432/stockflow_test",
)
os.environ["DATABASE_URL"] = TEST_DATABASE_URL  # never touch the development database
os.environ["ENVIRONMENT"] = "test"
os.environ["JWT_SECRET_KEY"] = "test-only-jwt-secret-key-with-more-than-32-characters"
os.environ["CACHE_BACKEND"] = "memory"
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["ALLOW_PUBLIC_REGISTRATION"] = "true"
os.environ["ARGON2_TIME_COST"] = "1"
os.environ["ARGON2_MEMORY_COST_KIB"] = "1024"
os.environ["ARGON2_PARALLELISM"] = "1"
os.environ["LOW_STOCK_ALERT_COOLDOWN_SECONDS"] = "0"
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["CORS_ORIGINS"] = "http://localhost:3000"

import pytest  # noqa: E402

from app.core.cache import MemoryCache, set_cache  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_cache() -> None:
    set_cache(MemoryCache())
