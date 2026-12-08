"""Transactional schema runner and local administrator bootstrap."""

import argparse
import getpass
from hashlib import sha256
import os
from pathlib import Path

import psycopg
from psycopg import sql
from email_validator import validate_email

from app.core.passwords import hash_password
from app.core.postgres import connection_options

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
SQL_FILES = ("001_schema.sql", "002_runtime.sql", "004_reset_temporary_access.sql", "005_notify_access_changes.sql")


def migrate(conn) -> None:
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(8127, 10)")
        conn.execute("CREATE SCHEMA IF NOT EXISTS migrations")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS migrations.applied "
            "(name text PRIMARY KEY, checksum text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        applied = dict(conn.execute("SELECT name, checksum FROM migrations.applied").fetchall())
        if set(applied) != set(SQL_FILES[:len(applied)]):
            raise RuntimeError("Applied migration history is incompatible with this revision")
        for name in SQL_FILES:
            source = (MIGRATIONS / name).read_bytes().replace(b"\r\n", b"\n")
            checksum = sha256(source).hexdigest()
            if name in applied:
                if applied[name] != checksum:
                    raise RuntimeError(f"Applied migration was edited: {name}")
                continue
            conn.execute(source.decode("utf-8"))
            conn.execute("INSERT INTO migrations.applied (name, checksum) VALUES (%s, %s)", (name, checksum))
        configure_runtime_role(conn)


def configure_runtime_role(conn) -> None:
    username = os.getenv("APP_DB_USER")
    secret = os.getenv("APP_DB_PASSWORD_FILE")
    password = Path(secret).read_text(encoding="utf-8").rstrip("\r\n") if secret else ""
    if not password and os.getenv("OKIARI_ENV") == "development":
        password = os.getenv("APP_DB_PASSWORD", "")
    if not username or not password:
        raise RuntimeError("APP_DB_USER and the application database password are required")
    role = sql.Identifier(username)
    if len(password) < 20:
        raise RuntimeError("Application database password must be at least 20 characters")
    current = conn.execute("SELECT current_user").fetchone()[0]
    if current == username or username != "okiari_app" and os.getenv("OKIARI_ENV") == "production":
        raise RuntimeError("Application role must be separate from the migration owner")
    if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (username,)).fetchone():
        conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(password)))
    if conn.execute(
        "SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member WHERE r.rolname=%s "
        "UNION SELECT 1 FROM pg_database WHERE datname=current_database() AND pg_get_userbyid(datdba)=%s",
        (username, username),
    ).fetchone():
        raise RuntimeError("Application role has memberships or owns the database")
    conn.execute(sql.SQL(
        "ALTER ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION "
        "NOBYPASSRLS PASSWORD {}"
    ).format(role, sql.Literal(password)))
    conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
    conn.execute(sql.SQL("GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {}").format(role))
    conn.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}").format(role))
    conn.execute(sql.SQL(
        "GRANT INSERT, UPDATE ON app_roles, app_users, local_identities, login_attempts, "
        "inventories, inventory_checks, meal_reports, restock_reports, dtable_rows, dtable_locks, "
        "mdtable_rows, mdtable_columns, mdtable_cells, mdtable_locks, mftable_sections, mftable_rows, "
        "mftable_containers, mtable_rows, shared_boards, board_edit_barriers, board_field_versions, app_sessions TO {}"
    ).format(role))
    conn.execute(sql.SQL("GRANT INSERT ON audit_logs, board_snapshots, board_edit_receipts TO {}").format(role))
    conn.execute(sql.SQL(
        "GRANT DELETE ON app_roles, app_sessions, login_attempts, board_edit_receipts, board_field_versions, "
        "mdtable_cells, dtable_locks, mdtable_locks TO {}"
    ).format(role))


def seed(conn, demo: bool) -> None:
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(8127, 10)")
        if conn.execute("SELECT 1 FROM shared_boards LIMIT 1").fetchone():
            raise RuntimeError("Seeding is only for a new empty installation")
        conn.execute(
            "INSERT INTO app_roles (code,name) VALUES "
            "('admin','管理者'), ('leader','リーダー'), ('sub_leader','サブリーダー'), ('viewer','閲覧者') "
            "ON CONFLICT (code) DO NOTHING"
        )
        conn.execute("INSERT INTO shared_boards (key) VALUES ('drink-refill'), ('meal-drink'), ('meal-food'), ('inventory')")
        if demo:
            conn.execute((MIGRATIONS / "003_insert_initial_master_data.sql").read_text(encoding="utf-8"))
            conn.execute("UPDATE stores SET drink_refill_visible=true, drink_refill_sort_order=1 WHERE name='ドリンク売店'")
            conn.execute(
                "INSERT INTO dtable_rows (board_id, store_id, scope, item_name) "
                "SELECT b.id,s.id,'drink','水' FROM shared_boards b CROSS JOIN stores s "
                "WHERE b.key='drink-refill' AND s.name='ドリンク売店'"
            )


def validate_new_password(password: str) -> None:
    if len(password) < 12 or len(password) > 128:
        raise ValueError("Password must contain 12 to 128 characters")


def bootstrap_admin(conn, email: str, display_name: str, password: str) -> None:
    validate_new_password(password)
    email = validate_email(email, check_deliverability=False).normalized.lower()
    display_name = display_name.strip()
    if not 1 <= len(display_name) <= 255:
        raise ValueError("Display name must contain 1 to 255 characters")
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(8127, 0)")
        if conn.execute("SELECT 1 FROM app_users LIMIT 1").fetchone():
            raise RuntimeError("First administrator creation is only available on an empty profiles table")
        role_id = conn.execute("SELECT id FROM app_roles WHERE code='admin'").fetchone()
        if not role_id:
            raise RuntimeError("Seed roles before creating the first administrator")
        user_id = conn.execute(
            "INSERT INTO local_identities (password_hash) VALUES (%s) RETURNING id", (hash_password(password),)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO app_users (id,email,display_name,role_id) VALUES (%s,%s,%s,%s)",
            (user_id, email, display_name, role_id[0]),
        )
        conn.execute("INSERT INTO audit_logs (action,target_table,target_id) VALUES ('bootstrap_admin','app_users',%s)",
                     (str(user_id),))


def operator_reset_password(conn, email: str, password: str) -> None:
    validate_new_password(password)
    email = validate_email(email, check_deliverability=False).normalized.lower()
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(8127, 0)")
        rows = conn.execute("SELECT id FROM app_users WHERE lower(email)=%s AND is_active", (email,)).fetchall()
        if len(rows) != 1:
            raise RuntimeError("Expected exactly one active account for this address")
        user_id = rows[0][0]
        conn.execute("UPDATE local_identities SET password_hash=%s, must_change_password=true, "
                     "password_reset_expires_at=now()+interval '24 hours' WHERE id=%s",
                     (hash_password(password), user_id))
        conn.execute("DELETE FROM app_sessions WHERE user_id=%s", (user_id,))
        conn.execute("INSERT INTO audit_logs (action,target_table,target_id) VALUES ('operator_reset','app_users',%s)",
                     (str(user_id),))


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate")
    seed_parser = sub.add_parser("seed")
    seed_parser.add_argument("--demo", action="store_true")
    admin = sub.add_parser("bootstrap-admin")
    admin.add_argument("email")
    admin.add_argument("display_name")
    reset = sub.add_parser("reset-password")
    reset.add_argument("email")
    args = parser.parse_args()
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, **connection_options()) as conn:
        conn.execute("SET search_path TO public")
        if args.command == "migrate":
            migrate(conn)
        elif args.command == "seed":
            seed(conn, args.demo)
        else:
            password = getpass.getpass("New password: ")
            if password != getpass.getpass("Confirm password: "):
                parser.error("Passwords do not match")
            if args.command == "bootstrap-admin":
                bootstrap_admin(conn, args.email, args.display_name, password)
            else:
                operator_reset_password(conn, args.email, password)


if __name__ == "__main__":
    main()
