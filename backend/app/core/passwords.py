from contextlib import contextmanager
import re
import secrets
from threading import BoundedSemaphore

import bcrypt
from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError
from fastapi import HTTPException

hasher = PasswordHasher(time_cost=3, memory_cost=32768, parallelism=1, type=Type.ID)
DUMMY_HASH = hasher.hash(secrets.token_urlsafe(32))
LEGACY_BCRYPT = re.compile(r"\$2[aby]\$(?:0[8-9]|1[0-4])\$[./A-Za-z0-9]{53}")
password_slots = BoundedSemaphore(4)


@contextmanager
def password_work():
    if not password_slots.acquire(timeout=1):
        raise HTTPException(status_code=429, detail="Authentication is busy", headers={"Retry-After": "1"})
    try:
        yield
    finally:
        password_slots.release()


def hash_password(password: str) -> str:
    with password_work():
        return hasher.hash(password)


def verify_password(password: str, stored: str | None) -> tuple[bool, bool]:
    with password_work():
        return _verify_password(password, stored)


def _verify_password(password: str, stored: str | None) -> tuple[bool, bool]:
    if stored and LEGACY_BCRYPT.fullmatch(stored):
        value = password.encode("utf-8")
        if len(value) > 72:
            return False, False
        valid = bcrypt.checkpw(value, stored.encode("ascii"))
        return valid, valid
    try:
        valid = hasher.verify(stored or DUMMY_HASH, password)
        return bool(stored and valid), bool(stored and valid and hasher.check_needs_rehash(stored))
    except (VerificationError, ValueError):
        return False, False
