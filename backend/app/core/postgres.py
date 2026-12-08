"""Connection pooling and transaction boundaries for synchronous repositories."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from threading import Lock

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


def connection_options() -> dict:
    password_file = os.getenv("PGPASSWORD_FILE")
    return {"password": Path(password_file).read_text(encoding="utf-8").rstrip("\r\n")} if password_file else {}


pool: ConnectionPool | None = None
_access_revision = 0
_access_revision_lock = Lock()


class Transaction:
    def __init__(self) -> None:
        self._conn: Connection | None = None

    def connection(self) -> Connection:
        if self._conn is None:
            if pool is None:
                raise RuntimeError("PostgreSQL pool is unavailable")
            self._conn = pool.getconn()
        return self._conn

    def finish(self, commit: bool) -> None:
        if self._conn is None:
            return
        try:
            if commit:
                self._conn.commit()
            else:
                self._conn.rollback()
        finally:
            pool.putconn(self._conn)


transaction_state: ContextVar[Transaction | None] = ContextVar("transaction_state", default=None)


def open_pool() -> None:
    global pool
    pool = ConnectionPool(
        os.getenv("DATABASE_URL", ""),
        kwargs={
            "row_factory": dict_row,
            "options": "-c search_path=public -c statement_timeout=5000 -c lock_timeout=3500 "
                       "-c idle_in_transaction_session_timeout=10000",
            **connection_options(),
        },
        min_size=1,
        max_size=12,
        max_waiting=48,
        timeout=4,
        open=False,
    )
    pool.open(wait=True, timeout=10)


def close_pool() -> None:
    global pool
    if pool is not None:
        pool.close()
        pool = None


@contextmanager
def transaction() -> Iterator[None]:
    """Group calls from the CLI or a WebSocket worker into one transaction."""
    if transaction_state.get() is not None:
        yield
        return
    state = Transaction()
    token = transaction_state.set(state)
    commit = False
    try:
        yield
        commit = True
    finally:
        try:
            state.finish(commit)
        finally:
            transaction_state.reset(token)


def execute(query, params=()) -> list[dict]:
    with transaction():
        cursor = transaction_state.get().connection().execute(query, params)
        return cursor.fetchall() if cursor.description is not None else []


def lock_access(*, exclusive: bool = False) -> None:
    # Permissions/session changes and authorized operations use the same lock order.
    if exclusive:
        execute("SELECT pg_advisory_xact_lock(8127, 0)")
        mark_access_change()
    else:
        execute("SELECT pg_advisory_xact_lock_shared(8127, 0)")


def access_revision() -> int:
    with _access_revision_lock:
        return _access_revision


def mark_access_change() -> None:
    global _access_revision
    with _access_revision_lock:
        _access_revision += 1


def lock_board(board: str, *, exclusive: bool = True) -> None:
    if exclusive:
        execute("SELECT pg_advisory_xact_lock(8128, hashtext(%s))", (board,))
    else:
        execute("SELECT pg_advisory_xact_lock_shared(8128, hashtext(%s))", (board,))
