"""Connection pooling and transaction boundaries for synchronous repositories."""

import asyncio
from collections.abc import Iterator
from concurrent.futures import Executor
from contextlib import contextmanager
from contextvars import ContextVar
import os
from pathlib import Path
from threading import Lock

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


def connection_options() -> dict:
    password_file = os.getenv("PGPASSWORD_FILE")
    return {"password": Path(password_file).read_text(encoding="utf-8").rstrip("\r\n")} if password_file else {}


pool: ConnectionPool | None = None
delivery_pool: ConnectionPool | None = None
_access_revision = 0
_access_revision_lock = Lock()


class Transaction:
    def __init__(self, connections: ConnectionPool | None = None) -> None:
        self._conn: Connection | None = None
        self._pool = connections
        self._changes_access = False

    def connection(self) -> Connection:
        if self._conn is None:
            if self._pool is None:
                self._pool = pool
            if self._pool is None:
                raise RuntimeError("PostgreSQL pool is unavailable")
            self._conn = self._pool.getconn()
        return self._conn

    def finish(self, commit: bool) -> None:
        if self._conn is None:
            return
        try:
            if commit:
                if self._changes_access:
                    mark_access_change()
                self._conn.commit()
            else:
                self._conn.rollback()
        finally:
            self._pool.putconn(self._conn)

    async def finish_request(self, commit: bool, executor: Executor | None) -> None:
        if self._conn is not None:
            completion = asyncio.get_running_loop().run_in_executor(executor, self.finish, commit)
            try:
                await asyncio.shield(completion)
            except asyncio.CancelledError:
                await asyncio.shield(completion)
                raise


transaction_state: ContextVar[Transaction | None] = ContextVar("transaction_state", default=None)


def open_pool() -> None:
    global pool, delivery_pool
    dsn = os.getenv("DATABASE_URL", "")
    options = {
        "row_factory": dict_row,
        "options": "-c search_path=public -c statement_timeout=5000 -c lock_timeout=3500 "
                   "-c idle_in_transaction_session_timeout=10000",
        **connection_options(),
    }
    # Reserve one of the existing 12 connections for the single delivery lookup.
    # A burst of waiting board transactions must not block recipient reauthorization.
    pool = ConnectionPool(dsn, kwargs=options, min_size=1, max_size=11, max_waiting=48, timeout=4, open=False)
    delivery_pool = ConnectionPool(dsn, kwargs=options, min_size=1, max_size=1, max_waiting=1, timeout=4, open=False)
    pool.open(wait=True, timeout=10)
    delivery_pool.open(wait=True, timeout=10)


def close_pool() -> None:
    global pool, delivery_pool
    if delivery_pool is not None:
        delivery_pool.close()
        delivery_pool = None
    if pool is not None:
        pool.close()
        pool = None


@contextmanager
def transaction(*, connections: ConnectionPool | None = None) -> Iterator[None]:
    """Group calls from the CLI or a WebSocket worker into one transaction."""
    if transaction_state.get() is not None:
        yield
        return
    state = Transaction(connections)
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


@contextmanager
def delivery_transaction() -> Iterator[None]:
    connections = delivery_pool
    if connections is None or transaction_state.get() is not None:
        raise RuntimeError("Delivery requires its own PostgreSQL transaction")
    with transaction(connections=connections):
        yield


def execute(query, params=()) -> list[dict]:
    with transaction():
        cursor = transaction_state.get().connection().execute(query, params)
        return cursor.fetchall() if cursor.description is not None else []


def lock_access(*, exclusive: bool = False) -> None:
    # Permissions/session changes and authorized operations use the same lock order.
    if exclusive:
        with transaction():
            execute("SELECT pg_advisory_xact_lock(8127, 0)")
            transaction_state.get()._changes_access = True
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
