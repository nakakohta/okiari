from hashlib import sha256
import secrets

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr

from app.core.auth import (
    AuthenticatedUser, cookie_name, revoke_user_sessions, secure_cookies, session_digest,
)
from app.core.errors import unauthorized
from app.core.passwords import hash_password, verify_password
from app.core.postgres import execute, lock_access
from app.core.repository import repository
from app.schemas.common import MeResponse

router = APIRouter(tags=["auth"])


class Login(BaseModel):
    email: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=128)


class PasswordChange(BaseModel):
    current_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: SecretStr = Field(min_length=12, max_length=128)


def build_me_response(current_user: AuthenticatedUser) -> MeResponse:
    assignments = (
        repository.table("user_store_assignments").select("store_id,can_view,can_edit")
        .eq("user_id", current_user.auth_user_id).execute().data or []
    )
    return MeResponse(user=current_user.profile, role=current_user.role, store_assignments=assignments,
                      must_change_password=current_user.must_change_password)


@router.get("/auth/me", response_model=MeResponse)
@router.get("/me", response_model=MeResponse, include_in_schema=False)
def get_auth_me(current_user: AuthenticatedUser) -> MeResponse:
    return build_me_response(current_user)


def login_limit(email: str, ip: str) -> bool:
    # Fixed 5-minute windows increment even when authentication fails.
    # Check the IP before allocating an account bucket.
    for scope, value, limit in (("ip", ip, 120), ("account", email, 8)):
        key = sha256(f"{scope}:{value}".encode()).digest()
        count = execute(
            "INSERT INTO login_attempts (bucket, window_start, attempts) "
            "VALUES (%s, date_bin(interval '5 minutes', now(), timestamp '2000-01-01'), 1) "
            "ON CONFLICT (bucket, window_start) DO UPDATE SET attempts = login_attempts.attempts + 1 "
            "RETURNING attempts", (key,),
        )[0]["attempts"]
        if count > limit:
            return False
    return True


def issue_session(response: Response, user_id: str) -> None:
    token = secrets.token_urlsafe(32)
    execute("INSERT INTO app_sessions (digest, user_id) VALUES (%s, %s)", (session_digest(token), user_id))
    response.set_cookie(
        cookie_name(), token, secure=secure_cookies(), httponly=True, samesite="strict",
        path="/", max_age=30 * 86400,
    )


@router.post("/auth/login", status_code=204)
def login(payload: Login, request: Request, response: Response) -> Response:
    email = payload.email.strip().lower()
    # The limiter owns its transaction so denial does not roll back counters.
    from app.core.postgres import transaction, transaction_state
    context = transaction_state.set(None)
    try:
        with transaction():
            allowed = login_limit(email, request.client.host if request.client else "unknown")
    finally:
        transaction_state.reset(context)
    if not allowed:
        raise HTTPException(status_code=429, detail="Too many login attempts", headers={"Retry-After": "300"})
    lock_access()
    rows = execute(
        "SELECT u.id, i.password_hash FROM app_users u JOIN local_identities i ON i.id = u.id "
        "WHERE lower(u.email) = %s AND u.is_active "
        "AND (NOT i.must_change_password OR i.password_reset_expires_at > now()) ORDER BY u.id LIMIT 1",
        (email,),
    )
    password = payload.password.get_secret_value()
    stored = rows[0]["password_hash"] if rows else None
    valid, rehash = verify_password(password, stored)
    if not valid:
        raise unauthorized()
    user_id = str(rows[0]["id"])
    if rehash:
        execute(
            "UPDATE local_identities SET password_hash = %s WHERE id = %s AND password_hash = %s",
            (hash_password(password), user_id, stored),
        )
    previous = request.cookies.get(cookie_name())
    if previous:
        try:
            digest = session_digest(previous)
        except HTTPException:
            pass
        else:
            execute("DELETE FROM app_sessions WHERE digest = %s", (digest,))
    issue_session(response, user_id)
    response.status_code = 204
    return response


@router.post("/auth/logout", status_code=204)
def logout(response: Response, current_user: AuthenticatedUser) -> Response:
    execute("DELETE FROM app_sessions WHERE digest = %s", (current_user.session_id,))
    response.delete_cookie(cookie_name(), secure=secure_cookies(), httponly=True, samesite="strict")
    response.status_code = 204
    return response


@router.post("/auth/password", status_code=204)
def change_password(payload: PasswordChange, current_user: AuthenticatedUser, response: Response) -> Response:
    user_id = current_user.auth_user_id
    stored = execute("SELECT password_hash FROM local_identities WHERE id = %s", (user_id,))[0]["password_hash"]
    if not verify_password(payload.current_password.get_secret_value(), stored)[0]:
        raise unauthorized()
    changed = execute(
        "UPDATE local_identities SET password_hash = %s, must_change_password = false, "
        "password_reset_expires_at = NULL WHERE id = %s "
        "AND (NOT must_change_password OR password_reset_expires_at > clock_timestamp()) RETURNING id",
        (hash_password(payload.new_password.get_secret_value()), user_id),
    )
    if not changed:
        raise unauthorized()
    revoke_user_sessions(user_id)
    issue_session(response, user_id)
    response.status_code = 204
    return response
