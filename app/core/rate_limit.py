"""Fixed-window rate limiting backed by the cache (Redis in production).

Applied to authentication endpoints to slow down credential stuffing and brute force.
If Redis is unavailable the limiter fails open (logged) rather than locking users out.
"""

import time
from collections.abc import Callable

from fastapi import Request

from app.core.cache import KEY_PREFIX, get_cache
from app.core.config import get_settings
from app.core.exceptions import RateLimitExceededError


def rate_limit(scope: str) -> Callable[[Request], None]:
    def dependency(request: Request) -> None:
        settings = get_settings()
        if not settings.rate_limit_enabled:
            return
        limit = settings.auth_rate_limit_requests
        window = settings.auth_rate_limit_window_seconds
        client_ip = request.client.host if request.client else "unknown"
        now = int(time.time())
        bucket = now // window
        key = f"{KEY_PREFIX}:ratelimit:{scope}:{client_ip}:{bucket}"
        count = get_cache().incr(key, ttl_seconds=window)
        if count > limit:
            retry_after = max(1, (bucket + 1) * window - now)
            raise RateLimitExceededError(retry_after=retry_after)

    return dependency
