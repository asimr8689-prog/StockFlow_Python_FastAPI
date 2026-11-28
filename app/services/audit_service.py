"""Audit trail: who did what to which entity, when, from where.

Audit rows are written in the same transaction as the change they describe, so either
both are committed or neither is. Secrets are stripped before anything is stored.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import client_ip_ctx, request_id_ctx
from app.models.audit import AuditLog
from app.models.user import User

_SENSITIVE_MARKERS = ("password", "token", "secret", "hash")


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [_json_safe(v) for v in value]
    return value


def sanitize(changes: dict[str, Any] | None) -> dict[str, Any] | None:
    if changes is None:
        return None
    cleaned: dict[str, Any] = {}
    for key, value in changes.items():
        if any(marker in key.lower() for marker in _SENSITIVE_MARKERS):
            continue
        cleaned[key] = sanitize(value) if isinstance(value, dict) else _json_safe(value)
    return cleaned


def snapshot(instance: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    return {field: _json_safe(getattr(instance, field)) for field in fields}


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    return {
        key: {"from": before.get(key), "to": after.get(key)}
        for key in after
        if before.get(key) != after.get(key)
    }


def record_audit(
    db: Session,
    *,
    actor: User | None,
    action: str,
    entity_type: str,
    entity_id: Any,
    changes: dict[str, Any] | None = None,
) -> AuditLog:
    entry = AuditLog(
        actor_id=actor.id if actor else None,
        action=action,
        entity_type=entity_type,
        entity_id=None if entity_id is None else str(entity_id),
        changes=sanitize(changes),
        ip_address=client_ip_ctx.get(),
        request_id=request_id_ctx.get(),
    )
    db.add(entry)
    return entry
