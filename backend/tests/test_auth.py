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

    @patch("app.core.auth.execute", return_value=[{"user_id": "id1", "must_change_password": False}])
    @patch("app.core.auth.get_user_profile")
    def test_session_always_reloads_role_and_account_state(self, profile, execute):
        profile.return_value = {"is_active": True, "role": {"code": "admin"}}
        self.assertEqual(authenticate(self.token).role_code, "admin")
        profile.return_value["role"] = {"code": "viewer"}
        self.assertEqual(authenticate(self.token).role_code, "viewer")
        profile.return_value["is_active"] = False
        with self.assertRaises(HTTPException) as error:
            authenticate(self.token)
        self.assertEqual(error.exception.status_code, 403)
        self.assertEqual(profile.call_count, 3)
        self.assertEqual(execute.call_count, 3)

    @patch("app.core.auth.execute", return_value=[{"user_id": "id1", "must_change_password": False}])
    @patch("app.core.auth.get_user_profile", return_value={"is_active": True, "role": {"code": "viewer"}})
    def test_read_does_not_extend_idle_session_but_action_does(self, profile, execute):
        authenticate(self.token)
        self.assertEqual(execute.call_count, 1)
        authenticate(self.token, active=True)
        self.assertIn("UPDATE app_sessions SET last_activity", execute.call_args.args[0])

    def test_bcrypt_compatibility_requests_argon2id_rehash(self):
        password = "合成データ synthetic"
        legacy = bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=8)).decode()
        self.assertEqual(verify_password(password, legacy), (True, True))
        self.assertEqual(verify_password("incorrect", legacy), (False, False))
        current = hash_password(password)
        self.assertTrue(current.startswith("$argon2id$"))
        self.assertEqual(verify_password(password, current), (True, False))
