"""Idempotency keys for sensitive POST requests (stock transfers, purchase receipts).

A client sends ``Idempotency-Key: <uuid>``. The key row is inserted in the *same*
transaction as the business operation:

* first request: key inserted, operation runs, response stored, everything commits together;
* retry after success: the stored response is replayed and nothing is executed again;
* concurrent duplicate: the second INSERT waits on the unique index until the first
  transaction finishes, then sees the stored response;
* first request failed: its transaction (including the key) rolled back, so a retry runs.
"""

import hashlib
import json
from typing import Any

from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.exceptions import AppError, ConflictError
from app.models.audit import IdempotencyKey

MAX_KEY_LENGTH = 255


class IdempotencyKeyInvalidError(AppError):
    status_code = 400
    code = "invalid_idempotency_key"


def _request_hash(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


class IdempotencyService:
    def __init__(self, db: Session, user_id: int, key: str | None, endpoint: str) -> None:
        self.db = db
        self.user_id = user_id
        self.key = key.strip() if key else None
        self.endpoint = endpoint
        if self.key is not None and not (1 <= len(self.key) <= MAX_KEY_LENGTH):
            raise IdempotencyKeyInvalidError("Idempotency-Key must be 1-255 characters.")

    def start(self, payload: Any) -> JSONResponse | None:
        """Return a replay response if this key was already processed, else ``None``."""
        if self.key is None:
            return None
        request_hash = _request_hash(payload)
        inserted = self.db.execute(
            pg_insert(IdempotencyKey)
            .values(
                user_id=self.user_id,
                key=self.key,
                endpoint=self.endpoint,
                request_hash=request_hash,
            )
            .on_conflict_do_nothing(constraint="uq_idempotency_keys_user_key")
            .returning(IdempotencyKey.id)
        ).scalar_one_or_none()
        if inserted is not None:
            return None

        existing = self.db.scalars(
            select(IdempotencyKey).where(
                IdempotencyKey.user_id == self.user_id, IdempotencyKey.key == self.key
            )
        ).one()
        if existing.endpoint != self.endpoint or existing.request_hash != request_hash:
            raise ConflictError("This Idempotency-Key was already used for a different request.")
        if existing.status_code is None:  # pragma: no cover - only visible mid-transaction
            raise ConflictError("A request with this Idempotency-Key is still being processed.")
        return JSONResponse(
            status_code=existing.status_code,
            content=existing.response_body,
            headers={"Idempotent-Replayed": "true"},
        )

    def finish(self, status_code: int, body: Any) -> None:
        if self.key is None:
            return
        record = self.db.scalars(
            select(IdempotencyKey).where(
                IdempotencyKey.user_id == self.user_id, IdempotencyKey.key == self.key
            )
        ).one()
        record.status_code = status_code
        record.response_body = body
        self.db.flush()
