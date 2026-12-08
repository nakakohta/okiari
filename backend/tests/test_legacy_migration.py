import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import bcrypt
import psycopg
from psycopg import sql

from app.legacy_migration import export_bundle, import_bundle, main
from app.manage import migrate, seed

OWNER_URL = os.getenv("OKIARI_TEST_OWNER_URL")
PASSWORD = os.getenv("OKIARI_TEST_OWNER_PASSWORD")


class LegacyExportConnectionTests(unittest.TestCase):
    @patch("app.legacy_migration.export_bundle", return_value={"tables": {}})
    @patch("app.legacy_migration.psycopg.connect")
    def test_export_requires_verified_tls_before_reading_source(self, connect, export):
        source = "postgresql://fixture@example.invalid/old?sslmode=prefer"
        connection = connect.return_value.__enter__.return_value
        with (patch.dict(os.environ, {"LEGACY_SOURCE_URL": source}),
              patch("sys.argv", ["legacy_migration", "export", "fixture", "--approved-live-export"])):
            connection.pgconn.ssl_in_use = False
            with self.assertRaises(SystemExit) as error:
                main()
            self.assertEqual(error.exception.code, 1)
            export.assert_not_called()

            connection.pgconn.ssl_in_use = True
            with patch("builtins.print"):
                main()
        connect.assert_called_with(source, autocommit=True, sslmode="verify-full", gssencmode="disable")
        export.assert_called_once()


@unittest.skipUnless(OWNER_URL, "requires an isolated PostgreSQL owner connection")
class LegacyMigrationIntegration(unittest.TestCase):
    def setup_database(self, owner):
        name = "okiari_restore_test_" + uuid4().hex[:12]
        owner.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        self.addCleanup(owner.execute, sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
        database = psycopg.connect(OWNER_URL, password=PASSWORD, dbname=name, autocommit=True)
        self.addCleanup(database.close)
        migrate(database)
        return database

    def test_migrate_rejects_history_from_an_incompatible_revision(self):
        owner = psycopg.connect(OWNER_URL, password=PASSWORD, autocommit=True)
        self.addCleanup(owner.close)
        self.assertTrue(owner.info.dbname.startswith("okiari_test") or owner.info.dbname == "okiari_check")
        database = self.setup_database(owner)
        database.execute("INSERT INTO migrations.applied (name, checksum) VALUES (%s, %s)",
                         ("999_synthetic_future.sql", "test-only"))
        with self.assertRaisesRegex(RuntimeError, "history is incompatible"):
            migrate(database)

    def test_dry_run_atomicity_content_uuid_and_sequence(self):
        owner = psycopg.connect(OWNER_URL, password=PASSWORD, autocommit=True)
        self.addCleanup(owner.close)
        self.assertTrue(owner.info.dbname.startswith("okiari_test") or owner.info.dbname == "okiari_check")
        source = self.setup_database(owner)
        target = self.setup_database(owner)
        seed(source, demo=True)
        source.execute("CREATE SCHEMA auth")
        source.execute("""
            CREATE TABLE auth.users (
                id uuid PRIMARY KEY, email text, encrypted_password text, deleted_at timestamptz,
                email_confirmed_at timestamptz, banned_until timestamptz
            )
        """)
        user_id, orphan_id = uuid4(), uuid4()
        email = "legacy@example.org"
        password_hash = bcrypt.hashpw(b"synthetic only", bcrypt.gensalt(rounds=8)).decode()
        source.execute("INSERT INTO auth.users (id,email,encrypted_password,email_confirmed_at) "
                       "VALUES (%s,%s,%s,now()),(%s,'orphan@example.org',%s,now())",
                       (user_id, email, password_hash, orphan_id, password_hash))
        source.execute("INSERT INTO local_identities(id) VALUES (%s)", (user_id,))
        source.execute(
            "INSERT INTO app_users (id,email,display_name,role_id) "
            "SELECT %s,%s,'移行サンプル',id FROM app_roles WHERE code='admin'", (user_id, email),
        )
        source.execute(
            "INSERT INTO audit_logs (user_id,action,target_table,target_id,before_data,after_data) "
            "VALUES (%s,'create','app_users',%s,NULL,'{\"name\":\"移行サンプル\"}')", (user_id, str(user_id)),
        )
        source.execute("UPDATE dtable_rows SET deleted_at=now(), deleted_by=%s", (user_id,))
        source.execute("ALTER SEQUENCE stores_id_seq RESTART WITH 400")

        with TemporaryDirectory() as temp_directory:
            bundle = Path(temp_directory) / "bundle"
            manifest = export_bundle(source, bundle)
            self.assertEqual(len(manifest["tables"]), 23)
            self.assertEqual(import_bundle(target, bundle, dry_run=True)["orphan_identities"], 1)
            self.assertEqual(target.execute("SELECT count(*) FROM stores").fetchone()[0], 0)
            data = bundle / "stores.csv"
            original = data.read_bytes()
            data.write_bytes(original.replace(b"booth", b"worker", 1))
            with self.assertRaises(RuntimeError):
                import_bundle(target, bundle)
            self.assertEqual(target.execute("SELECT count(*) FROM app_roles").fetchone()[0], 0)
            data.write_bytes(original)
            result = import_bundle(target, bundle)
            self.assertEqual(result, import_bundle(target, bundle))
            self.assertEqual(result["profiles_requiring_reset"], 0)
            self.assertEqual(target.execute("SELECT id FROM app_users").fetchone()[0], user_id)
            orphan = target.execute("SELECT password_hash FROM local_identities WHERE id=%s", (orphan_id,)).fetchone()
            self.assertIsNone(orphan[0])
            self.assertEqual(target.execute("SELECT nextval('stores_id_seq')").fetchone()[0], 400)
            self.assertEqual(target.execute("SELECT count(*) FROM dtable_rows WHERE deleted_by=%s",
                                            (user_id,)).fetchone()[0], 1)
