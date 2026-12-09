from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter

from app.core.audit import write_audit_log
from app.core.auth import AdminUser, AuthenticatedUser, revoke_user_sessions
from app.core.db import (
    USER_SELECT,
    active_admin_count,
    get_user_profile,
    require_role,
    require_user_profile,
    response_single,
)
from app.core.errors import conflict, forbidden, not_found
from app.schemas.common import UserRead, UserSummary
from app.schemas.users import AdminPasswordReset, UserCreate, UserRoleUpdate, UserStatusUpdate, UserUpdate
from app.core.repository import repository
from app.core.postgres import execute
from app.core.passwords import hash_password

router = APIRouter(prefix="/users", tags=["users"])


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _ensure_unique_email(email: str, exclude_id: str | None = None) -> None:
    response = (
        repository.table("app_users")
        .select("id")
        .eq("email", email)
        .maybe_single()
        .execute()
    )
    existing_email = getattr(response, "data", None)
    if existing_email and existing_email.get("id") != exclude_id:
        raise conflict("User email already exists")


def _ensure_unique_user(id_value: str, email: str, exclude_id: str | None = None) -> None:
    existing_id = get_user_profile(id_value)
    if existing_id and existing_id.get("id") != exclude_id:
        raise conflict("User id already exists")

    _ensure_unique_email(email, exclude_id=exclude_id)


def _would_remove_last_active_admin(user: dict, new_role_id: int | None = None, new_is_active: bool | None = None) -> bool:
    role = user.get("role") or {}
    is_admin = role.get("code") == "admin"
    is_active = user.get("is_active") is True
    if not (is_admin and is_active):
        return False

    if new_role_id:
        new_role = require_role(new_role_id)
        if new_role.get("code") == "admin":
            return False

    if new_is_active is not None and new_is_active is True:
        return False

    return active_admin_count() <= 1


@router.get("", response_model=list[UserRead])
def read_users(_: AdminUser) -> list[dict]:
    return (
        repository.table("app_users")
        .select(USER_SELECT)
        .order("created_at", desc=True)
        .execute()
        .data
        or []
    )


@router.get("/{user_id}", response_model=UserRead | UserSummary)
def read_user(user_id: UUID, current_user: AuthenticatedUser) -> dict:
    user_id_str = str(user_id)
    if current_user.role_code == "admin" or current_user.auth_user_id == user_id_str:
        return require_user_profile(user_id_str)
    if current_user.role_code != "leader":
        raise forbidden()
    summary = repository.table("app_users").select("id,display_name").eq("id", user_id_str).maybe_single().execute().data
    if summary is None:
        raise not_found("User not found")
    return summary


@router.post("", response_model=UserRead, status_code=201)
def create_user(payload: UserCreate, current_user: AdminUser) -> dict:
    email = str(payload.email).lower()
    require_role(payload.role_id)
    _ensure_unique_email(email)
    if payload.id is not None or not payload.password:
        raise conflict("A password is required to create a new local identity")
    user_id = str(execute(
        "INSERT INTO local_identities (password_hash) VALUES (%s) RETURNING id",
        (hash_password(payload.password.get_secret_value()),),
    )[0]["id"])
    insert_payload = payload.model_dump(mode="json", exclude={"password", "id"})
    insert_payload.update(id=user_id, email=email)
    created = response_single(
        repository.table("app_users").insert(insert_payload).select(USER_SELECT).execute(),
        "User was created but could not be read",
    )
    write_audit_log(
        actor_user_id=current_user.auth_user_id,
        target_table="app_users",
        target_id=user_id,
        action="create",
        before=None,
        after=created,
    )
    return created


@router.patch("/{user_id}", response_model=UserRead)
def update_user(user_id: UUID, payload: UserUpdate, current_user: AdminUser) -> dict:
    user_id_str = str(user_id)
    before = require_user_profile(user_id_str)
    updates = payload.model_dump(mode="json", exclude_unset=True)
    if not updates:
        return before

    if "email" in updates:
        updates["email"] = updates["email"].lower()
        _ensure_unique_user(user_id_str, updates["email"], exclude_id=user_id_str)

    updates["updated_at"] = _now()
    after = response_single(
        repository.table("app_users")
        .update(updates)
        .eq("id", user_id_str)
        .select(USER_SELECT)
        .execute(),
        "User was updated but could not be read",
    )
    write_audit_log(
        actor_user_id=current_user.auth_user_id,
        target_table="app_users",
        target_id=user_id_str,
        action="update",
        before=before,
        after=after,
    )
    revoke_user_sessions(user_id_str)
    return after


@router.patch("/{user_id}/role", response_model=UserRead)
def update_user_role(user_id: UUID, payload: UserRoleUpdate, current_user: AdminUser) -> dict:
    user_id_str = str(user_id)
    before = require_user_profile(user_id_str)
    new_role_id = payload.role_id
    require_role(new_role_id)

    if _would_remove_last_active_admin(before, new_role_id=new_role_id):
        raise conflict("Cannot remove the last active admin user")

    after = response_single(
        repository.table("app_users")
        .update({"role_id": new_role_id, "updated_at": _now()})
        .eq("id", user_id_str)
        .select(USER_SELECT)
        .execute(),
        "User role was updated but could not be read",
    )
    write_audit_log(
        actor_user_id=current_user.auth_user_id,
        target_table="app_users",
        target_id=user_id_str,
        action="change_role",
        before=before,
        after=after,
    )
    revoke_user_sessions(user_id_str)
    return after


@router.patch("/{user_id}/status", response_model=UserRead)
def update_user_status(user_id: UUID, payload: UserStatusUpdate, current_user: AdminUser) -> dict:
    user_id_str = str(user_id)
    before = require_user_profile(user_id_str)

    if _would_remove_last_active_admin(before, new_is_active=payload.is_active):
        raise conflict("Cannot deactivate the last active admin user")

    after = response_single(
        repository.table("app_users")
        .update({"is_active": payload.is_active, "updated_at": _now()})
        .eq("id", user_id_str)
        .select(USER_SELECT)
        .execute(),
        "User status was updated but could not be read",
    )
    write_audit_log(
        actor_user_id=current_user.auth_user_id,
        target_table="app_users",
        target_id=user_id_str,
        action="change_status",
        before=before,
        after=after,
    )
    revoke_user_sessions(user_id_str)
    return after


@router.post("/{user_id}/password-reset", status_code=204)
def reset_password(user_id: UUID, payload: AdminPasswordReset, current_user: AdminUser) -> None:
    require_user_profile(str(user_id))
    execute("UPDATE local_identities SET password_hash = %s, must_change_password = true, "
            "password_reset_expires_at = now() + interval '24 hours' WHERE id = %s",
            (hash_password(payload.password.get_secret_value()), user_id))
    revoke_user_sessions(str(user_id))
    write_audit_log(actor_user_id=current_user.auth_user_id, target_table="app_users",
                    target_id=str(user_id), action="reset_password", before=None, after=None)
