import asyncio
from concurrent.futures import ThreadPoolExecutor
import os
from threading import Event
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import httpx
from psycopg_pool import PoolTimeout

from app.core.origin import allowed_origins, origin_allowed, validate_origins
from app.core.postgres import Transaction
from app.main import app, database_error


class OriginTests(unittest.TestCase):
    def test_dev_defaults_are_loopback_and_lan_requires_configuration(self):
        with patch.dict(os.environ, {"OKIARI_ENV": "development", "PUBLIC_ORIGINS": ""}):
            self.assertEqual(allowed_origins(), ["http://localhost:5173", "http://127.0.0.1:5173"])
            self.assertFalse(origin_allowed("http://192.168.1.10:5173"))
        with patch.dict(os.environ, {"OKIARI_ENV": "development", "PUBLIC_ORIGINS": " http://192.168.1.10:5173/ "}):
            self.assertTrue(origin_allowed("http://192.168.1.10:5173"))

    def test_prod_needs_explicit_secure_origin(self):
        for origin in ("", "http://localhost", "https://*", "https://site.example/path"):
            with self.subTest(origin=origin), patch.dict(os.environ, {"OKIARI_ENV": "production", "PUBLIC_ORIGINS": origin}):
                with self.assertRaises(RuntimeError):
                    validate_origins()


class ProductionSurfaceTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_public_responses_prevent_indexing(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["x-robots-tag"], "noindex, nofollow, noarchive, nosnippet, noimageindex")
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")

    def test_debug_and_schema_routes_are_not_exposed(self):
        for path in ("/test-reports", "/docs", "/redoc", "/openapi.json"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_database_failure_is_sanitized(self):
        response = database_error(PoolTimeout("private configuration"))
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"configuration", response.body)

    def test_validation_error_excludes_password_value(self):
        with patch.dict(os.environ, {"PUBLIC_ORIGINS": "https://okiari.test"}):
            response = self.client.post("/auth/login", headers={"Origin": "https://okiari.test"},
                                        json={"email": "x@example.org", "password": "private" * 100})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("privateprivate", response.text)


class TransactionCompletionTests(unittest.IsolatedAsyncioTestCase):
    async def test_requests_return_connections_while_default_workers_are_busy(self):
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
        unblock = Event()
        worker_started = asyncio.Event()

        def occupy_default_worker():
            loop.call_soon_threadsafe(worker_started.set)
            unblock.wait()

        blocker = loop.run_in_executor(None, occupy_default_worker)
        try:
            await asyncio.wait_for(worker_started.wait(), timeout=3)
            tx = Transaction()
            pool = MagicMock()
            with ThreadPoolExecutor(max_workers=1) as finisher, patch("app.core.postgres.pool", pool):
                conn = tx.connection()
                with patch.object(app.state, "transaction_finisher", finisher, create=True), patch(
                    "app.main.Transaction", return_value=tx,
                ):
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
                        response = await asyncio.wait_for(client.get("/health"), timeout=3)
                self.assertEqual(response.status_code, 200)
                conn.commit.assert_called_once_with()
                pool.putconn.assert_called_once_with(conn)
        finally:
            unblock.set()
            await blocker
