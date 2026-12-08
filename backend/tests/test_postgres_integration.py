"""Run with an isolated seeded PostgreSQL and test-only credentials."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
import unittest
from uuid import uuid4

import bcrypt
from fastapi.testclient import TestClient
import psycopg

from app.main import app

ORIGIN = "https://okiari.test"
PASSWORD = "OnlyForSyntheticTest2026!"
OWNER_URL = os.getenv("OKIARI_TEST_OWNER_URL")
OWNER_PASSWORD = os.getenv("OKIARI_TEST_OWNER_PASSWORD")


@unittest.skipUnless(OWNER_URL, "set OKIARI_TEST_OWNER_URL for isolated PostgreSQL integration")
class PostgresIntegration(unittest.TestCase):
    def setUp(self):
        with self.owner() as conn:
            self.assertTrue(conn.info.dbname.startswith("okiari_test") or conn.info.dbname == "okiari_check")
            conn.execute("DELETE FROM login_attempts")
        self.server = TestClient(app, base_url=ORIGIN)
        self.server.__enter__()
        self.addCleanup(self.server.__exit__, None, None, None)
        self.a = self.session()
        self.b = self.session()
        self.client_id = str(uuid4())
        self.next_seq = 0
        self.board = self.a.get("/boards/drink-refill").json()
        self.row = self.board["dtable_rows"][0]
        self.path = "/boards/drink-refill/live"

    def session(self, email="admin@example.org"):
        self.assertEqual(self.server.post("/auth/login", json={"email": email, "password": PASSWORD},
                                          headers={"Origin": ORIGIN}).status_code, 204)
        cookies = dict(self.server.cookies)
        self.server.cookies.clear()
        client = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}, cookies=cookies)
        client.portal = self.server.portal
        self.addCleanup(client.close)
        return client

    def owner(self):
        return psycopg.connect(OWNER_URL, password=OWNER_PASSWORD, autocommit=True)

    def add_user(self, role: str):
        email = f"{uuid4().hex}@example.org"
        with self.owner() as conn:
            role_id = conn.execute("SELECT id FROM app_roles WHERE code=%s", (role,)).fetchone()[0]
        response = self.a.post("/users", json={"display_name": role, "email": email,
                                               "password": PASSWORD, "role_id": role_id})
        self.assertEqual(response.status_code, 201, response.text)
        return email, response.json()["id"]

    def preview(self, client, epoch, value, field="note", **overrides):
        self.next_seq += 1
        identity = {"clientId": self.client_id, "clientSeq": self.next_seq}
        message = {**identity, "epoch": epoch, "resource": "d-rows", "recordId": self.row["id"],
                   "field": field, "value": value, **overrides}
        response = client.post(self.path + "/preview", json=message)
        self.assertEqual(response.status_code, 200, response.text)
        return identity, response.json()["revision"]

    def commit(self, client, identity, expected=200):
        response = client.post(self.path + "/commit", json=identity)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    def board_row(self):
        return self.a.get("/boards/drink-refill").json()["dtable_rows"][0]

    def test_server_order_replay_and_uncommitted_preview(self):
        with self.a.websocket_connect("/ws/boards/drink-refill") as socket:
            epoch = socket.receive_json()["epoch"]
            older, order_a = self.preview(self.a, epoch, "120")
            newer, order_b = self.preview(self.b, epoch, "135")
            self.assertGreater(order_b, order_a)
            self.assertTrue(self.commit(self.b, newer)["applied"])
            self.assertFalse(self.commit(self.a, older)["applied"])
            self.assertEqual(self.commit(self.a, older)["revision"], order_a)
            self.assertEqual(self.board_row()["note"], "135")
            accepted, _ = self.preview(self.a, epoch, "140")
            self.preview(self.b, epoch, "uncommitted")
            self.assertTrue(self.commit(self.a, accepted)["applied"])
            self.assertEqual(self.board_row()["note"], "140")

    def test_clear_invalidates_target_but_does_not_invalidate_another_scope(self):
        store = self.row["store_id"]
        created = self.a.post("/boards/drink-refill/d-rows", json={"values": {
            "store_id": store, "scope": "consumable", "item_name": "Synthetic separate scope",
        }})
        self.assertEqual(created.status_code, 201, created.text)
        try:
            with self.a.websocket_connect("/ws/boards/drink-refill") as socket:
                epoch = socket.receive_json()["epoch"]
                obsolete, _ = self.preview(self.a, epoch, "obsolete")
                separate, _ = self.preview(self.b, epoch, "survives", recordId=created.json()["id"])
                response = self.a.post("/boards/drink-refill/actions/clear", json={"store_id": store, "scope": "drink"})
                self.assertEqual(response.status_code, 200, response.text)
                self.commit(self.a, obsolete, expected=409)
                self.assertTrue(self.commit(self.b, separate)["applied"])
        finally:
            self.a.delete(f"/boards/drink-refill/d-rows/{created.json()['id']}")

    def test_reconnected_draft_cannot_overwrite_a_changed_board(self):
        with self.a.websocket_connect("/ws/boards/drink-refill") as socket:
            epoch = socket.receive_json()["epoch"]
            current = self.a.get("/boards/drink-refill").json()["board"]["revision"]
            safe, _ = self.preview(self.a, epoch, "offline draft", baseRevision=current)
            confirmed = self.commit(self.a, safe)
            self.assertTrue(confirmed["applied"])
            self.assertEqual(self.commit(self.a, safe), confirmed)
            stale = self.a.post(self.path + "/preview", json={
                "clientId": self.client_id, "clientSeq": 10, "epoch": epoch,
                "resource": "d-rows", "recordId": self.row["id"], "field": "note", "value": "stale",
                "baseRevision": current,
            })
            self.assertEqual(stale.status_code, 409)
            delayed, _ = self.preview(self.a, epoch, "delayed", baseRevision=confirmed["boardRevision"])
            other, _ = self.preview(self.b, epoch, "other device")
            self.assertTrue(self.commit(self.b, other)["applied"])
            self.commit(self.a, delayed, expected=409)
            self.assertEqual(self.board_row()["note"], "other device")

    def test_assignments_filter_all_board_data_and_viewer_cannot_write(self):
        email, user_id = self.add_user("viewer")
        viewer = self.session(email)
        empty = viewer.get("/boards/drink-refill").json()
        self.assertEqual(empty["dtable_rows"], [])
        with self.owner() as conn:
            conn.execute("INSERT INTO user_store_assignments (user_id,store_id) VALUES (%s,%s)",
                         (user_id, self.row["store_id"]))
        board = viewer.get("/boards/drink-refill", params={"after_revision": empty["board"]["revision"],
                                                           "after_scope": empty["store_scope"]})
        self.assertEqual(board.status_code, 200)
        self.assertEqual(board.json()["dtable_rows"][0]["id"], self.row["id"])
        denied = viewer.patch(f"/boards/drink-refill/d-rows/{self.row['id']}", json={"values": {"note": "denied"}})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(viewer.get("/users").status_code, 403)

    def test_report_actor_summaries_include_only_id_and_display_name(self):
        email, user_id = self.add_user("viewer")
        store_id = self.row["store_id"]
        with self.owner() as conn:
            conn.execute("INSERT INTO user_store_assignments (user_id,store_id) VALUES (%s,%s)",
                         (user_id, store_id))
            products = dict(conn.execute("SELECT category, min(id) FROM products GROUP BY category").fetchall())

        admin = self.a.get("/auth/me").json()["user"]
        actor = {"id": admin["id"], "display_name": admin["display_name"]}
        viewer = self.session(email)
        cases = (
            ("/meal-reports", "meal", {"report_date": "2026-01-01", "quantity": 1}, ("reporter",)),
            ("/drink-refills", "drink", {"quantity": 1}, ("requested_by_user", "completed_by_user")),
            ("/inventory-checks", "inventory", {"check_date": "2026-01-01", "actual_quantity": 1}, ("checker",)),
        )
        for path, category, values, actor_fields in cases:
            with self.subTest(path=path):
                created = self.a.post(path, json={"store_id": store_id, "product_id": products[category], **values})
                self.assertEqual(created.status_code, 201)
                report = created.json()
                self.assertEqual(report[actor_fields[0]], actor)
                if category == "drink":
                    completed = self.a.patch(f"{path}/{report['id']}/status", json={"status": "completed"})
                    self.assertEqual(completed.status_code, 200)
                    self.assertEqual(completed.json()["completed_by_user"], actor)

                listed = viewer.get(path)
                self.assertEqual(listed.status_code, 200)
                visible_report = next(record for record in listed.json() if record["id"] == report["id"])
                for field in actor_fields:
                    self.assertEqual(visible_report[field], actor)

    def test_password_reset_requires_change_and_revokes_cookie(self):
        email, user_id = self.add_user("viewer")
        old = self.session(email)
        self.assertEqual(self.a.post(f"/users/{user_id}/password-reset",
                                    json={"password": PASSWORD}).status_code, 204)
        self.assertEqual(old.get("/auth/me").status_code, 401)
        reset = self.session(email)
        self.assertTrue(reset.get("/auth/me").json()["must_change_password"])
        self.assertEqual(reset.get("/boards/drink-refill").status_code, 403)
        changed = reset.post("/auth/password", json={"current_password": PASSWORD,
                                                    "new_password": "FreshSyntheticPassword2026!"})
        self.assertEqual(changed.status_code, 204, changed.text)
        self.assertFalse(reset.get("/auth/me").json()["must_change_password"])

    def test_an_expired_reset_session_can_only_log_out(self):
        email, user_id = self.add_user("viewer")
        self.assertEqual(self.a.post(f"/users/{user_id}/password-reset", json={"password": PASSWORD}).status_code, 204)
        reset = self.session(email)
        self.assertTrue(reset.get("/auth/me").json()["must_change_password"])
        with self.owner() as conn:
            conn.execute("UPDATE local_identities SET password_reset_expires_at = now() - interval '1 second' WHERE id=%s",
                         (user_id,))
        self.assertEqual(reset.get("/auth/me").status_code, 401)
        self.assertEqual(reset.post("/auth/password", json={
            "current_password": PASSWORD, "new_password": "AnotherSyntheticPassword2026!",
        }).status_code, 401)
        self.assertEqual(reset.post("/auth/logout").status_code, 204)

    def test_only_self_and_admin_receive_private_user_details(self):
        leader_email, leader_id = self.add_user("leader")
        leader = self.session(leader_email)
        admin = self.a.get("/auth/me").json()["user"]
        public = leader.get(f"/users/{admin['id']}")
        self.assertEqual(public.status_code, 200)
        self.assertEqual(public.json(), {"id": admin["id"], "display_name": admin["display_name"]})
        self.assertEqual(leader.get(f"/users/{leader_id}").json()["email"], leader_email)
        self.assertEqual(self.a.get(f"/users/{leader_id}").json()["email"], leader_email)

    def test_unassigned_sections_and_store_transfers_require_source_visibility(self):
        email, user_id = self.add_user("sub_leader")
        assigned = self.row["store_id"]
        with self.owner() as conn:
            other = conn.execute("INSERT INTO stores(name) VALUES (%s) RETURNING id", (f"Source {uuid4()}",)).fetchone()[0]
            conn.execute("INSERT INTO user_store_assignments(user_id,store_id,can_view,can_edit) "
                         "VALUES (%s,%s,true,true),(%s,%s,false,true)", (user_id, assigned, user_id, other))
        editor = self.session(email)
        sections = "/boards/meal-food/mf-sections"
        empty = self.a.post(sections, json={"values": {"store_id": None}})
        self.assertEqual(empty.status_code, 201)
        populated = self.a.post(sections, json={"values": {"store_id": None}})
        self.assertEqual(populated.status_code, 201)
        child = self.a.post("/boards/meal-food/mf-rows", json={"values": {
            "section_id": populated.json()["id"], "item_name": "Synthetic row",
        }})
        self.assertEqual(child.status_code, 201)
        edit_only = self.a.post(sections, json={"values": {"store_id": other}})
        self.assertEqual(edit_only.status_code, 201)
        assignment = {"values": {"store_id": assigned}}
        self.assertEqual(editor.patch(f"{sections}/{empty.json()['id']}", json=assignment).status_code, 200)
        for section in (populated, edit_only):
            with self.subTest(section=section.json()["id"]):
                self.assertEqual(editor.patch(f"{sections}/{section.json()['id']}", json=assignment).status_code, 403)

    def test_locked_refill_column_accepts_the_normal_initial_value_on_create(self):
        email, user_id = self.add_user("sub_leader")
        store_id = self.row["store_id"]
        with self.owner() as conn:
            conn.execute("INSERT INTO user_store_assignments(user_id,store_id,can_view,can_edit) VALUES (%s,%s,true,true)",
                         (user_id, store_id))
        editor = self.session(email)
        lock = {"store_id": store_id, "scope": "drink", "column_key": "requested_quantity", "is_locked": True}
        self.assertEqual(self.a.put("/boards/drink-refill/lock", json=lock).status_code, 200)
        try:
            path = "/boards/drink-refill/d-rows"
            values = {"store_id": store_id, "scope": "drink", "requested_quantity": 0}
            self.assertEqual(editor.post(path, json={"values": values}).status_code, 201)
            self.assertEqual(editor.post(path, json={"values": values | {"requested_quantity": 5}}).status_code, 403)
        finally:
            self.assertEqual(self.a.put("/boards/drink-refill/lock", json=lock | {"is_locked": False}).status_code, 200)

    def test_inventory_history_note_leaves_the_current_balance(self):
        store_id = self.row["store_id"]
        with self.owner() as conn:
            product_id = conn.execute(
                "SELECT id FROM products WHERE category='inventory' ORDER BY id LIMIT 1"
            ).fetchone()[0]
        path = "/inventory-checks"
        base = {"store_id": store_id, "product_id": product_id, "is_confirmed": True}
        earlier = self.a.post(path, json=base | {"check_date": "2026-01-01", "actual_quantity": 3})
        later = self.a.post(path, json=base | {"check_date": "2026-01-02", "actual_quantity": 9})
        self.assertEqual((earlier.status_code, later.status_code), (201, 201))
        self.assertEqual(self.a.patch(f"{path}/{earlier.json()['id']}", json={"note": "Updated note"}).status_code, 200)
        with self.owner() as conn:
            result = conn.execute("SELECT quantity FROM inventories WHERE store_id=%s AND product_id=%s",
                                  (store_id, product_id)).fetchone()[0]
        self.assertEqual(result, 9)

    def test_operator_can_recover_an_active_account_without_browser_credentials(self):
        from app.manage import operator_reset_password

        email, user_id = self.add_user("viewer")
        old = self.session(email)
        with self.owner() as conn:
            operator_reset_password(conn, email, PASSWORD)
            action = conn.execute("SELECT action FROM audit_logs WHERE target_id=%s AND user_id IS NULL "
                                  "ORDER BY id DESC LIMIT 1", (user_id,)).fetchone()[0]
        self.assertEqual(action, "operator_reset")
        self.assertEqual(old.get("/auth/me").status_code, 401)
        fresh = self.session(email)
        self.assertTrue(fresh.get("/auth/me").json()["must_change_password"])

    def test_migrated_bcrypt_password_is_upgraded_on_login(self):
        email, user_id = self.add_user("viewer")
        legacy = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=8)).decode()
        with self.owner() as conn:
            conn.execute("UPDATE local_identities SET password_hash=%s WHERE id=%s", (legacy, user_id))
        viewer = self.session(email)
        self.assertEqual(viewer.get("/auth/me").status_code, 200)
        with self.owner() as conn:
            migrated = conn.execute(
                "SELECT password_hash LIKE '$argon2id$%%' FROM local_identities WHERE id=%s", (user_id,)
            ).fetchone()[0]
        self.assertTrue(migrated)

    def test_disallowed_origin_and_logout_invalidates_session(self):
        old_cookie = dict(self.a.cookies)
        blocked = self.a.post("/auth/logout", headers={"Origin": "https://elsewhere.test"})
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(self.a.get("/auth/me").status_code, 200)
        self.assertEqual(self.a.post("/auth/logout").status_code, 204)
        replay = TestClient(app, base_url=ORIGIN, cookies=old_cookie)
        self.addCleanup(replay.close)
        self.assertEqual(replay.get("/auth/me").status_code, 401)

    def test_session_expiry_and_temporary_password_expiry(self):
        token = self.b.cookies.get("__Host-okiari_session")
        with self.owner() as conn:
            conn.execute("UPDATE app_sessions SET last_activity=now()-interval '25 hours' WHERE digest=%s",
                         (sha256(token.encode()).digest(),))
        self.assertEqual(self.b.get("/auth/me").status_code, 401)
        email, user_id = self.add_user("viewer")
        self.assertEqual(self.a.post(f"/users/{user_id}/password-reset",
                                    json={"password": PASSWORD}).status_code, 204)
        with self.owner() as conn:
            conn.execute("UPDATE local_identities SET password_reset_expires_at=now()-interval '1 second' WHERE id=%s",
                         (user_id,))
        self.assertEqual(self.server.post("/auth/login", headers={"Origin": ORIGIN},
                                         json={"email": email, "password": PASSWORD}).status_code, 401)

    def test_last_admin_is_protected_against_two_concurrent_demotions(self):
        primary = self.a.get("/auth/me").json()["user"]["id"]
        email, second_id = self.add_user("admin")
        second = self.session(email)
        with self.owner() as conn:
            viewer_role = conn.execute("SELECT id FROM app_roles WHERE code='viewer'").fetchone()[0]
            admin_role = conn.execute("SELECT id FROM app_roles WHERE code='admin'").fetchone()[0]
        try:
            with ThreadPoolExecutor(2) as pool:
                requests = [
                    pool.submit(self.a.patch, f"/users/{second_id}/role", json={"role_id": viewer_role}),
                    pool.submit(second.patch, f"/users/{primary}/role", json={"role_id": viewer_role}),
                ]
                statuses = sorted(item.result().status_code for item in requests)
            self.assertEqual(statuses[0], 200)
            self.assertIn(statuses[1], [401, 403, 409])
            with self.owner() as conn:
                users = conn.execute("SELECT count(*) FROM app_users WHERE role_id=%s AND is_active", (admin_role,))
                self.assertEqual(users.fetchone()[0], 1)
        finally:
            with self.owner() as conn:
                conn.execute("UPDATE app_users SET role_id=%s WHERE id=%s", (admin_role, primary))
                conn.execute("UPDATE app_users SET role_id=%s WHERE id=%s", (viewer_role, second_id))

    def test_preview_delivery_requires_current_store_assignment(self):
        email, user_id = self.add_user("viewer")
        viewer = self.session(email)
        with self.owner() as conn:
            store = conn.execute("INSERT INTO stores(name) VALUES (%s) RETURNING id", (f"Test {uuid4()}",)).fetchone()[0]
            conn.execute("INSERT INTO user_store_assignments(user_id,store_id) VALUES (%s,%s)", (user_id, store))
        row = self.a.post("/boards/drink-refill/d-rows", json={"values": {"store_id": store, "scope": "drink"}})
        self.assertEqual(row.status_code, 201, row.text)
        with viewer.websocket_connect("/ws/boards/drink-refill") as socket:
            epoch = socket.receive_json()["epoch"]
            self.preview(self.a, epoch, "other store")
            self.preview(self.a, epoch, "allowed", recordId=row.json()["id"])
            messages = [socket.receive_json()]
            if messages[0]["type"] == "changed":
                messages.append(socket.receive_json())
            self.assertEqual(messages[-1]["type"], "field_changed")
            self.assertEqual(messages[-1]["value"], "allowed")
        self.a.delete(f"/boards/drink-refill/d-rows/{row.json()['id']}")

    def test_postgres_app_role_cannot_change_schema_or_manage_roles(self):
        from app.core.postgres import connection_options

        with psycopg.connect(os.environ["DATABASE_URL"], **connection_options()) as conn:
            role = conn.execute(
                "SELECT rolsuper, rolcreaterole, rolcreatedb, rolbypassrls, "
                "has_schema_privilege(current_user,'public','CREATE') "
                "FROM pg_roles WHERE rolname=current_user"
            ).fetchone()
        self.assertEqual(role, (False, False, False, False, False))

    def test_restore_removes_a_later_cell_and_rejects_its_pending_edit(self):
        board = "/boards/meal-drink"
        row = self.a.post(board + "/md-rows", json={"values": {"floor_group": "first", "booth": "ドリンク売店"}})
        col = self.a.post(board + "/md-columns", json={"values": {"floor_group": "first", "title": "fixture"}})
        self.assertEqual(row.status_code, 201, row.text)
        self.assertEqual(col.status_code, 201, col.text)
        action = self.a.post(board + "/actions/clear", json={"floor_group": "first"})
        self.assertEqual(action.status_code, 200, action.text)
        snapshot = action.json()["snapshot_id"]
        coords = {"row_id": row.json()["id"], "column_id": col.json()["id"]}
        cell = self.a.post(board + "/md-cells", json={"values": {**coords, "value": "after snapshot"}})
        self.assertEqual(cell.status_code, 201, cell.text)
        with self.a.websocket_connect("/ws/boards/meal-drink") as socket:
            epoch = socket.receive_json()["epoch"]
            identity = {"clientId": self.client_id, "clientSeq": 1}
            preview = self.a.post(board + "/live/preview", json={
                **identity, "epoch": epoch, "resource": "md-cells",
                "recordId": 0, "relations": coords, "field": "value", "value": "pending",
            })
            self.assertEqual(preview.status_code, 200, preview.text)
            restored = self.a.post(f"{board}/snapshots/{snapshot}/restore")
            self.assertEqual(restored.status_code, 200, restored.text)
            delayed = self.a.post(board + "/live/commit", json=identity)
            self.assertEqual(delayed.status_code, 409, delayed.text)
            after = self.a.get(board).json()["mdtable_cells"]
            self.assertFalse(any(record["id"] == cell.json()["id"] for record in after))

    def test_login_rate_limit_counts_failed_attempts(self):
        payload = {"email": "unregistered@example.org", "password": "IncorrectSyntheticPassword"}
        for _ in range(8):
            response = self.server.post("/auth/login", json=payload, headers={"Origin": ORIGIN})
            self.assertEqual(response.status_code, 401)
        response = self.server.post("/auth/login", json=payload, headers={"Origin": ORIGIN})
        self.assertEqual(response.status_code, 429)

    def test_same_row_independent_fields(self):
        with self.a.websocket_connect("/ws/boards/drink-refill") as socket:
            epoch = socket.receive_json()["epoch"]
            first, _ = self.preview(self.a, epoch, "separate")
            second, _ = self.preview(self.b, epoch, 12, field="requested_quantity")
            with ThreadPoolExecutor(2) as pool:
                outcomes = [pool.submit(self.commit, self.a, first), pool.submit(self.commit, self.b, second)]
                self.assertTrue(all(f.result()["applied"] for f in outcomes))
            row = self.board_row()
            self.assertEqual(row["note"], "separate")
            self.assertEqual(row["requested_quantity"], 12)
