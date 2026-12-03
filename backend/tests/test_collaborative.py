import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.core.auth import CurrentUser
from app.routers.collaborative import (
    ClearPayload,
    LockPayload,
    POSTGRES_INTEGER_MAX,
    _require_write,
    _validate_values,
    clear_board,
    delete_resource,
    read_board,
    update_lock,
)


def user(role: str) -> CurrentUser:
    return CurrentUser(
        auth_user_id="00000000-0000-0000-0000-000000000000",
        profile={},
        role={"code": role},
    )


class CollaborativeValidationTests(unittest.TestCase):
    def test_rejects_unknown_fields(self) -> None:
        with self.assertRaises(HTTPException) as context:
            _validate_values("d-rows", {"unexpected": True}, create=False)
        self.assertEqual(context.exception.status_code, 400)

    def test_rejects_negative_quantities(self) -> None:
        with self.assertRaises(HTTPException) as context:
            _validate_values("m-rows", {"actual_quantity": -1}, create=False)
        self.assertEqual(context.exception.status_code, 400)

    def test_rejects_quantities_above_postgres_integer_range(self) -> None:
        with self.assertRaises(HTTPException) as context:
            _validate_values(
                "d-rows",
                {"requested_quantity": POSTGRES_INTEGER_MAX + 1},
                create=False,
            )
        self.assertEqual(context.exception.status_code, 400)

    def test_accepts_postgres_integer_upper_bound(self) -> None:
        values = _validate_values(
            "d-rows",
            {"requested_quantity": POSTGRES_INTEGER_MAX},
            create=False,
        )
        self.assertEqual(values["requested_quantity"], POSTGRES_INTEGER_MAX)

    def test_rejects_invalid_status(self) -> None:
        with self.assertRaises(HTTPException) as context:
            _validate_values("d-rows", {"status": "working"}, create=False)
        self.assertEqual(context.exception.status_code, 400)


class CollaborativePermissionTests(unittest.TestCase):
    @patch("app.routers.collaborative._active_rows", return_value=[])
    @patch("app.routers.collaborative._board", return_value={"id": 5})
    @patch("app.routers.collaborative._allowed_store_ids", return_value=[2])
    def test_drink_board_filters_rows_and_locks_by_view_assignments(self, allowed, _, rows) -> None:
        viewer = user("viewer")
        read_board("drink-refill", viewer)
        allowed.assert_called_once_with(viewer, edit=False)
        self.assertEqual([call.args for call in rows.call_args_list], [
            ("dtable_rows", 5, [2]), ("dtable_locks", 5, [2]),
        ])

    @patch("app.routers.collaborative._allowed_store_ids", return_value=[])
    def test_drink_board_write_requires_view_as_well_as_edit(self, allowed) -> None:
        editor = user("sub_leader")
        with self.assertRaises(HTTPException) as error:
            _require_write(editor, "d-rows", {"note": "edit"}, {"store_id": 2})
        self.assertEqual(error.exception.status_code, 403)
        allowed.assert_called_once_with(editor, require_view=True)

    def test_viewer_cannot_write(self) -> None:
        with self.assertRaises(HTTPException) as context:
            _require_write(user("viewer"), "m-rows", {"actual_quantity": 1})
        self.assertEqual(context.exception.status_code, 403)

    @patch("app.routers.collaborative._allowed_store_ids", return_value=[1, 2])
    def test_store_transfer_requires_permission_on_both_stores(self, _: object) -> None:
        editor = user("sub_leader")
        _require_write(editor, "mf-sections", {"store_id": 2}, {"store_id": 1})
        with self.assertRaises(HTTPException) as context:
            _require_write(editor, "mf-sections", {"store_id": 2}, {"store_id": 3})
        self.assertEqual(context.exception.status_code, 403)

    @patch("app.routers.collaborative._allowed_store_ids", return_value=[1])
    def test_unassigned_section_can_be_assigned_to_an_allowed_store(self, _: object) -> None:
        _require_write(user("sub_leader"), "mf-sections", {"store_id": 1}, {"store_id": None})

    @patch("app.routers.collaborative._require_store_edit")
    def test_sub_leader_cannot_confirm_inventory(self, _: object) -> None:
        with self.assertRaises(HTTPException) as context:
            _require_write(
                user("sub_leader"),
                "m-rows",
                {"is_confirmed": True},
                {"store_id": 1, "is_confirmed": False},
            )
        self.assertEqual(context.exception.status_code, 403)

    @patch("app.routers.collaborative._require_store_edit")
    def test_leader_can_confirm_inventory(self, _: object) -> None:
        _require_write(
            user("leader"),
            "m-rows",
            {"is_confirmed": True},
            {"store_id": 1, "is_confirmed": False},
        )

    def test_sub_leader_cannot_edit_columns(self) -> None:
        with self.assertRaises(HTTPException) as context:
            _require_write(user("sub_leader"), "md-columns", {"title": "商品"})
        self.assertEqual(context.exception.status_code, 403)

    def test_leader_cannot_delete_or_clear(self) -> None:
        with self.assertRaises(HTTPException) as delete_context:
            delete_resource("drink-refill", "d-rows", 1, user("leader"))
        self.assertEqual(delete_context.exception.status_code, 403)
        with self.assertRaises(HTTPException) as clear_context:
            clear_board("drink-refill", ClearPayload(store_id=1, scope="drink"), user("leader"))
        self.assertEqual(clear_context.exception.status_code, 403)

    def test_sub_leader_cannot_change_locks(self) -> None:
        with self.assertRaises(HTTPException) as context:
            update_lock(
                "drink-refill",
                LockPayload(store_id=1, scope="drink", column_key="note", is_locked=True),
                user("sub_leader"),
            )
        self.assertEqual(context.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
