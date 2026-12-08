import unittest
from unittest.mock import patch

import bcrypt
from fastapi import HTTPException

from app.core.auth import authenticate, session_digest
from app.core.passwords import hash_password, verify_password


class AuthVerificationTests(unittest.TestCase):
    token = "x" * 43

    @patch("app.core.auth.execute", return_value=[])
    def test_expired_or_revoked_session_returns_401(self, execute):
        with self.assertRaises(HTTPException) as error:
            authenticate(self.token)
        self.assertEqual(error.exception.status_code, 401)
        query, values = execute.call_args.args
        self.assertIn("30 days", query)
        self.assertIn("24 hours", query)
        self.assertIn("password_reset_expires_at", query)
        self.assertEqual(values, (session_digest(self.token), False))

    def test_invalid_cookie_is_rejected(self):
        for token in (None, "short", "x" * 42 + "%"):
            with self.subTest(token=token), self.assertRaises(HTTPException) as error:
                session_digest(token)
            self.assertEqual(error.exception.status_code, 401)

    def profile(self, role, *, is_active=True, activity_due=False):
        return {"id": "id1", "is_active": is_active, "role": {"code": role},
                "must_change_password": False, "activity_due": activity_due}

    @patch("app.core.auth.execute")
    def test_session_always_reloads_role_and_account_state(self, execute):
        execute.side_effect = [[self.profile("admin")], [self.profile("viewer")],
                               [self.profile("viewer", is_active=False)]]
        self.assertEqual(authenticate(self.token).role_code, "admin")
        self.assertEqual(authenticate(self.token).role_code, "viewer")
        with self.assertRaises(HTTPException) as error:
            authenticate(self.token)
        self.assertEqual(error.exception.status_code, 403)
        self.assertEqual(execute.call_count, 3)

    @patch("app.core.auth.execute")
    def test_activity_is_written_only_when_due_and_does_not_leak_into_profile(self, execute):
        execute.side_effect = [[self.profile("viewer", activity_due=True)], [self.profile("viewer")],
                               [self.profile("viewer", activity_due=True)], []]
        user = authenticate(self.token)
        self.assertEqual(execute.call_count, 1)
        self.assertNotIn("activity_due", user.profile)
        self.assertNotIn("must_change_password", user.profile)
        authenticate(self.token, active=True)
        self.assertEqual(execute.call_count, 2)
        authenticate(self.token, active=True)
        self.assertEqual(execute.call_count, 4)
        self.assertIn("UPDATE app_sessions SET last_activity", execute.call_args.args[0])

    def test_bcrypt_compatibility_requests_argon2id_rehash(self):
        password = "合成データ synthetic"
        legacy = bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=8)).decode()
        self.assertEqual(verify_password(password, legacy), (True, True))
        self.assertEqual(verify_password("incorrect", legacy), (False, False))
        current = hash_password(password)
        self.assertTrue(current.startswith("$argon2id$"))
        self.assertEqual(verify_password(password, current), (True, False))
