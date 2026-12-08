"""Parameterized PostgreSQL operations supporting the existing business projections."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from psycopg import sql
from psycopg.types.json import Jsonb

from app.core.postgres import execute

TABLES = frozenset("""
    app_roles app_users audit_logs stores products user_store_assignments inventories
    inventory_checks meal_reports restock_reports shared_boards board_snapshots dtable_rows
    dtable_locks mdtable_cells mdtable_columns mdtable_locks mdtable_rows mftable_containers
    mftable_rows mftable_sections mtable_rows
""".split())
RELATION_KEYS = {
    "role": ("app_roles", "role_id"),
    "store": ("stores", "store_id"),
    "product": ("products", "product_id"),
    "reporter": ("app_users", "reported_by"),
    "requested_by_user": ("app_users", "requested_by"),
    "completed_by_user": ("app_users", "completed_by"),
    "checker": ("app_users", "checked_by"),
}
JSON_FIELDS = {"snapshot", "before_data", "after_data"}
PROJECTION = re.compile(r"(\w+):\w+(?:!\w+)?\(([\w,]+)\)|\*|\w+")


def columns(names: list[str]) -> sql.Composed:
    return sql.SQL(", ").join(map(sql.Identifier, names))


def json_value(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


def parameter(name: str, value: Any) -> Any:
    return Jsonb(value) if name in JSON_FIELDS and value is not None else value


@dataclass(frozen=True)
class Result:
    data: list[dict] | dict | None


class Query:
    def __init__(self, name: str) -> None:
        if name not in TABLES:
            raise ValueError("Unknown repository table")
        self.name = sql.Identifier(name)
        self.action = "select"
        self.projection = "*"
        self.payload = {}
        self.conflict_columns = []
        self.filters = []
        self.params = []
        self.sort = []
        self.row_limit = None
        self.offset = 0
        self.single = False

    def select(self, projection: str) -> "Query":
        self.projection = projection
        return self

    def insert(self, payload: dict) -> "Query":
        self.action = "insert"
        self.payload = payload
        return self

    def upsert(self, payload: dict, *, on_conflict: str) -> "Query":
        self.insert(payload)
        self.conflict_columns = on_conflict.split(",")
        return self

    def update(self, payload: dict) -> "Query":
        self.action = "update"
        self.payload = payload
        return self

    def delete(self) -> "Query":
        self.action = "delete"
        return self

    def eq(self, column: str, value: Any) -> "Query":
        if value is None:
            return self.is_(column, "null")
        self.filters.append(sql.SQL("{} = %s").format(sql.Identifier(column)))
        self.params.append(value)
        return self

    def is_(self, column: str, value: str) -> "Query":
        if value != "null":
            raise ValueError("Only NULL predicates are supported")
        self.filters.append(sql.SQL("{} IS NULL").format(sql.Identifier(column)))
        return self

    def in_(self, column: str, values: list) -> "Query":
        if not values:
            self.filters.append(sql.SQL("false"))
            return self
        placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in values)
        self.filters.append(sql.SQL("{} IN ({})").format(sql.Identifier(column), placeholders))
        self.params.extend(values)
        return self

    def order(self, column: str, *, desc: bool = False) -> "Query":
        self.sort.append(sql.SQL("{} {}").format(sql.Identifier(column), sql.SQL("DESC" if desc else "ASC")))
        return self

    def limit(self, count: int) -> "Query":
        self.row_limit = count
        return self

    def range(self, start: int, end: int) -> "Query":
        self.offset = start
        return self.limit(end - start + 1)

    def maybe_single(self) -> "Query":
        self.single = True
        return self.limit(2)

    def _where(self) -> sql.Composable:
        if not self.filters:
            return sql.SQL("")
        return sql.SQL(" WHERE ") + sql.SQL(" AND ").join(self.filters)

    def _mutation(self) -> tuple[sql.Composable, list]:
        values = [parameter(name, value) for name, value in self.payload.items()]
        if self.action == "insert":
            names = columns(list(self.payload))
            placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in values)
            query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(self.name, names, placeholders)
            if self.conflict_columns:
                updates = [
                    sql.SQL("{0} = excluded.{0}").format(sql.Identifier(name))
                    for name in self.payload if name not in self.conflict_columns
                ]
                query += sql.SQL(" ON CONFLICT ({}) DO UPDATE SET {}").format(
                    columns(self.conflict_columns), sql.SQL(", ").join(updates)
                )
        elif self.action == "update":
            assignments = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(name)) for name in self.payload)
            query = sql.SQL("UPDATE {} SET {}").format(self.name, assignments) + self._where()
        else:
            query = sql.SQL("DELETE FROM {}").format(self.name) + self._where()
        return query + sql.SQL(" RETURNING *"), values + self.params

    def _projection(self) -> sql.Composable:
        fields = []
        for match in PROJECTION.finditer(self.projection):
            alias, related_columns = match.groups()
            if alias is None:
                name = match.group()
                fields.append(sql.SQL("source.*") if name == "*" else sql.Identifier("source", name))
                continue
            table, foreign_key = RELATION_KEYS[alias]
            fields.append(sql.SQL(
                "(SELECT row_to_json(related) FROM (SELECT {} FROM {} WHERE id = source.{}) related) AS {}"
            ).format(columns(related_columns.split(",")), sql.Identifier(table),
                     sql.Identifier(foreign_key), sql.Identifier(alias)))
        return sql.SQL(", ").join(fields)

    def execute(self) -> Result:
        if self.action == "select":
            query = sql.SQL("SELECT {} FROM {} source").format(self._projection(), self.name) + self._where()
            params = list(self.params)
            if self.sort:
                query += sql.SQL(" ORDER BY ") + sql.SQL(", ").join(self.sort)
            if self.row_limit is not None:
                query += sql.SQL(" LIMIT %s OFFSET %s")
                params.extend((self.row_limit, self.offset))
        else:
            mutation, params = self._mutation()
            query = sql.SQL("WITH source AS ({}) SELECT {} FROM source").format(mutation, self._projection())
        data = [{name: json_value(value) for name, value in row.items()} for row in execute(query, params)]
        if not self.single:
            return Result(data)
        if len(data) > 1:
            raise RuntimeError("Expected at most one database row")
        return Result(data[0] if data else None)


class Repository:
    @staticmethod
    def table(name: str) -> Query:
        return Query(name)


repository = Repository()


def insert_with_identity(name: str, row: dict) -> None:
    if name not in {"mdtable_cells", "dtable_locks", "mdtable_locks"}:
        raise ValueError("Explicit identity is only allowed for restorable board rows")
    placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in row)
    execute(sql.SQL("INSERT INTO {} ({}) OVERRIDING SYSTEM VALUE VALUES ({})").format(
        sql.Identifier(name), columns(list(row)), placeholders,
    ), tuple(parameter(field, value) for field, value in row.items()))
