"""Cache abstraction with Redis, in-memory and no-op backends.

Design notes
------------
* The cache is an optimisation: every backend error is logged and treated as a miss, so a
  Redis outage degrades performance but never breaks correctness.
* Invalidation uses *namespace versioning*: keys embed a version number per namespace
  (``catalog``, ``inventory``). Bumping the version makes every old key unreachable at
  once, which avoids scanning/deleting keys by pattern.
* Stock levels used by write operations are always read from PostgreSQL under row locks;
  only read-only summaries are cached.
"""

import json
import threading
import time
from typing import Any, Protocol

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

KEY_PREFIX = "stockflow"
CATALOG_NAMESPACE = "catalog"
INVENTORY_NAMESPACE = "inventory"


class CacheBackend(Protocol):
    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str, ttl_seconds: int) -> None: ...
    def delete(self, key: str) -> None: ...
    def incr(self, key: str, ttl_seconds: int) -> int: ...
    def ping(self) -> bool: ...


class NullCache:
    def get(self, key: str) -> str | None:
        return None

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        return None

    def delete(self, key: str) -> None:
        return None

    def incr(self, key: str, ttl_seconds: int) -> int:
        return 0

    def ping(self) -> bool:
        return True


class MemoryCache:
    """Thread-safe, process-local cache. Used in tests and single-process development."""

    def __init__(self) -> None:
        self._data: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def _alive(self, key: str) -> tuple[str, float] | None:
        entry = self._data.get(key)
        if entry is None:
            return None
        if entry[1] < time.monotonic():
            self._data.pop(key, None)
            return None
        return entry

    def get(self, key: str) -> str | None:
        with self._lock:
            entry = self._alive(key)
            return entry[0] if entry else None

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        with self._lock:
            self._data[key] = (value, time.monotonic() + ttl_seconds)

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)

    def incr(self, key: str, ttl_seconds: int) -> int:
        with self._lock:
            entry = self._alive(key)
            if entry is None:
                self._data[key] = ("1", time.monotonic() + ttl_seconds)
                return 1
            value = int(entry[0]) + 1
            self._data[key] = (str(value), entry[1])
            return value

    def ping(self) -> bool:
        return True

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


class RedisCache:
    def __init__(self, url: str) -> None:
        import redis  # imported lazily so the memory backend works without Redis installed

        self._client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
            health_check_interval=30,
        )
        self._errors: tuple[type[Exception], ...] = (redis.RedisError, OSError)

    def get(self, key: str) -> str | None:
        try:
            value = self._client.get(key)
            return None if value is None else str(value)
        except self._errors:
            logger.warning("cache_get_failed", extra={"cache_key": key})
            return None

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        try:
            self._client.set(key, value, ex=ttl_seconds)
        except self._errors:
            logger.warning("cache_set_failed", extra={"cache_key": key})

    def delete(self, key: str) -> None:
        try:
            self._client.delete(key)
        except self._errors:
            logger.warning("cache_delete_failed", extra={"cache_key": key})

    def incr(self, key: str, ttl_seconds: int) -> int:
        try:
            pipe = self._client.pipeline()
            pipe.incr(key)
            pipe.expire(key, ttl_seconds, nx=True)
            count, _ = pipe.execute()
            return int(count)
        except self._errors:
            logger.warning("cache_incr_failed", extra={"cache_key": key})
            return 0  # fail open: an unavailable Redis must not lock users out

    def ping(self) -> bool:
        try:
            return bool(self._client.ping())
        except self._errors:
            return False


_cache: CacheBackend | None = None
_cache_lock = threading.Lock()


def build_cache() -> CacheBackend:
    settings = get_settings()
    if settings.cache_backend == "redis":
        return RedisCache(settings.redis_url)
    if settings.cache_backend == "memory":
        return MemoryCache()
    return NullCache()


def get_cache() -> CacheBackend:
    global _cache
    if _cache is None:
        with _cache_lock:
            if _cache is None:
                _cache = build_cache()
    return _cache


def set_cache(backend: CacheBackend | None) -> None:
    """Replace the process-wide backend (used by tests)."""
    global _cache
    _cache = backend


# --- Namespaced JSON helpers ------------------------------------------------------------


def _version_key(namespace: str) -> str:
    return f"{KEY_PREFIX}:ns:{namespace}:version"


def namespace_version(namespace: str) -> str:
    return get_cache().get(_version_key(namespace)) or "0"


def bump_namespace(namespace: str) -> None:
    """Invalidate every key in a namespace by moving to a new version."""
    get_cache().incr(_version_key(namespace), ttl_seconds=30 * 24 * 3600)


def build_key(namespaces: tuple[str, ...], suffix: str) -> str:
    versions = ":".join(f"{ns}{namespace_version(ns)}" for ns in namespaces)
    return f"{KEY_PREFIX}:{versions}:{suffix}"


def cache_get_json(key: str) -> Any | None:
    raw = get_cache().get(key)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def cache_set_json(key: str, value: Any, ttl_seconds: int | None = None) -> None:
    ttl = ttl_seconds or get_settings().cache_ttl_seconds
    get_cache().set(key, json.dumps(value, default=str), ttl)
