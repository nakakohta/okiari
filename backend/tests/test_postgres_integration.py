"""Run with an isolated seeded PostgreSQL and test-only credentials."""

from concurrent.futures import ThreadPoolExecutor
import os
import unittest
from uuid import uuid4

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

    def test_disallowed_origin_and_logout_invalidates_session(self):
        old_cookie = dict(self.a.cookies)
        blocked = self.a.post("/auth/logout", headers={"Origin": "https://elsewhere.test"})
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(self.a.get("/auth/me").status_code, 200)
        self.assertEqual(self.a.post("/auth/logout").status_code, 204)
        replay = TestClient(app, base_url=ORIGIN, cookies=old_cookie)
        self.addCleanup(replay.close)
        self.assertEqual(replay.get("/auth/me").status_code, 401)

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
