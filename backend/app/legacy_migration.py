"""Offline migration bundle for the 22 durable business tables and local identities."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import stat

import psycopg
from psycopg import sql

from app.core.postgres import connection_options

TABLES = (
    "local_identities", "app_roles", "stores", "products", "app_users", "user_store_assignments",
    "audit_logs", "inventories", "inventory_checks", "meal_reports", "restock_reports", "shared_boards",
    "board_snapshots", "dtable_locks", "dtable_rows", "mdtable_columns", "mdtable_rows", "mdtable_locks",
    "mdtable_cells", "mftable_sections", "mftable_rows", "mftable_containers", "mtable_rows",
)
ID_QUERY = """
SELECT u.id,
       CASE WHEN a.id IS NOT NULL AND lower(a.email) = lower(u.email)
                 AND u.deleted_at IS NULL AND u.email_confirmed_at IS NOT NULL
                 AND (u.banned_until IS NULL OR u.banned_until <= now())
                 AND u.encrypted_password ~ '^[$]2[aby][$](0[89]|1[0-4])[$][./A-Za-z0-9]{53}$'
            THEN u.encrypted_password END AS password_hash
FROM auth.users u LEFT JOIN public.app_users a ON a.id = u.id
ORDER BY u.id
"""
IDENTITY_COLUMNS = ["id", "password_hash"]


def columns(conn, table):
    return [row[0] for row in conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema='public' "
        "AND table_name=%s AND is_generated='NEVER' ORDER BY ordinal_position", (table,),
    )]


def select_rows(table, names):
    return sql.SQL("SELECT {} FROM public.{} ORDER BY id").format(
        sql.SQL(", ").join(map(sql.Identifier, names)), sql.Identifier(table),
    )


def copy_out(conn, query, sink=None):
    digest = sha256()
    with conn.cursor().copy(sql.SQL("COPY ({}) TO STDOUT WITH (FORMAT CSV, ENCODING 'UTF8')").format(query)) as stream:
        for block in stream:
            digest.update(block)
            if sink:
                sink.write(block)
    return digest.hexdigest()


def secure_directory(path, *, create=False):
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise RuntimeError("Bundle directory and its parents must be real paths")
    if create:
        path.mkdir(mode=0o700)
    if not path.is_dir() or (os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077):
        raise RuntimeError("Bundle directory must be readable only by its owner")


def write_private(path):
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")


def set_format(conn):
    conn.execute("SET LOCAL timezone='UTC'")
    conn.execute("SET LOCAL datestyle='ISO, YMD'")
    conn.execute("SET LOCAL search_path TO public")


def database_collation(conn):
    provider, name, version = conn.execute(
        "SELECT datlocprovider, coalesce(datlocale,datcollate), datcollversion "
        "FROM pg_database WHERE datname=current_database()"
    ).fetchone()
    return {"provider": provider, "name": name, "version": version}


def lookup_sequence(conn, table):
    return conn.execute("SELECT pg_get_serial_sequence(%s, 'id')", (f"public.{table}",)).fetchone()[0]


def next_value(conn, table):
    sequence = lookup_sequence(conn, table)
    if not sequence:
        return None
    relation = sql.Identifier(*sequence.split("."))
    last, called = conn.execute(sql.SQL("SELECT last_value,is_called FROM {}").format(relation)).fetchone()
    return last + int(called)


def export_bundle(conn, directory):
    secure_directory(directory, create=True)
    manifest = {"format": 2, "tables": {}}
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        set_format(conn)
        manifest["collation"] = database_collation(conn)
        for table in TABLES:
            if table == "local_identities":
                names = IDENTITY_COLUMNS
                query = sql.SQL(ID_QUERY)
                size = conn.execute("SELECT count(*) FROM auth.users").fetchone()[0]
            else:
                names = columns(conn, table)
                if not names:
                    raise RuntimeError(f"Missing source table {table}")
                query = select_rows(table, names)
                size = conn.execute(sql.SQL("SELECT count(*) FROM public.{}").format(sql.Identifier(table))).fetchone()[0]
            with write_private(directory / f"{table}.csv") as output:
                checksum = copy_out(conn, query, output)
            manifest["tables"][table] = {
                "columns": names, "rows": size, "sha256": checksum,
                "next_id": None if table == "local_identities" else next_value(conn, table),
            }
    with write_private(directory / "manifest.json") as output:
        output.write(json.dumps(manifest, sort_keys=True, indent=2).encode("utf-8"))
    return manifest


def read_private(path):
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"Missing regular file {path.name}")
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise RuntimeError(f"Bundle file {path.name} must be readable only by its owner")
    return path.open("rb")


def check_destination(conn, table, entry):
    names = IDENTITY_COLUMNS if table == "local_identities" else columns(conn, table)
    if not names or set(entry["columns"]) != set(names):
        raise RuntimeError(f"Column mismatch for {table}")
    checksum = copy_out(conn, select_rows(table, entry["columns"]))
    size = conn.execute(sql.SQL("SELECT count(*) FROM public.{}").format(sql.Identifier(table))).fetchone()[0]
    if size != entry["rows"] or checksum != entry["sha256"]:
        raise RuntimeError(f"Content or count differs for {table}")


def import_table(conn, directory, table, entry):
    names = IDENTITY_COLUMNS if table == "local_identities" else columns(conn, table)
    if not names or set(names) != set(entry["columns"]) or len(names) != len(entry["columns"]):
        raise RuntimeError(f"Column mismatch for {table}")
    digest = sha256()
    statement = sql.SQL("COPY public.{} ({}) FROM STDIN WITH (FORMAT CSV, ENCODING 'UTF8')").format(
        sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, entry["columns"])),
    )
    with read_private(directory / f"{table}.csv") as source, conn.cursor().copy(statement) as dest:
        while block := source.read(1024 * 1024):
            digest.update(block)
            dest.write(block)
    if digest.hexdigest() != entry["sha256"]:
        raise RuntimeError(f"Incoming file checksum differs for {table}")
    sequence = lookup_sequence(conn, table)
    if sequence:
        maximum = conn.execute(sql.SQL("SELECT coalesce(max(id),0) FROM public.{}")
                               .format(sql.Identifier(table))).fetchone()[0]
        start = max(maximum + 1, entry["next_id"] or 1)
        conn.execute(sql.SQL("ALTER SEQUENCE {} RESTART WITH {}").format(
            sql.Identifier(*sequence.split(".")), sql.Literal(start),
        ))


def import_bundle(conn, directory, *, dry_run=False):
    secure_directory(directory)
    with read_private(directory / "manifest.json") as handle:
        raw = handle.read()
    digest = sha256(raw).hexdigest()
    manifest = json.loads(raw)
    if manifest["format"] != 2 or set(manifest["tables"]) != set(TABLES):
        raise RuntimeError("Unexpected manifest format or table list")
    with conn.transaction(force_rollback=dry_run):
        set_format(conn)
        collation = database_collation(conn)
        if any(collation[key] != manifest["collation"][key] for key in ("provider", "name")):
            raise RuntimeError("Destination collation provider or locale differs from the source")
        conn.execute("SELECT pg_advisory_xact_lock(8127, 10)")
        conn.execute("CREATE TABLE IF NOT EXISTS migrations.legacy_import (digest text PRIMARY KEY)")
        previous = conn.execute("SELECT digest FROM migrations.legacy_import").fetchone()
        if previous and previous[0] != digest:
            raise RuntimeError("This database already has a different legacy import")
        for table in TABLES:
            entry = manifest["tables"][table]
            if not previous:
                target = sql.Identifier(table)
                conn.execute(sql.SQL("LOCK TABLE public.{} IN ACCESS EXCLUSIVE MODE").format(target))
                if conn.execute(sql.SQL("SELECT 1 FROM public.{} LIMIT 1").format(target)).fetchone():
                    raise RuntimeError(f"Import requires empty target table {table}")
                changed_trigger = conn.execute(
                    "SELECT 1 FROM pg_trigger WHERE tgrelid = to_regclass(%s) AND tgname='business_changed'",
                    (f"public.{table}",),
                ).fetchone()
                if changed_trigger:
                    conn.execute(sql.SQL("ALTER TABLE public.{} DISABLE TRIGGER business_changed").format(target))
                import_table(conn, directory, table, entry)
                if changed_trigger:
                    conn.execute(sql.SQL("ALTER TABLE public.{} ENABLE TRIGGER business_changed").format(target))
            check_destination(conn, table, entry)
        if conn.execute(
            "SELECT 1 FROM public.app_users GROUP BY lower(email) HAVING count(*) > 1"
        ).fetchone():
            raise RuntimeError("Legacy email normalization would result in duplicate accounts")
        if not previous:
            conn.execute("INSERT INTO migrations.legacy_import VALUES (%s)", (digest,))
        return {
            "tables": len(TABLES),
            "source_collation_version": manifest["collation"]["version"],
            "target_collation_version": collation["version"],
            "profiles_requiring_reset": conn.execute(
                "SELECT count(*) FROM public.app_users u JOIN public.local_identities i USING(id) "
                "WHERE u.is_active AND i.password_hash IS NULL"
            ).fetchone()[0],
            "orphan_identities": conn.execute(
                "SELECT count(*) FROM public.local_identities i LEFT JOIN public.app_users u USING(id) WHERE u.id IS NULL"
            ).fetchone()[0],
        }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("export", "verify", "import"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--approved-live-export", action="store_true")
    args = parser.parse_args()
    if args.operation == "export":
        if not args.approved_live_export:
            parser.error("Export requires explicit approval and a frozen, read-only source")
        conninfo = os.environ["LEGACY_SOURCE_URL"]
    else:
        conninfo = os.environ["DATABASE_URL"]
    options = {"sslmode": "verify-full", "gssencmode": "disable"} if args.operation == "export" else connection_options()
    try:
        with psycopg.connect(conninfo, autocommit=True, **options) as conn:
            if args.operation == "export":
                if not conn.pgconn.ssl_in_use:
                    parser.exit(1, "Export requires a TLS-verified connection to the legacy database.\n")
                manifest = export_bundle(conn, args.directory.absolute())
                print(f"Exported {len(manifest['tables'])} tables")
            else:
                print(json.dumps(import_bundle(conn, args.directory.absolute(), dry_run=args.operation == "verify")))
    except psycopg.Error as exc:
        parser.exit(1, f"Database operation failed (SQLSTATE {exc.sqlstate or 'connection'}). No row values shown.\n")


if __name__ == "__main__":
    main()
