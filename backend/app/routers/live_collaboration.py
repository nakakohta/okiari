"""Authorize transient field previews and persist only explicitly committed edits."""

import asyncio
from contextlib import suppress
from dataclasses import dataclass, field as dataclass_field
import json
import logging
import os
from threading import Event, Lock
from time import monotonic
from typing import Any
from uuid import UUID

import psycopg
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from psycopg.types.json import Jsonb
from psycopg_pool import PoolTimeout, TooManyRequests
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from app.core.auth import BusinessEditorUser, CurrentUser, authenticate, cookie_name
from app.core.errors import bad_request, conflict, forbidden, not_found
from app.core.postgres import access_revision, connection_options, execute, lock_access, mark_access_change, transaction
from app.core.repository import repository
from app.routers.collaborative import (
    BOARD_TABLES, POSTGRES_INTEGER_MAX, _board, _inventory_replace, _meal_drink_cell_row,
    _now, _require_write, _resource, _resource_store, _row, _validate_values,
)

router = APIRouter(tags=["live collaboration"])
logger = logging.getLogger("uvicorn.error")

LIVE_FIELDS = {
    "d-rows": {"item_name", "max_quantity", "requested_quantity", "note"},
    "md-rows": {"custom_booth"},
    "md-columns": {"title"},
    "md-cells": {"value"},
    "mf-rows": {"icon", "item_name", "subtext", "note"},
    "mf-containers": {"name", "quantity"},
    "m-rows": {"expected_quantity", "actual_quantity", "note"},
}
NUMERIC_FIELDS = {"max_quantity", "requested_quantity", "quantity", "expected_quantity", "actual_quantity"}
REPORT_TABLES = {"restock_reports", "meal_reports", "inventory_checks", "inventories"}
PREVIEW_TTL = 45
DISPLAY_TTL_MS = 2500
DELIVERY_AUTH_TTL = 0.10


class PreviewCell(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row_id: int = Field(strict=True, gt=0, lt=2**63)
    column_id: int = Field(strict=True, gt=0, lt=2**63)


class EditId(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clientId: UUID
    clientSeq: int = Field(strict=True, gt=0, le=POSTGRES_INTEGER_MAX)


class LiveFieldPreview(EditId):
    resource: str = Field(max_length=24)
    recordId: int = Field(strict=True, ge=0, lt=2**63)
    field: str = Field(max_length=32)
    value: str | StrictInt | None
    epoch: int = Field(strict=True, gt=0)
    baseRevision: int | None = Field(default=None, strict=True, ge=0, lt=2**63)
    relations: PreviewCell | None = None


def _canonical_value(field: str, value: Any) -> str | int:
    if field not in NUMERIC_FIELDS:
        if not isinstance(value, str) or len(value) > 10_000 or "\x00" in value:
            raise bad_request(f"Invalid text value for {field}")
        return value
    if value in ("", None):
        return 0
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 10:
        value = int(value)
    if type(value) is not int or not 0 <= value <= POSTGRES_INTEGER_MAX:
        raise bad_request(f"Invalid integer value for {field}")
    return value


@dataclass(frozen=True)
class Target:
    board_id: int
    table: str
    search: dict
    field_key: str
    scopes: list[str]
    store_id: int | None
    record_id: int


def resolve(board_key: str, user: CurrentUser, payload: LiveFieldPreview, canonical: str | int,
            *, board_id: int | None = None) -> Target:
    table, _ = _resource(payload.resource, board_key)
    if payload.field not in LIVE_FIELDS.get(payload.resource, ()):
        raise bad_request("Unsupported live field")
    board_id = _board(board_key)["id"] if board_id is None else board_id
    values = _validate_values(payload.resource, {payload.field: canonical}, create=False)
    resource = payload.resource
    search = {"id": payload.recordId}
    scopes = ["all", f"{resource}:{payload.recordId}"]
    store_id = None
    record_id = payload.recordId
    if resource == "md-cells":
        if payload.recordId:
            existing = _row(table, payload.recordId)
            search = {key: existing[key] for key in ("row_id", "column_id")}
            if payload.relations and payload.relations.model_dump() != search:
                raise bad_request("Cell coordinates do not match")
        elif payload.relations:
            search = payload.relations.model_dump()
            existing = None
        else:
            raise bad_request("Cell coordinates are required")
        cell_row = _meal_drink_cell_row(board_id, search)
        _require_write(user, resource, {**search, **values}, existing, cell_row=cell_row)
        store_id = _resource_store(resource, search, cell_row=cell_row)
        record = f"{search['row_id']}:{search['column_id']}"
        scopes += [f"md-rows:{search['row_id']}", f"md-columns:{search['column_id']}",
                   f"floor:{cell_row['floor_group']}"]
    else:
        existing = _row(table, payload.recordId)
        if existing["board_id"] != board_id or existing.get("deleted_at"):
            raise not_found("Row not found")
        _require_write(user, resource, values, existing)
        store_id = _resource_store(resource, existing)
        record = str(payload.recordId)
        if resource == "d-rows":
            scopes.append(f"store:{store_id}:{existing['scope']}")
        elif resource in {"md-rows", "md-columns"}:
            scopes.append(f"floor:{existing['floor_group']}")
        elif resource == "mf-rows":
            scopes.append(f"mf-sections:{existing['section_id']}")
        elif resource == "mf-containers":
            parent = _row("mftable_rows", existing["row_id"])
            scopes.extend((f"mf-rows:{parent['id']}", f"mf-sections:{parent['section_id']}"))
    field_key = f"{resource}:{record}:{payload.field}"
    return Target(board_id, table, search, field_key, [*scopes, field_key], store_id, record_id)


def generation(target: Target) -> int:
    return execute(
        "SELECT coalesce(max(generation), 0) AS version FROM board_edit_barriers "
        "WHERE board_id=%s AND scope=ANY(%s)", (target.board_id, target.scopes),
    )[0]["version"]


@dataclass(frozen=True)
class Reservation:
    payload: LiveFieldPreview
    target: Target
    generation: int
    order: int
    expires: float


class Reservations:
    def __init__(self):
        self.epoch = 0
        self.counter = 0
        self.mutex = Lock()
        self.reservations: dict[tuple, Reservation] = {}
        self.streams: dict[tuple, dict[str, int]] = {}
        self.rates: dict[bytes, tuple[float, int]] = {}
        self.field_count = 0

    def start(self):
        with self.mutex:
            self.reservations.clear()
            self.rates.clear()
        self.rotate()

    def rotate(self):
        epoch = execute("SELECT nextval('board_edit_epoch') AS epoch")[0]["epoch"]
        with self.mutex:
            self.epoch = epoch
            self.counter = 0
            self.streams.clear()
            self.field_count = 0
        return epoch

    def limit(self, session: bytes) -> None:
        with self.mutex:
            now = monotonic()
            start, count = self.rates.get(session, (now, 0))
            if now - start >= 5:
                start, count = now, 0
            if count >= 80:
                raise HTTPException(status_code=429, detail="Too many previews")
            self.rates[session] = (start, count + 1)

    def prune(self):
        with self.mutex:
            now = monotonic()
            self.reservations = {k: v for k, v in self.reservations.items() if v.expires > now}
            self.rates = {k: v for k, v in self.rates.items() if v[0] > now - 5}

    def needs_rotation(self):
        with self.mutex:
            return len(self.streams) >= 2_000 or self.field_count >= 80_000

    def accept(self, user: CurrentUser, payload: LiveFieldPreview, target: Target, version: int):
        key = (user.session_id, payload.clientId, payload.clientSeq)
        stream = key[:2]
        with self.mutex:
            replay = self.reservations.get(key)
            if replay:
                if replay.payload != payload or replay.expires <= monotonic():
                    raise conflict("Edit has expired or changed")
                return replay, False
            if payload.epoch != self.epoch or not self.epoch:
                raise conflict("Reconnect before starting an edit")
            if stream not in self.streams and len(self.streams) >= 2500:
                raise HTTPException(status_code=429, detail="Too many editor streams")
            fields = self.streams.setdefault(stream, {})
            field_key = f"{target.board_id}:{target.field_key}"
            if payload.clientSeq <= fields.get(field_key, 0):
                raise conflict("A newer edit already exists")
            new_field = field_key not in fields
            if (new_field and (len(fields) >= 3_000 or self.field_count >= 100_000)) or len(self.reservations) >= 12_000:
                raise HTTPException(status_code=429, detail="Too many pending edits")
            fields[field_key] = payload.clientSeq
            if new_field:
                self.field_count += 1
            self.counter += 1
            if self.counter >= 1_000_000_000:
                raise HTTPException(status_code=503, detail="Edit service needs to restart")
            order = self.epoch * 1_000_000_000 + self.counter
            reservation = Reservation(payload, target, version, order, monotonic() + PREVIEW_TTL)
            self.reservations[key] = reservation
            return reservation, True

    def get(self, user: CurrentUser, payload: EditId) -> Reservation:
        with self.mutex:
            edit = self.reservations.get((user.session_id, payload.clientId, payload.clientSeq))
        if not edit or edit.expires <= monotonic():
            raise conflict("Edit has expired")
        return edit


edits = Reservations()


def session_policies(digests: list[bytes]) -> dict[bytes, tuple[str, set[int]]]:
    with transaction():
        lock_access()
        rows = execute(
            "SELECT s.digest,r.code,ARRAY(SELECT a.store_id FROM user_store_assignments a "
            "WHERE a.user_id=u.id AND a.can_view) AS stores "
            "FROM app_sessions s JOIN app_users u ON u.id=s.user_id "
            "JOIN local_identities i ON i.id=u.id JOIN app_roles r ON r.id=u.role_id "
            "WHERE s.digest=ANY(%s) AND s.started_at>now()-interval '30 days' "
            "AND s.last_activity>now()-interval '24 hours' AND u.is_active AND NOT i.must_change_password "
            "AND r.code IN ('admin','leader','sub_leader','viewer')",
            (digests,),
        )
    return {row["digest"]: (row["code"], set(row["stores"])) for row in rows}


def can_deliver(policy: tuple[str, set[int]] | None, store: int | None, *, report: bool, scoped: bool) -> bool:
    if policy is None:
        return False
    role, stores = policy
    return not scoped or role == "admin" or (not report and role == "leader") or store in stores


def authorize_sessions(digests: list[bytes], store: int | None, *, report: bool, scoped: bool) -> set[bytes]:
    return {digest for digest, policy in session_policies(digests).items()
            if can_deliver(policy, store, report=report, scoped=scoped)}


@dataclass(eq=False)
class Client:
    digest: bytes
    ip: str
    queue: asyncio.Queue = dataclass_field(default_factory=lambda: asyncio.Queue(maxsize=32))
    congested: asyncio.Event = dataclass_field(default_factory=asyncio.Event)


class Hub:
    def __init__(self):
        self.clients: dict[str, set[Client]] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self.events: asyncio.Queue | None = None

    def start(self):
        self.loop = asyncio.get_running_loop()
        self.events = asyncio.Queue(maxsize=256)
        self.pending_hints = set()

    def add(self, topic: str, client: Client) -> None:
        clients = [item for group in self.clients.values() for item in group]
        if (len(clients) >= 120 or sum(item.digest == client.digest for item in clients) >= 8
                or sum(item.ip == client.ip for item in clients) >= 50):
            raise HTTPException(status_code=429)
        self.clients.setdefault(topic, set()).add(client)

    def submit(self, topic: str | None, message: dict, store: int | None = None, *, scoped: bool = False):
        def enqueue():
            hint = (topic, store, scoped) if message["type"] == "changed" else None
            if hint and hint in self.pending_hints:
                return
            try:
                self.events.put_nowait((topic, message, store, scoped, hint))
                if hint:
                    self.pending_hints.add(hint)
            except asyncio.QueueFull:
                for group in self.clients.values():
                    for client in group:
                        client.congested.set()
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(enqueue)

    async def dispatch(self):
        while True:
            events = [await self.events.get()]
            # Authenticate the recipients of one burst together. The small wait
            # absorbs simultaneous inputs without a database request per event.
            await asyncio.sleep(0.012)
            while len(events) < 32:
                try:
                    events.append(self.events.get_nowait())
                except asyncio.QueueEmpty:
                    break
            deliveries = []
            clients = set()
            for topic, message, store, scoped, hint in events:
                if hint:
                    self.pending_hints.discard(hint)
                groups = list(self.clients) if topic is None else [topic]
                for group in groups:
                    recipients = self.clients.get(group, set()).copy()
                    if recipients:
                        clients.update(recipients)
                        deliveries.append((group, recipients, message, store, scoped))
            if not clients:
                continue
            authorization_revision = access_revision()
            try:
                policies = await asyncio.to_thread(session_policies, list({c.digest for c in clients}))
            except (psycopg.Error, RuntimeError, PoolTimeout, TooManyRequests):
                logger.warning("Realtime authorization unavailable")
                for client in clients:
                    client.congested.set()
                continue
            checked_at = monotonic()
            for group, recipients, message, store, scoped in deliveries:
                for client in recipients:
                    if not can_deliver(policies.get(client.digest), store, report=group in REPORT_TABLES, scoped=scoped):
                        continue
                    try:
                        client.queue.put_nowait((message, store, scoped, checked_at, authorization_revision))
                    except asyncio.QueueFull:
                        client.congested.set()

    def listen(self, stop: Event):
        backoff = 0.25
        while not stop.is_set():
            try:
                with psycopg.connect(os.getenv("DATABASE_URL", ""), autocommit=True, connect_timeout=3,
                                     **connection_options()) as listener:
                    listener.execute("LISTEN okiari_changes")
                    listener.execute("LISTEN okiari_auth_changes")
                    self.submit(None, {"type": "changed"})
                    backoff = 0.25
                    while not stop.is_set():
                        for notice in listener.notifies(timeout=0.5, stop_after=64):
                            if notice.channel == "okiari_auth_changes":
                                mark_access_change()
                                continue
                            event = json.loads(notice.payload)
                            table = event.get("table")
                            if table in REPORT_TABLES and type(event.get("store_id")) is int:
                                self.submit(table, {"type": "changed"}, event["store_id"], scoped=True)
                            elif event.get("board") in BOARD_TABLES:
                                self.submit(event["board"], {"type": "changed"})
            except (psycopg.Error, ValueError, TypeError):
                logger.warning("PostgreSQL notification connection lost")
                stop.wait(backoff)
                backoff = min(backoff * 2, 5)


hub = Hub()


@router.post("/boards/{board_key}/live/preview")
def preview_live_field(board_key: str, payload: LiveFieldPreview, current_user: BusinessEditorUser) -> dict:
    edits.limit(current_user.session_id)
    board_id = None
    if payload.baseRevision is not None:
        board = _board(board_key)
        if payload.baseRevision != board["revision"]:
            raise conflict("The board changed while disconnected. Start a new edit.")
        board_id = board["id"]
    target = resolve(board_key, current_user, payload, _canonical_value(payload.field, payload.value), board_id=board_id)
    reservation, fresh = edits.accept(current_user, payload, target, generation(target))
    if fresh:
        event = payload.model_dump(mode="json", exclude={"epoch", "relations", "baseRevision"})
        if payload.resource == "md-cells":
            event["relations"] = target.search
        event.update(type="field_changed", revision=reservation.order, ttl=DISPLAY_TTL_MS)
        hub.submit(board_key, event, target.store_id, scoped=payload.resource != "md-columns")
    return {"revision": reservation.order}


@router.post("/boards/{board_key}/live/commit")
def commit_live_field(board_key: str, payload: EditId, current_user: BusinessEditorUser) -> dict:
    board = _board(board_key)
    board_id = board["id"]
    identity = (current_user.session_id, payload.clientId, payload.clientSeq)
    receipt = execute(
        "SELECT result FROM board_edit_receipts WHERE session_id=%s AND client_id=%s AND client_seq=%s AND board_id=%s",
        (*identity, board_id),
    )
    if receipt:
        return receipt[0]["result"]

    edit = edits.get(current_user, payload)
    if edit.target.board_id != board_id:
        raise conflict("Edit does not match this board")
    change = edit.payload
    if change.baseRevision is not None and change.baseRevision != board["revision"]:
        raise conflict("The board changed while disconnected. Start a new edit.")
    value = _canonical_value(change.field, change.value)
    target = resolve(board_key, current_user, change, value, board_id=board_id)
    if target.field_key != edit.target.field_key or generation(target) != edit.generation:
        raise conflict("The board changed. Start a new edit.")
    rows = execute(
        "INSERT INTO board_field_versions (board_id,field_key,edit_order) VALUES (%s,%s,%s) "
        "ON CONFLICT (board_id,field_key) DO UPDATE SET edit_order=excluded.edit_order "
        "WHERE board_field_versions.edit_order < excluded.edit_order RETURNING edit_order",
        (board_id, target.field_key, edit.order),
    )
    result = {"applied": bool(rows), "revision": edit.order}
    if rows:
        values = {change.field: value, "updated_by": current_user.auth_user_id, "updated_at": _now()}
        query = repository.table(target.table)
        if change.resource == "md-cells":
            query.upsert({**target.search, "board_id": board_id, **values}, on_conflict="row_id,column_id")
        else:
            query.update(values).eq("board_id", board_id).eq("id", target.record_id)
        updated = query.execute().data[0]
        if change.resource == "m-rows":
            _inventory_replace(updated, current_user.auth_user_id)
        result["recordId"] = updated["id"]
    result["boardRevision"] = _board(board_key)["revision"]
    execute(
        "INSERT INTO board_edit_receipts (session_id,client_id,client_seq,board_id,result) VALUES (%s,%s,%s,%s,%s)",
        (*identity, board_id, Jsonb(result)),
    )
    return result


def websocket_user(token: str | None) -> CurrentUser:
    with transaction():
        lock_access()
        user = authenticate(token)
        if user.must_change_password:
            raise forbidden()
        return user


async def receive_until_closed(websocket: WebSocket):
    # All client actions use the CSRF-protected HTTP API. This is a read-only socket.
    await websocket.receive_text()


async def send_events(websocket: WebSocket, client: Client, report: bool):
    while not client.congested.is_set():
        try:
            message, store, scoped, checked_at, checked_revision = await asyncio.wait_for(client.queue.get(), timeout=10)
        except asyncio.TimeoutError:
            message, store, scoped, checked_at, checked_revision = {"type": "heartbeat"}, None, False, 0, -1
        # Queued deliveries whose batch authorization is no longer fresh are rechecked.
        if checked_revision != access_revision() or monotonic() - checked_at > DELIVERY_AUTH_TTL:
            allowed = await asyncio.to_thread(authorize_sessions, [client.digest], store, report=report, scoped=scoped)
            if client.digest not in allowed:
                if scoped:
                    continue
                await websocket.close(code=4401)
                return
        await asyncio.wait_for(websocket.send_json(message), timeout=2)
    await websocket.close(code=1013)


@router.websocket("/ws/boards/{topic}")
@router.websocket("/ws/reports/{topic}")
async def realtime_websocket(websocket: WebSocket, topic: str):
    from app.core.origin import origin_allowed
    report = websocket.url.path.startswith("/ws/reports/")
    if topic not in (REPORT_TABLES if report else BOARD_TABLES) or not origin_allowed(websocket.headers.get("origin")):
        await websocket.close(code=4403)
        return
    client = None
    accepted = False
    tasks = []
    try:
        user = await asyncio.to_thread(websocket_user, websocket.cookies.get(cookie_name()))
        client = Client(user.session_id, websocket.client.host if websocket.client else "")
        hub.add(topic, client)
        await websocket.accept()
        accepted = True
        await asyncio.wait_for(websocket.send_json({"type": "ready", "epoch": edits.epoch}), timeout=2)
        tasks = [asyncio.create_task(receive_until_closed(websocket)),
                 asyncio.create_task(send_events(websocket, client, report)),
                 asyncio.create_task(client.congested.wait())]
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if tasks[2] in done and tasks[1] not in done:
            tasks[1].cancel()
            await asyncio.gather(tasks[1], return_exceptions=True)
            await websocket.close(code=1013)
        elif tasks[0] in done and not tasks[0].exception():
            await websocket.close(code=1008)
        elif tasks[1] in done:
            tasks[1].result()
    except HTTPException:
        if not accepted:
            await websocket.close(code=4401)
    except (WebSocketDisconnect, asyncio.TimeoutError, psycopg.Error, RuntimeError, PoolTimeout, TooManyRequests):
        if accepted:
            try:
                await websocket.close(code=1011)
            except RuntimeError:
                pass
    finally:
        if client is not None and topic in hub.clients:
            hub.clients[topic].discard(client)
        for task in tasks:
            task.cancel()
        if tasks:
            with suppress(asyncio.CancelledError):
                await asyncio.gather(*tasks, return_exceptions=True)
