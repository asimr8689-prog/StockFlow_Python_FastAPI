"""Background jobs run after the HTTP response has been sent (FastAPI ``BackgroundTasks``).

Why not Celery/RQ? These jobs are non-critical, short and idempotent (a missed low-stock
alert is re-evaluated on the next stock movement), so an in-process background task avoids
operating a separate worker fleet. The ``Notifier`` protocol is the seam where an e-mail,
Slack or webhook sender — or a durable queue — can be plugged in later. Today alerts are
emitted as structured log events.
"""

from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import func, select

from app.core.cache import KEY_PREFIX, get_cache
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import SessionLocal
from app.models.catalog import Product
from app.models.inventory import InventoryBalance

logger = get_logger("stockflow.notifications")


class Notifier(Protocol):
    def send(self, event: str, payload: dict[str, Any]) -> None: ...


class LogNotifier:
    def send(self, event: str, payload: dict[str, Any]) -> None:
        logger.warning(event, extra={"event": event, "payload": payload})


_notifier: Notifier = LogNotifier()


def set_notifier(notifier: Notifier) -> None:
    global _notifier
    _notifier = notifier


def get_notifier() -> Notifier:
    return _notifier


def check_low_stock(product_ids: list[int]) -> list[int]:
    """Emit a ``low_stock_alert`` for each product at or below its reorder level.

    Returns the ids that triggered an alert (useful for tests). Alerts are de-duplicated
    per product for ``LOW_STOCK_ALERT_COOLDOWN_SECONDS``.
    """
    if not product_ids:
        return []
    alerted: list[int] = []
    cooldown = get_settings().low_stock_alert_cooldown_seconds
    with SessionLocal() as db:
        totals = func.coalesce(func.sum(InventoryBalance.quantity), 0)
        rows = db.execute(
            select(Product.id, Product.sku, Product.name, Product.reorder_level, totals)
            .select_from(Product)
            .outerjoin(InventoryBalance, InventoryBalance.product_id == Product.id)
            .where(Product.id.in_(product_ids), Product.is_active.is_(True))
            .group_by(Product.id)
            .having(totals <= Product.reorder_level)
        ).all()
    cache = get_cache()
    for product_id, sku, name, reorder_level, quantity in rows:
        key = f"{KEY_PREFIX}:low-stock-alerted:{product_id}"
        if cooldown and cache.get(key):
            continue
        get_notifier().send(
            "low_stock_alert",
            {
                "product_id": product_id,
                "sku": sku,
                "name": name,
                "quantity": int(quantity),
                "reorder_level": reorder_level,
                "detected_at": datetime.now(UTC).isoformat(),
            },
        )
        if cooldown:
            cache.set(key, "1", cooldown)
        alerted.append(product_id)
    return alerted


def publish_purchase_order_event(event: str, payload: dict[str, Any]) -> None:
    get_notifier().send(f"purchase_order.{event}", payload)
