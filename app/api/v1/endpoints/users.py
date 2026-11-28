from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.core.dependencies import DbSession, require_permission
from app.core.permissions import Permission
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.common import ERROR_RESPONSES, Page
from app.schemas.user import UserCreate, UserRead, UserUpdate, UserWarehousesUpdate
from app.services.user_service import UserService
from app.utils.pagination import PageParams, apply_sort, page_params, paginate

router = APIRouter(prefix="/users", tags=["Users"], responses=ERROR_RESPONSES)

Admin = Annotated[User, Depends(require_permission(Permission.USERS_MANAGE))]
SORTABLE = {
    "email": User.email,
    "full_name": User.full_name,
    "role": User.role,
    "created_at": User.created_at,
}


@router.post("", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def create_user(data: UserCreate, admin: Admin, db: DbSession) -> UserRead:
    user = UserService(db).create(admin, data)
    db.commit()
    return UserRead.model_validate(user)


@router.get("", response_model=Page[UserRead])
def list_users(
    admin: Admin,
    db: DbSession,
    params: Annotated[PageParams, Depends(page_params)],
    q: Annotated[str | None, Query(max_length=100)] = None,
    role: UserRole | None = None,
    is_active: bool | None = None,
    sort: Annotated[str | None, Query(max_length=60)] = None,
) -> dict[str, object]:
    stmt = UserService(db).list_statement(q=q, role=role, is_active=is_active)
    stmt = apply_sort(stmt, sort, SORTABLE, "email", User.id)
    result = paginate(db, stmt, params)
    return result.as_dict([UserRead.model_validate(u) for u in result.items])


@router.get("/{user_id}", response_model=UserRead)
def get_user(user_id: int, admin: Admin, db: DbSession) -> UserRead:
    return UserRead.model_validate(UserService(db).get(user_id))


@router.patch(
    "/{user_id}",
    response_model=UserRead,
    summary="Update name, role or active state (role changes force re-login)",
)
def update_user(user_id: int, data: UserUpdate, admin: Admin, db: DbSession) -> UserRead:
    user = UserService(db).update(admin, user_id, data)
    db.commit()
    return UserRead.model_validate(user)


@router.put(
    "/{user_id}/warehouses",
    response_model=UserRead,
    summary="Replace the warehouses a staff member is assigned to",
)
def set_user_warehouses(
    user_id: int, data: UserWarehousesUpdate, admin: Admin, db: DbSession
) -> UserRead:
    user = UserService(db).set_warehouses(admin, user_id, data.warehouse_ids)
    db.commit()
    return UserRead.model_validate(user)
