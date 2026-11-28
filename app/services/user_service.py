"""User administration (admin only): create users, assign roles and warehouses, activate or
deactivate accounts."""

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.core.security import hash_password
from app.models.enums import UserRole
from app.models.user import User
from app.models.warehouse import Warehouse
from app.repositories.base import get_or_404
from app.schemas.user import UserCreate, UserUpdate
from app.services.audit_service import record_audit
from app.services.auth_service import AuthService
from app.utils.pagination import like_pattern


class UserService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def _load_warehouses(self, warehouse_ids: list[int]) -> list[Warehouse]:
        unique_ids = sorted(set(warehouse_ids))
        if not unique_ids:
            return []
        warehouses = list(
            self.db.scalars(select(Warehouse).where(Warehouse.id.in_(unique_ids))).all()
        )
        missing = set(unique_ids) - {w.id for w in warehouses}
        if missing:
            raise NotFoundError(f"Warehouse(s) not found: {sorted(missing)}")
        return warehouses

    def create(self, actor: User, data: UserCreate) -> User:
        if self.db.scalar(select(User.id).where(User.email == data.email)) is not None:
            raise ConflictError("An account with this email already exists.")
        user = User(
            email=data.email,
            full_name=data.full_name,
            hashed_password=hash_password(data.password),
            role=data.role,
            is_active=True,
        )
        user.warehouses = self._load_warehouses(data.warehouse_ids)
        self.db.add(user)
        self.db.flush()
        record_audit(
            self.db,
            actor=actor,
            action="user.created",
            entity_type="user",
            entity_id=user.id,
            changes={
                "email": user.email,
                "role": user.role,
                "warehouse_ids": user.warehouse_ids,
            },
        )
        return user

    def list_statement(
        self, *, q: str | None, role: UserRole | None, is_active: bool | None
    ) -> Select[tuple[User]]:
        stmt = select(User)
        if q:
            pattern = like_pattern(q)
            stmt = stmt.where(
                or_(
                    User.email.ilike(pattern, escape="\\"),
                    User.full_name.ilike(pattern, escape="\\"),
                )
            )
        if role is not None:
            stmt = stmt.where(User.role == role)
        if is_active is not None:
            stmt = stmt.where(User.is_active.is_(is_active))
        return stmt

    def get(self, user_id: int) -> User:
        return get_or_404(self.db, User, user_id, "User")

    def _active_admin_count(self) -> int:
        return int(
            self.db.scalar(
                select(func.count())
                .select_from(User)
                .where(User.role == UserRole.ADMIN, User.is_active.is_(True))
            )
            or 0
        )

    def update(self, actor: User, user_id: int, data: UserUpdate) -> User:
        user = self.get(user_id)
        changes: dict[str, object] = {}
        revoke = False

        if data.full_name is not None and data.full_name != user.full_name:
            changes["full_name"] = {"from": user.full_name, "to": data.full_name}
            user.full_name = data.full_name

        if data.role is not None and data.role != user.role:
            if user.id == actor.id:
                raise BusinessRuleError("Administrators cannot change their own role.")
            if user.role == UserRole.ADMIN and self._active_admin_count() <= 1:
                raise BusinessRuleError("The last active administrator cannot be demoted.")
            changes["role"] = {"from": user.role, "to": data.role}
            user.role = data.role
            revoke = True

        if data.is_active is not None and data.is_active != user.is_active:
            if user.id == actor.id and not data.is_active:
                raise BusinessRuleError("Administrators cannot deactivate their own account.")
            if (
                not data.is_active
                and user.role == UserRole.ADMIN
                and self._active_admin_count() <= 1
            ):
                raise BusinessRuleError("The last active administrator cannot be deactivated.")
            changes["is_active"] = {"from": user.is_active, "to": data.is_active}
            user.is_active = data.is_active
            revoke = revoke or not data.is_active

        if revoke:
            # Old tokens embed the old role / active state: force a fresh login.
            user.token_version += 1
            AuthService(self.db).revoke_all_sessions(user.id)

        if changes:
            action = "user.role_changed" if "role" in changes else "user.updated"
            record_audit(
                self.db,
                actor=actor,
                action=action,
                entity_type="user",
                entity_id=user.id,
                changes=changes,
            )
        self.db.flush()
        return user

    def set_warehouses(self, actor: User, user_id: int, warehouse_ids: list[int]) -> User:
        user = self.get(user_id)
        before = user.warehouse_ids
        user.warehouses = self._load_warehouses(warehouse_ids)
        self.db.flush()
        record_audit(
            self.db,
            actor=actor,
            action="user.warehouses_assigned",
            entity_type="user",
            entity_id=user.id,
            changes={"warehouse_ids": {"from": before, "to": user.warehouse_ids}},
        )
        return user
