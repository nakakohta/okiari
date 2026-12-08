import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.auth import CurrentUser, get_current_user
from app.main import app
from app.routers.live_collaboration import (
    Connection,
    LiveCollaborationManager,
    LiveValue,
    _canonical_value,
    _issue_ticket,
    _verify_ticket,
    collaboration_websocket,
    manager,
)
from app.supabase_client import broadcast_live_field


def user(role: str = "admin") -> CurrentUser:
    return CurrentUser(
        auth_user_id="00000000-0000-0000-0000-000000000001",
        profile={"is_active": True},
        role={"code": role},
    )


class LivePreviewTransportTests(unittest.TestCase):
    @patch("app.supabase_client._realtime_http.post")
    def test_one_connection_timeout_resends_the_same_private_preview(self, post) -> None:
        request = httpx.Request("POST", "https://example.test")
        post.side_effect = [httpx.ConnectTimeout("network", request=request), httpx.Response(202, request=request)]
        broadcast_live_field("board:drink-refill:store:1:preview", {"value": 5})
        self.assertEqual(post.call_count, 2)
        self.assertEqual(post.call_args_list[0], post.call_args_list[1])
        self.assertTrue(post.call_args.kwargs["json"]["messages"][0]["private"])


class TicketTests(unittest.TestCase):
    def test_ticket_is_limited_to_its_board(self) -> None:
        ticket = _issue_ticket(user().auth_user_id, "drink-refill")
        self.assertEqual(_verify_ticket(ticket, "drink-refill"), user().auth_user_id)
        with self.assertRaises(HTTPException):
            _verify_ticket(ticket, "inventory")

    def test_modified_ticket_is_rejected(self) -> None:
        ticket = _issue_ticket(user().auth_user_id, "drink-refill")
        with self.assertRaises(HTTPException):
            _verify_ticket(f"x{ticket}", "drink-refill")

    def test_ticket_expires_at_sixty_seconds(self) -> None:
        with patch("app.routers.live_collaboration.time.time", return_value=100):
            ticket = _issue_ticket(user().auth_user_id, "drink-refill")
        with (
            patch("app.routers.live_collaboration.time.time", return_value=160),
            self.assertRaises(HTTPException),
        ):
            _verify_ticket(ticket, "drink-refill")

    def test_websocket_rejects_invalid_ticket_without_exposing_it_in_url(self) -> None:
        with TestClient(app).websocket_connect("/ws/boards/drink-refill") as websocket:
            websocket.send_json({"type": "authenticate", "ticket": "redacted.invalid"})
            with self.assertRaises(WebSocketDisconnect) as raised:
                websocket.receive_json()
        self.assertEqual(raised.exception.code, 4403)

    def test_websocket_accepts_a_valid_board_ticket(self) -> None:
        async def send_initial_sync(_board: str, connection: Connection) -> None:
            await connection.websocket.send_json({"type": "sync", "values": []})

        ticket = _issue_ticket(user().auth_user_id, "drink-refill")
        with (
            patch("app.routers.live_collaboration._current_user", return_value=user()),
            patch.object(manager, "connect", side_effect=send_initial_sync),
            patch.object(manager, "disconnect"),
            TestClient(app).websocket_connect("/ws/boards/drink-refill") as websocket,
        ):
            websocket.send_json({"type": "authenticate", "ticket": ticket})
            self.assertEqual(websocket.receive_json(), {"type": "sync", "values": []})


class LiveValueValidationTests(unittest.TestCase):
    def test_empty_numeric_input_normalizes_to_zero(self) -> None:
        self.assertEqual(_canonical_value("actual_quantity", ""), 0)

    def test_negative_numeric_input_is_rejected(self) -> None:
        with self.assertRaises(HTTPException):
            _canonical_value("requested_quantity", -1)

    def test_text_limit_is_enforced(self) -> None:
        with self.assertRaises(HTTPException):
            _canonical_value("note", "x" * 10_001)


class PreviewAuthorizationTests(unittest.TestCase):
    def test_preview_publishes_only_for_an_authorized_editor(self) -> None:
        payload = {
            "resource": "d-rows", "recordId": 10, "field": "item_name", "value": "お茶",
            "revision": 1, "clientId": "test-client", "clientSeq": 1,
        }
        with (
            TestClient(app) as client,
            patch("app.routers.live_collaboration._board", return_value={"id": 1}),
            patch("app.routers.live_collaboration._row", return_value={"board_id": 1, "store_id": 2}),
            patch("app.supabase_client._realtime_http.post") as publish,
        ):
            with patch.dict(app.dependency_overrides, {get_current_user: lambda: user("viewer")}):
                denied = client.post("/boards/drink-refill/live/preview", json=payload)
            self.assertEqual(denied.status_code, 403)
            publish.assert_not_called()

            with patch.dict(app.dependency_overrides, {get_current_user: user}):
                allowed = client.post("/boards/drink-refill/live/preview", json=payload)
            self.assertEqual(allowed.status_code, 204)
            publish.assert_called_once()
            self.assertTrue(publish.call_args.args[0].endswith("/realtime/v1/api/broadcast"))
            self.assertEqual(publish.call_args.kwargs["json"], {"messages": [{
                "topic": "board:drink-refill:store:2:preview", "event": "field_changed", "private": True,
                "payload": {**payload, "type": "field_changed"},
            }]})


class RevisionOrderingTests(unittest.IsolatedAsyncioTestCase):
    async def test_drink_sync_and_updates_respect_store_view_permission(self) -> None:
        collaboration = LiveCollaborationManager()
        collaboration._load_board = AsyncMock(return_value=1)
        connection = Connection(websocket=AsyncMock(), user=user("viewer"), view_store_ids=[1])
        allowed = LiveValue(1, "d-rows", 10, "note", "allowed", 1, user().auth_user_id, store_id=1)
        excluded = LiveValue(1, "d-rows", 11, "note", "outside scope", 2, user().auth_user_id, store_id=2)
        collaboration._values = {allowed.key: allowed, excluded.key: excluded}

        await collaboration.connect("drink-refill", connection)
        connection.websocket.send_json.assert_awaited_once_with({"type": "sync", "values": [allowed.message()]})
        connection.websocket.send_json.reset_mock()
        await collaboration._broadcast("drink-refill", excluded.message())
        connection.websocket.send_json.assert_not_called()
        self.assertIsNone(await collaboration.correction("drink-refill", connection, excluded.message()))
        await collaboration._broadcast("drink-refill", allowed.message())
        connection.websocket.send_json.assert_awaited_once_with(allowed.message())

    async def test_websocket_rechecks_user_during_continuous_edits(self) -> None:
        actor = user()
        ticket = _issue_ticket(actor.auth_user_id, "drink-refill")
        websocket = AsyncMock()
        websocket.receive_json.side_effect = [
            {"type": "authenticate", "ticket": ticket},
            {"type": "field_edit"},
            {"type": "field_edit"},
        ]
        with (
            patch("app.routers.live_collaboration.AUTH_RECHECK_SECONDS", 0.05),
            patch("app.routers.live_collaboration._current_user", side_effect=[actor, HTTPException(403)]),
            patch.object(manager, "connect", new_callable=AsyncMock),
            patch.object(manager, "disconnect"),
            patch.object(manager, "edit", new_callable=AsyncMock) as edit,
        ):
            async def finish_after_recheck_deadline(*args) -> None:
                await asyncio.sleep(0.075)

            edit.side_effect = finish_after_recheck_deadline
            await collaboration_websocket(websocket, "drink-refill")
        edit.assert_awaited_once()
        websocket.close.assert_awaited_once_with(code=4403)

    async def test_rejected_edit_does_not_keep_its_receive_lock(self) -> None:
        manager = LiveCollaborationManager()
        connection = Connection(websocket=AsyncMock(), user=user())
        with (
            patch("app.routers.live_collaboration._resolve_edit", side_effect=HTTPException(404)),
            self.assertRaises(HTTPException),
        ):
            await manager.edit("drink-refill", connection, {
                "board": "drink-refill", "resource": "d-rows", "field": "note",
                "recordId": 42, "clientId": "test-client", "clientSeq": 1, "value": "test",
            })
        self.assertFalse(manager._receive_locks)

    async def test_scoped_clear_keeps_unrelated_live_fields(self) -> None:
        manager = LiveCollaborationManager()
        name = LiveValue(1, "d-rows", 10, "item_name", "Cola", 1, user().auth_user_id)
        requested = LiveValue(1, "d-rows", 10, "requested_quantity", 4, 2, user().auth_user_id)
        manager._values[name.key] = name
        manager._values[requested.key] = requested
        manager._load_board = AsyncMock(return_value=1)
        manager._broadcast = AsyncMock()

        await manager.reset_fields(
            "drink-refill",
            {("d-rows", 10, "requested_quantity")},
            [{"resource": "d-rows", "recordId": 10, "field": "requested_quantity"}],
        )

        self.assertIn(name.key, manager._values)
        self.assertNotIn(requested.key, manager._values)
        manager._broadcast.assert_awaited_once()

    async def test_live_persistence_confirms_the_durable_revision(self) -> None:
        manager = LiveCollaborationManager()
        live = LiveValue(1, "d-rows", 10, "item_name", "Cola", 8, user().auth_user_id)
        manager._values[live.key] = live
        manager._board_keys[1] = "drink-refill"
        manager._broadcast = AsyncMock()
        query = MagicMock()
        query.upsert.return_value.execute.return_value = SimpleNamespace(data=[])
        fake_supabase = MagicMock()
        fake_supabase.table.return_value = query

        with (
            patch("app.routers.live_collaboration.supabase", fake_supabase),
            patch("app.routers.live_collaboration.LIVE_PERSIST_DELAY_SECONDS", 0),
        ):
            await manager._persist_live(live.key)

        persisted = manager._broadcast.await_args.args[1]
        self.assertEqual(persisted["type"], "field_persisted")
        self.assertEqual(persisted["revision"], 8)

    async def test_durable_board_revision_sets_restart_floor(self) -> None:
        manager = LiveCollaborationManager()
        query = MagicMock()
        query.select.return_value.eq.return_value.execute.return_value = SimpleNamespace(data=[])
        fake_supabase = MagicMock()
        fake_supabase.table.return_value = query
        with (
            patch("app.routers.live_collaboration._board", return_value={"id": 1, "revision": 7}),
            patch("app.routers.live_collaboration.supabase", fake_supabase),
        ):
            await manager._load_board("drink-refill")
        self.assertEqual(manager._next_revision[1], 7_000_000_000)

    async def test_latest_server_received_value_gets_highest_revision(self) -> None:
        manager = LiveCollaborationManager()
        manager._next_revision[1] = 0
        manager._schedule_live_persist = lambda _: None
        manager._schedule_canonical = lambda _board, _live: None
        manager._broadcast = AsyncMock()
        connection = Connection(websocket=AsyncMock(), user=user())

        with patch(
            "app.routers.live_collaboration._resolve_edit",
            return_value=({"id": 1}, {"id": 10, "board_id": 1}, 10, "a"),
        ):
            await manager.edit("drink-refill", connection, {
                "type": "field_edit",
                "board": "drink-refill",
                "resource": "d-rows",
                "recordId": 10,
                "field": "item_name",
                "value": "a",
                "clientId": "client-a",
                "clientSeq": 1,
            })
            await manager.edit("drink-refill", connection, {
                "type": "field_edit",
                "board": "drink-refill",
                "resource": "d-rows",
                "recordId": 10,
                "field": "item_name",
                "value": "ab",
                "clientId": "client-a",
                "clientSeq": 2,
            })

        calls = manager._broadcast.await_args_list
        self.assertEqual(calls[0].args[1]["revision"], 1)
        self.assertEqual(calls[1].args[1]["revision"], 2)
        self.assertEqual(calls[1].args[1]["value"], "ab")

    async def test_five_concurrent_editors_converge_to_the_last_server_revision(self) -> None:
        manager = LiveCollaborationManager()
        manager._next_revision[1] = 0
        manager._schedule_live_persist = lambda _: None
        manager._schedule_canonical = lambda _board, _live: None
        manager._broadcast = AsyncMock()
        connection = Connection(websocket=AsyncMock(), user=user())

        with patch(
            "app.routers.live_collaboration._resolve_edit",
            return_value=({"id": 1}, {"id": 10, "board_id": 1}, 10, "ignored"),
        ):
            await asyncio.gather(*(
                manager.edit("drink-refill", connection, {
                    "type": "field_edit",
                    "board": "drink-refill",
                    "resource": "d-rows",
                    "recordId": 10,
                    "field": "item_name",
                    "value": value,
                    "clientId": f"client-{index}",
                    "clientSeq": 1,
                })
                for index, value in enumerate(["a", "ab", "abc", "abcd", "abcde"])
            ))

        calls = manager._broadcast.await_args_list
        self.assertEqual([call.args[1]["revision"] for call in calls], [1, 2, 3, 4, 5])
        self.assertEqual(calls[-1].args[1]["value"], "abcde")

    async def test_twenty_client_broadcast_fanout_is_concurrent(self) -> None:
        active = 0
        maximum_active = 0

        class SlowWebSocket:
            async def send_json(self, _message: dict) -> None:
                nonlocal active, maximum_active
                active += 1
                maximum_active = max(maximum_active, active)
                await asyncio.sleep(0)
                active -= 1

        manager = LiveCollaborationManager()
        manager._connections["drink-refill"] = {
            Connection(websocket=SlowWebSocket(), user=user()) for _ in range(20)
        }
        await manager._broadcast("drink-refill", {"type": "field_changed"})
        self.assertEqual(maximum_active, 20)


if __name__ == "__main__":
    unittest.main()
