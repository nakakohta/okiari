from dataclasses import dataclass
from hashlib import sha256
import os
import re
from typing import Annotated

from fastapi import Depends, Request

from app.core.db import get_user_profile
from app.core.errors import forbidden, unauthorized
from app.core.postgres import execute, lock_access, lock_board

ROLE_CODES = frozenset({"admin", "leader", "sub_leader", "viewer"})
SESSION_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")


@dataclass(frozen=True)
class CurrentUser:
    auth_user_id: str
    profile: dict
    role: dict
    session_id: bytes = b""
    must_change_password: bool = False

    @property
    def role_code(self) -> str:
        return self.role.get("code", "")


def cookie_name() -> str:
    return "__Host-okiari_session" if secure_cookies() else "okiari_session"


def secure_cookies() -> bool:
    return os.getenv("OKIARI_ENV", "production") != "development"


def session_digest(token: str | None) -> bytes:
    if not token or not SESSION_PATTERN.fullmatch(token):
        raise unauthorized()
    return sha256(token.encode("ascii")).digest()


def authenticate(token: str | None, *, active: bool = False, logout: bool = False) -> CurrentUser:
    digest = session_digest(token)
    session = execute(
        "SELECT user_id, must_change_password FROM app_sessions "
        "JOIN local_identities ON id = user_id WHERE digest = %s "
        "AND started_at > now() - interval '30 days' AND last_activity > now() - interval '24 hours' "
        "AND (%s OR NOT must_change_password OR password_reset_expires_at > clock_timestamp())",
        (digest, logout),
    )
    if not session:
        raise unauthorized()
    user_id = str(session[0]["user_id"])
    profile = get_user_profile(user_id)
    if not profile or not profile["is_active"]:
        raise forbidden()
    role = profile.get("role") or {}
    if role.get("code") not in ROLE_CODES:
        raise forbidden()
    if active:
        execute(
            "UPDATE app_sessions SET last_activity = now() WHERE digest = %s "
            "AND last_activity < now() - interval '5 minutes'",
            (digest,),
        )
    return CurrentUser(user_id, profile, role, digest, session[0]["must_change_password"])


def get_current_user(request: Request) -> CurrentUser:
    token = request.cookies.get(cookie_name())
    session_digest(token)
    path = request.url.path
    write = request.method not in {"GET", "HEAD", "OPTIONS"}
    changes_permissions = write and (
        path.startswith(("/users", "/roles")) or path in {"/auth/logout", "/auth/password"}
    )
    lock_access(exclusive=changes_permissions)
    user = authenticate(token, active=write and not path.endswith("/live/preview"), logout=path == "/auth/logout")
    if user.must_change_password and path not in {"/me", "/auth/me", "/auth/password", "/auth/logout"}:
        raise forbidden("Change password before continuing")
    board_key = request.path_params.get("key") or request.path_params.get("board_key")
    if board_key in {"meal-drink", "meal-food", "drink-refill", "inventory"}:
        lock_board(board_key, exclusive=write and not path.endswith("/live/preview"))
    elif write and path.startswith(("/inventory-checks", "/inventories", "/drink-refills", "/meal-reports")):
        lock_board("inventory")
    return user


def revoke_user_sessions(user_id: str) -> None:
    execute("DELETE FROM app_sessions WHERE user_id = %s", (user_id,))


def require_roles(*allowed_codes: str):
    def dependency(current_user: Annotated[CurrentUser, Depends(get_current_user)]) -> CurrentUser:
        if current_user.role_code not in allowed_codes:
            raise forbidden()
        return current_user
    return dependency


AdminUser = Annotated[CurrentUser, Depends(require_roles("admin"))]
AdminOrLeaderUser = Annotated[CurrentUser, Depends(require_roles("admin", "leader"))]
BusinessEditorUser = Annotated[CurrentUser, Depends(require_roles("admin", "leader", "sub_leader"))]
AuthenticatedUser = Annotated[CurrentUser, Depends(get_current_user)]
