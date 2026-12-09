from time import monotonic
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.core.auth import CurrentUser
from app.routers.live_collaboration import (
    Client, DeliveryPolicy, Hub, LiveFieldPreview, Reservations, Target, _canonical_value, can_deliver, send_events,
)


class LiveValueValidationTests(unittest.TestCase):
    def test_empty_numeric_input_normalizes_to_zero(self):
        self.assertEqual(_canonical_value("actual_quantity", ""), 0)

    def test_negative_numeric_input_is_rejected(self):
        with self.assertRaises(HTTPException):
            _canonical_value("quantity", -1)

    def test_text_limit_is_enforced(self):
        with self.assertRaises(HTTPException):
            _canonical_value("note", "a" * 10_001)


class SocketAdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_handshake_slots_are_reserved_before_and_released_after_authentication(self):
        hub = Hub()
        hub.start()
        for _ in range(50):
            hub.begin_handshake("test-proxy")
        with self.assertRaises(HTTPException) as error:
            hub.begin_handshake("test-proxy")
        self.assertEqual(error.exception.status_code, 429)
        hub.end_handshake("test-proxy")
        hub.begin_handshake("test-proxy")
        for _ in range(50):
            hub.end_handshake("test-proxy")
        self.assertEqual(hub.pending_handshakes.total(), 0)

    async def test_only_duplicate_pending_refetch_hints_are_coalesced(self):
        client = Client(b"reader", "proxy")
        for _ in range(2):
            client.enqueue({"type": "changed"}, '{"type":"changed"}', 1, True, 100, 1)
            client.enqueue({"type": "field_changed"}, '{"type":"field_changed"}', 1, True, 100, 1)
        client.enqueue({"type": "changed"}, '{"type":"changed"}', 2, True, 100, 1)
        self.assertEqual(client.queue.qsize(), 4)


class DeliveryAuthorizationTests(unittest.IsolatedAsyncioTestCase):
    @patch("app.routers.live_collaboration.monotonic", return_value=10.0)
    @patch("app.routers.live_collaboration.access_revision", return_value=1)
    @patch("app.routers.live_collaboration.session_policies")
    async def test_reuse_preserves_freshness_and_refreshes_after_access_changes(self, session_policies, revision, clock):
        hub = Hub()
        hub.start()
        hub.add("inventory", Client(b"reader", "proxy"))
        hub.add("inventory", Client(b"other", "proxy"))
        policies = {b"reader": DeliveryPolicy("viewer", {1}, 10.08),
                    b"other": DeliveryPolicy("viewer", {2}, 30)}
        session_policies.side_effect = lambda _: (clock.return_value, policies.copy())
        first = await hub.authorization_for({b"reader"})
        self.assertEqual(set(session_policies.call_args.args[0]), {b"reader", b"other"})
        clock.return_value = 10.09
        self.assertIs(await hub.authorization_for({b"other"}), first)
        self.assertEqual(session_policies.call_count, 1)
        self.assertFalse(can_deliver(first.policies[b"reader"], 1, report=False, scoped=True))
        self.assertTrue(can_deliver(first.policies[b"other"], 2, report=False, scoped=True))
        clock.return_value = 10.11
        second = await hub.authorization_for({b"reader"})
        self.assertEqual(second.checked_at, 10.11)
        self.assertEqual(session_policies.call_count, 2)
        del policies[b"reader"]
        revision.return_value = 2
        third = await hub.authorization_for({b"reader"})
        self.assertEqual(third.revision, 2)
        self.assertNotIn(b"reader", third.policies)

    @patch("app.routers.live_collaboration.access_revision", return_value=1)
    @patch("app.routers.live_collaboration.session_policies")
    async def test_new_content_rechecks_even_when_change_notification_is_pending(self, session_policies, _):
        hub = Hub()
        hub.start()
        policies = {b"reader": DeliveryPolicy("viewer", {1}, float("inf"))}
        session_policies.side_effect = lambda _: (monotonic(), policies.copy())
        self.assertIn(b"reader", (await hub.authorization_for({b"reader"})).policies)
        policies.clear()
        self.assertNotIn(b"reader", (await hub.authorization_for({b"reader"}, fresh=True)).policies)
        self.assertEqual(session_policies.call_count, 2)

    @patch("app.routers.live_collaboration.hub.authorization_for", return_value=None)
    async def test_unstable_authorization_reconnects_instead_of_silently_losing_hint(self, _):
        client = Client(b"reader", "proxy")
        client.enqueue({"type": "changed"}, '{"type":"changed"}', 1, True, 0, -1)
        socket = AsyncMock()
        await send_events(socket, client, report=True)
        socket.send_text.assert_not_awaited()
        socket.close.assert_awaited_once_with(code=1013)

    @patch("app.routers.live_collaboration.access_revision", return_value=1)
    @patch("app.routers.live_collaboration.session_policies")
    async def test_policy_snapshot_obsoleted_during_lookup_is_discarded(self, session_policies, revision):
        hub = Hub()
        hub.start()

        def revoke_during_read(digests):
            revision.return_value = 2
            session_policies.side_effect = None
            session_policies.return_value = (monotonic(), {})
            return monotonic(), {b"reader": DeliveryPolicy("viewer", {1}, float("inf"))}

        session_policies.side_effect = revoke_during_read
        snapshot = await hub.authorization_for({b"reader"})
        self.assertEqual(snapshot.revision, 2)
        self.assertEqual(snapshot.policies, {})


class ReservationTests(unittest.TestCase):
    def setUp(self):
        self.reservations = Reservations()
        self.reservations.epoch = 18
        self.user = CurrentUser("edit", {}, {"code": "admin"}, b"edit-session")
        self.target = Target(1, "dtable_rows", {"id": 2}, "d-rows:2:note", ["all"], 5, 2)
        self.client = uuid4()

    def payload(self, sequence, **kwargs):
        return LiveFieldPreview(clientId=self.client, clientSeq=sequence, resource="d-rows",
                                field="note", value="preview", recordId=2,
                                **({"epoch": self.reservations.epoch} | kwargs))

    def test_latest_accepted_edit_has_highest_revision_and_retry_keeps_order(self):
        first, fresh = self.reservations.accept(self.user, self.payload(1), self.target, 1)
        second, _ = self.reservations.accept(self.user, self.payload(2), self.target, 1)
        duplicate, retry = self.reservations.accept(self.user, self.payload(1), self.target, 1)
        self.assertTrue(fresh)
        self.assertFalse(retry)
        self.assertGreater(second.order, first.order)
        self.assertEqual(duplicate, first)

    def test_an_old_stream_epoch_cannot_issue_a_new_revision_after_restart(self):
        payload = self.payload(1)
        self.reservations.epoch += 1
        with self.assertRaises(HTTPException) as error:
            self.reservations.accept(self.user, payload, self.target, 1)
        self.assertEqual(error.exception.status_code, 409)

    def test_expired_receipt_cannot_be_reserved_again(self):
        payload = self.payload(1)
        self.reservations.accept(self.user, payload, self.target, 1)
        self.reservations.reservations.clear()
        with self.assertRaises(HTTPException) as error:
            self.reservations.accept(self.user, payload, self.target, 1)
        self.assertEqual(error.exception.status_code, 409)
