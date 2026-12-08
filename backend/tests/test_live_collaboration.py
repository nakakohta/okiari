import unittest
from uuid import uuid4

from fastapi import HTTPException

from app.core.auth import CurrentUser
from app.routers.live_collaboration import LiveFieldPreview, Reservations, Target, _canonical_value


class LiveValueValidationTests(unittest.TestCase):
    def test_empty_numeric_input_normalizes_to_zero(self):
        self.assertEqual(_canonical_value("actual_quantity", ""), 0)

    def test_negative_numeric_input_is_rejected(self):
        with self.assertRaises(HTTPException):
            _canonical_value("quantity", -1)

    def test_text_limit_is_enforced(self):
        with self.assertRaises(HTTPException):
            _canonical_value("note", "a" * 10_001)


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
