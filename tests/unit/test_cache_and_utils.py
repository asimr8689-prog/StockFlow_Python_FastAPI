from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from app.core.cache import (
    CATALOG_NAMESPACE,
    MemoryCache,
    build_key,
    bump_namespace,
    cache_get_json,
    cache_set_json,
)
from app.core.exceptions import AppError
from app.models import Product
from app.services.audit_service import diff, sanitize
from app.utils.pagination import (
    InvalidSortError,
    apply_sort,
    date_range_bounds,
    like_pattern,
)


def test_memory_cache_set_get_delete_and_incr() -> None:
    cache = MemoryCache()
    cache.set("k", "v", 60)
    assert cache.get("k") == "v"
    cache.delete("k")
    assert cache.get("k") is None
    assert cache.incr("counter", 60) == 1
    assert cache.incr("counter", 60) == 2


def test_memory_cache_expiry() -> None:
    cache = MemoryCache()
    cache.set("k", "v", ttl_seconds=-1)
    assert cache.get("k") is None


def test_namespace_bump_invalidates_existing_keys() -> None:
    key_before = build_key((CATALOG_NAMESPACE,), "products:detail:1")
    cache_set_json(key_before, {"id": 1})
    assert cache_get_json(key_before) == {"id": 1}

    bump_namespace(CATALOG_NAMESPACE)
    key_after = build_key((CATALOG_NAMESPACE,), "products:detail:1")
    assert key_after != key_before
    assert cache_get_json(key_after) is None


def test_like_pattern_escapes_wildcards() -> None:
    assert like_pattern("50%_off") == "%50\\%\\_off%"


def test_date_range_is_inclusive_of_end_day() -> None:
    start, end = date_range_bounds(date(2026, 1, 1), date(2026, 1, 31))
    assert start == datetime(2026, 1, 1, tzinfo=UTC)
    assert end == datetime(2026, 2, 1, tzinfo=UTC)


def test_date_range_rejects_reversed_dates() -> None:
    with pytest.raises(AppError):
        date_range_bounds(date(2026, 2, 1), date(2026, 1, 1))


def test_sort_whitelist() -> None:
    allowed = {"name": Product.name, "sku": Product.sku}
    stmt = apply_sort(select(Product), "-name,sku", allowed, "name", Product.id)
    compiled = str(stmt)
    assert "ORDER BY products.name DESC, products.sku ASC, products.id" in compiled
    with pytest.raises(InvalidSortError):
        apply_sort(select(Product), "hashed_password", allowed, "name", Product.id)


def test_audit_sanitize_drops_secrets() -> None:
    cleaned = sanitize(
        {"email": "a@b.c", "password": "x", "hashed_password": "y", "refresh_token": "z"}
    )
    assert cleaned == {"email": "a@b.c"}


def test_audit_diff_only_reports_changes() -> None:
    assert diff({"a": 1, "b": 2}, {"a": 1, "b": 3}) == {"b": {"from": 2, "to": 3}}
