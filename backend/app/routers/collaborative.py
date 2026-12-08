from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from app.core.auth import AuthenticatedUser, BusinessEditorUser
from app.core.db import response_single
from app.core.errors import bad_request, forbidden, not_found
from app.core.repository import insert_with_identity, repository
from app.core.postgres import execute

router = APIRouter(prefix="/boards", tags=["collaborative boards"])

BOARD_TABLES: dict[str, tuple[str, ...]] = {
    "drink-refill": ("dtable_rows", "dtable_locks"),
    "meal-drink": ("mdtable_rows", "mdtable_columns", "mdtable_cells", "mdtable_locks"),
    "meal-food": ("mftable_sections", "mftable_rows", "mftable_containers"),
    "inventory": ("mtable_rows",),
}

RESOURCE_TABLES = {
    "d-rows": "dtable_rows",
    "md-rows": "mdtable_rows",
    "md-columns": "mdtable_columns",
    "md-cells": "mdtable_cells",
    "mf-sections": "mftable_sections",
    "mf-rows": "mftable_rows",
    "mf-containers": "mftable_containers",
    "m-rows": "mtable_rows",
}

RESOURCE_BOARDS = {
    "d-rows": "drink-refill",
    "md-rows": "meal-drink",
    "md-columns": "meal-drink",
    "md-cells": "meal-drink",
    "mf-sections": "meal-food",
    "mf-rows": "meal-food",
    "mf-containers": "meal-food",
    "m-rows": "inventory",
}

WRITE_FIELDS: dict[str, set[str]] = {
    "d-rows": {"store_id", "scope", "item_name", "max_quantity", "requested_quantity", "note", "status", "sort_order"},
    "md-rows": {"floor_group", "booth_type", "booth", "custom_booth", "sort_order"},
    "md-columns": {"floor_group", "title", "sort_order"},
    "md-cells": {"row_id", "column_id", "value"},
    "mf-sections": {"store_id", "store_name", "sort_order"},
    "mf-rows": {"section_id", "icon", "item_name", "subtext", "note", "sort_order"},
    "mf-containers": {"row_id", "name", "container_type", "quantity", "sort_order"},
    "m-rows": {"store_id", "product_id", "expected_quantity", "actual_quantity", "note", "is_confirmed", "sort_order"},
}

SOFT_DELETE_RESOURCES = {"d-rows", "md-rows", "md-columns", "mf-sections", "mf-rows", "mf-containers", "m-rows"}
POSTGRES_INTEGER_MAX = 2_147_483_647
BOARD_STORE_FIELDS = {"mf-sections": "store_id", "m-rows": "store_id", "md-rows": "booth"}
REFILL_LOCK_FIELDS = {
    "item_name": ("name", ""),
    "max_quantity": ("max_quantity", 0),
    "requested_quantity": ("requested_quantity", 0),
    "note": ("note", ""),
    "status": ("status", "pending"),
}
IMMUTABLE_FIELDS = {
    "d-rows": {"store_id", "scope"},
    "md-rows": {"floor_group"},
    "md-columns": {"floor_group"},
    "md-cells": {"row_id", "column_id"},
    "mf-sections": set(),
    "mf-rows": {"section_id"},
    "mf-containers": {"row_id"},
    "m-rows": set(),
}
CREATE_REQUIRED_FIELDS = {
    "d-rows": {"store_id", "scope"},
    "md-rows": {"floor_group"},
    "md-columns": {"floor_group"},
    "md-cells": {"row_id", "column_id"},
    "mf-rows": {"section_id"},
    "mf-containers": {"row_id"},
    "m-rows": {"store_id", "product_id"},
}


class ResourcePayload(BaseModel):
    values: dict[str, Any]


class ReorderItem(BaseModel):
    id: int
    sort_order: int = Field(ge=0)


class ReorderPayload(BaseModel):
    items: list[ReorderItem]


class LockPayload(BaseModel):
    store_id: int | None = None
    scope: Literal["drink", "consumable"] | None = None
    floor_group: Literal["first", "second", "third"] | None = None
    column_key: str
    is_locked: bool


class ClearPayload(BaseModel):
    store_id: int | None = None
    scope: Literal["drink", "consumable"] | None = None
    floor_group: Literal["first", "second", "third"] | None = None


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _board(key: str) -> dict:
    if key not in BOARD_TABLES:
        raise not_found("Board not found")
    response = repository.table("shared_boards").select("id,key,revision,updated_at").eq("key", key).maybe_single().execute()
    data = getattr(response, "data", None)
    if not data:
        raise not_found("Board not found")
    return data


def _resource(resource: str, key: str | None = None) -> tuple[str, str]:
    table = RESOURCE_TABLES.get(resource)
    board_key = RESOURCE_BOARDS.get(resource)
    if not table or not board_key or (key is not None and board_key != key):
        raise not_found("Board resource not found")
    return table, board_key


def _row(table: str, row_id: int) -> dict:
    response = repository.table(table).select("*").eq("id", row_id).maybe_single().execute()
    data = getattr(response, "data", None)
    if not data:
        raise not_found("Row not found")
    return data


def _active_rows(table: str, board_id: int, store_ids: list[int] | None = None) -> list[dict]:
    if store_ids == []:
        return []
    query = repository.table(table).select("*").eq("board_id", board_id)
    if store_ids is not None:
        query = query.in_("store_id", store_ids)
    if table != "mdtable_cells" and table not in {"dtable_locks", "mdtable_locks"}:
        query = query.is_("deleted_at", "null")
    if table not in {"mdtable_cells", "dtable_locks", "mdtable_locks"}:
        query = query.order("sort_order")
    query = query.order("id")
    return getattr(query.execute(), "data", None) or []


def _meal_drink_cell_row(board_id: int, values: dict) -> dict:
    row_id, column_id = (values.get(key) for key in ("row_id", "column_id"))
    if any(type(id_) is not int or id_ <= 0 for id_ in (row_id, column_id)):
        raise bad_request("Meal drink cell coordinates are required")
    row = _row("mdtable_rows", row_id)
    column = _row("mdtable_columns", column_id)
    if any(item["board_id"] != board_id or item.get("deleted_at") for item in (row, column)):
        raise not_found("Row or column not found")
    if row["floor_group"] != column["floor_group"]:
        raise bad_request("Row and column must share a floor")
    return row


def _allowed_store_ids(
    current_user: AuthenticatedUser, *, edit: bool = True, require_view: bool = False,
) -> list[int] | None:
    if current_user.role_code in {"admin", "leader"}:
        return None
    query = (
        repository.table("user_store_assignments")
        .select("store_id")
        .eq("user_id", current_user.auth_user_id)
        .eq("can_edit" if edit else "can_view", True)
    )
    if edit and require_view:
        query = query.eq("can_view", True)
    response = query.execute()
    return [int(item["store_id"]) for item in (getattr(response, "data", None) or [])]


def _require_store_edit(
    current_user: AuthenticatedUser, store_id: int | None, *, require_view: bool = False,
) -> None:
    if current_user.role_code in {"admin", "leader"}:
        return
    allowed = _allowed_store_ids(current_user, require_view=require_view)
    if store_id is None or allowed is None or store_id not in allowed:
        raise forbidden("Assigned store edit permission is required")


def _section_store(section_id: int) -> int | None:
    section = _row("mftable_sections", section_id)
    if section.get("deleted_at"):
        raise not_found("Section not found")
    return int(section["store_id"]) if section.get("store_id") is not None else None


def _resource_store(resource: str, values: dict, existing: dict | None = None, *, cell_row: dict | None = None) -> int | None:
    source = {**(existing or {}), **values}
    if resource in {"d-rows", "mf-sections", "m-rows"}:
        value = source.get("store_id")
        return int(value) if value is not None else None
    if resource == "mf-rows":
        return _section_store(int(source["section_id"]))
    if resource == "mf-containers":
        row = _row("mftable_rows", int(source["row_id"]))
        if row.get("deleted_at"):
            raise not_found("Parent row not found")
        return _section_store(int(row["section_id"]))
    if resource in {"md-rows", "md-cells"}:
        if resource == "md-cells":
            row = cell_row if cell_row is not None else _row("mdtable_rows", int(source["row_id"]))
        else:
            row = source
        booth = "その他" if row.get("booth") == "その他" else row.get("booth")
        store = repository.table("stores").select("id").eq("name", booth).maybe_single().execute()
        data = getattr(store, "data", None)
        return int(data["id"]) if data else None
    return None


def _validate_values(resource: str, values: dict[str, Any], *, create: bool) -> dict[str, Any]:
    unknown = set(values) - WRITE_FIELDS[resource]
    if unknown:
        raise bad_request(f"Unsupported fields: {', '.join(sorted(unknown))}")
    if not values:
        raise bad_request("No values were supplied")
    if create and not CREATE_REQUIRED_FIELDS.get(resource, set()).issubset(values):
        raise bad_request("A required row relationship is missing")
    if not create and any(key in values for key in IMMUTABLE_FIELDS[resource]):
        raise bad_request("Relationship fields cannot be changed")
    if "status" in values and values["status"] not in {"pending", "out_of_stock", "completed"}:
        raise bad_request("Invalid restock status")
    for name in {"item_name", "note", "booth", "custom_booth", "booth_type", "floor_group", "title",
                 "scope", "status", "container_type", "name", "icon", "subtext", "store_name", "value"} & values.keys():
        if not isinstance(values[name], str) or len(values[name]) > 10_000 or "\x00" in values[name]:
            raise bad_request(f"Invalid text value for {name}")
    for name in {"store_id", "section_id", "row_id", "column_id", "product_id"} & values.keys():
        if name == "store_id" and resource == "mf-sections" and values[name] is None:
            continue
        if type(values[name]) is not int or not 0 < values[name] < 2**63:
            raise bad_request(f"Invalid identifier for {name}")
    if "is_confirmed" in values and type(values["is_confirmed"]) is not bool:
        raise bad_request("Invalid confirmation status")
    if "container_type" in values and values["container_type"] not in {"insulated_box", "food_warmer", "register"}:
        raise bad_request("Invalid container type")
    for field in {"max_quantity", "requested_quantity", "quantity", "expected_quantity", "actual_quantity", "sort_order"} & set(values):
        if (
            isinstance(values[field], bool)
            or not isinstance(values[field], int)
            or not 0 <= values[field] <= POSTGRES_INTEGER_MAX
        ):
            raise bad_request(f"{field} must be an integer between 0 and {POSTGRES_INTEGER_MAX}")
    return values


def _empty_unassigned_section(existing: dict) -> bool:
    rows = repository.table("mftable_rows").select("id").eq("section_id", existing["id"]).limit(1).execute()
    return not rows.data


def _require_write(
    current_user: AuthenticatedUser, resource: str, values: dict, existing: dict | None = None,
    *, cell_row: dict | None = None, board_id: int | None = None,
) -> None:
    if current_user.role_code not in {"admin", "leader", "sub_leader"}:
        raise forbidden()
    if resource == "md-cells" and cell_row is not None and current_user.role_code in {"admin", "leader"}:
        return
    if resource == "md-columns" and current_user.role_code == "sub_leader":
        raise forbidden("Only admin or leader can change table structure")
    store_id = _resource_store(resource, values, existing, cell_row=cell_row)
    _require_store_edit(current_user, store_id, require_view=True)
    store_field = BOARD_STORE_FIELDS.get(resource)
    if (current_user.role_code == "sub_leader" and existing
            and store_field is not None and store_field in values and values[store_field] != existing.get(store_field)):
        original_store_id = _resource_store(resource, {}, existing)
        assigning_empty_section = (
            resource == "mf-sections" and original_store_id is None and _empty_unassigned_section(existing)
        )
        if original_store_id != store_id and not assigning_empty_section:
            _require_store_edit(current_user, original_store_id, require_view=True)
    if current_user.role_code == "sub_leader" and resource == "d-rows":
        columns = [column for field, (column, default) in REFILL_LOCK_FIELDS.items()
                   if field in values and (existing is not None or values[field] != default)]
        if columns:
            row_board = existing["board_id"] if existing is not None else board_id
            scope = (existing if existing is not None else values)["scope"]
            locked = (
                repository.table("dtable_locks").select("column_key")
                .eq("board_id", row_board).eq("store_id", store_id)
                .eq("scope", scope).eq("is_locked", True).in_("column_key", columns).execute()
            )
            if locked.data:
                raise forbidden("The edited column is locked")
    if current_user.role_code == "sub_leader" and existing:
        if resource == "md-rows" and ({"booth", "custom_booth"} & set(values)):
            response = (
                repository.table("mdtable_locks").select("id")
                .eq("board_id", existing["board_id"]).eq("floor_group", existing["floor_group"])
                .eq("column_key", "booth").eq("is_locked", True).maybe_single().execute()
            )
            if getattr(response, "data", None):
                raise forbidden("The booth column is locked")
        if resource == "m-rows" and existing.get("is_confirmed"):
            raise forbidden("Confirmed inventory rows cannot be edited")
    if resource == "m-rows" and "is_confirmed" in values and values["is_confirmed"] != (existing or {}).get("is_confirmed", False):
        if current_user.role_code not in {"admin", "leader"}:
            raise forbidden("Only admin or leader can confirm inventory")


def mark_edit_barrier(board_id: int, scope: str) -> None:
    execute(
        "INSERT INTO board_edit_barriers (board_id, scope, generation) "
        "VALUES (%s, %s, nextval('board_edit_generation')) "
        "ON CONFLICT (board_id,scope) DO UPDATE SET generation=excluded.generation",
        (board_id, scope),
    )


def _snapshot(board: dict, user_id: str, reason: str) -> dict:
    state = {table: _active_rows(table, int(board["id"])) for table in BOARD_TABLES[board["key"]]}
    return response_single(
        repository.table("board_snapshots").insert({
            "board_id": board["id"], "revision": board["revision"], "reason": reason, "snapshot": state, "created_by": user_id,
        }).select("*").execute(),
        "Snapshot could not be created",
    )


def _inventory_replace(row: dict, user_id: str) -> None:
    if not row.get("is_confirmed"):
        return
    payload = {"quantity": row["actual_quantity"], "updated_by": user_id, "updated_at": _now()}
    existing = (
        repository.table("inventories").select("id")
        .eq("store_id", row["store_id"]).eq("product_id", row["product_id"])
        .maybe_single().execute()
    )
    data = getattr(existing, "data", None)
    if data:
        repository.table("inventories").update(payload).eq("id", data["id"]).execute()
    else:
        repository.table("inventories").insert({"store_id": row["store_id"], "product_id": row["product_id"], **payload}).execute()


@router.get("/{key}", response_model=None)
def read_board(
    key: str, current_user: AuthenticatedUser, after_revision: int | None = None, after_scope: str | None = None,
) -> dict | Response:
    board = _board(key)
    store_ids = _allowed_store_ids(current_user, edit=False)
    scope = None if store_ids is None else ",".join(map(str, sorted(store_ids)))
    if after_revision == board["revision"] and after_scope == scope:
        return Response(status_code=204, headers={"Cache-Control": "private, no-store"})
    tables = {
        table: _active_rows(table, int(board["id"]), store_ids if table in {
            "dtable_rows", "dtable_locks", "mtable_rows", "mftable_sections",
        } else None)
        for table in BOARD_TABLES[key]
    }
    if key == "meal-food":
        sections = {row["id"] for row in tables["mftable_sections"]}
        tables["mftable_rows"] = [row for row in tables["mftable_rows"] if row["section_id"] in sections]
        parents = {row["id"] for row in tables["mftable_rows"]}
        tables["mftable_containers"] = [row for row in tables["mftable_containers"] if row["row_id"] in parents]
    if key == "meal-drink":
        if store_ids is not None:
            stores = repository.table("stores").select("name").in_("id", store_ids).execute().data
            names = {store["name"] for store in stores}
            tables["mdtable_rows"] = [row for row in tables["mdtable_rows"] if row["booth"] in names]
        rows = {row["id"] for row in tables["mdtable_rows"]}
        columns = {row["id"] for row in tables["mdtable_columns"]}
        tables["mdtable_cells"] = [cell for cell in tables["mdtable_cells"]
                                 if cell["row_id"] in rows and cell["column_id"] in columns]
    snapshot = {"board": board, **tables}
    if scope is not None:
        snapshot["store_scope"] = scope
    return snapshot


@router.post("/{key}/{resource}", status_code=201)
def create_resource(key: str, resource: str, payload: ResourcePayload, current_user: BusinessEditorUser) -> dict:
    table, _ = _resource(resource, key)
    board = _board(key)
    values = _validate_values(resource, payload.values, create=True)
    if resource in {"md-rows", "md-columns"} and current_user.role_code == "sub_leader":
        raise forbidden("Only admin or leader can change table structure")
    if resource == "md-cells":
        cell_row = _meal_drink_cell_row(board["id"], values)
        _require_write(current_user, resource, values, cell_row=cell_row)
        values.update({"board_id": board["id"], "updated_by": current_user.auth_user_id, "updated_at": _now()})
        query = repository.table(table).upsert(values, on_conflict="row_id,column_id")
    else:
        _require_write(current_user, resource, values, board_id=board["id"])
        values.update({"board_id": board["id"], "created_by": current_user.auth_user_id, "updated_by": current_user.auth_user_id})
        query = repository.table(table).insert(values)
    created = response_single(query.select("*").execute(), "Row could not be created")
    if resource == "md-cells":
        mark_edit_barrier(board["id"], f"md-cells:{values['row_id']}:{values['column_id']}:value")
    if resource == "m-rows":
        _inventory_replace(created, current_user.auth_user_id)
    return created


@router.patch("/{key}/{resource}/{row_id}")
def update_resource(key: str, resource: str, row_id: int, payload: ResourcePayload, current_user: BusinessEditorUser) -> dict:
    table, _ = _resource(resource, key)
    board = _board(key)
    existing = _row(table, row_id)
    if int(existing["board_id"]) != int(board["id"]) or existing.get("deleted_at"):
        raise not_found("Row not found")
    values = _validate_values(resource, payload.values, create=False)
    if resource == "md-cells":
        cell_row = _meal_drink_cell_row(board["id"], existing)
        _require_write(current_user, resource, values, existing, cell_row=cell_row)
    else:
        _require_write(current_user, resource, values, existing)
    if resource == "mf-sections" and current_user.role_code == "sub_leader" and existing["store_id"] is None:
        values["store_name"] = _row("stores", values["store_id"])["name"]
    values.update({"updated_by": current_user.auth_user_id, "updated_at": _now()})
    query = repository.table(table).update(values).eq("id", row_id)
    store_field = BOARD_STORE_FIELDS.get(resource)
    if store_field and current_user.role_code == "sub_leader":
        original = existing[store_field]
        query = query.is_(store_field, "null") if original is None else query.eq(store_field, original)
    updated = response_single(query.select("*").execute(), "Row could not be updated")
    if resource == "m-rows" and any(
        updated[field] != existing[field] for field in ("store_id", "product_id", "actual_quantity", "is_confirmed")
    ):
        _inventory_replace(updated, current_user.auth_user_id)
    structural_fields = {"is_confirmed", "store_id", "booth", "container_type", "product_id"}
    if structural_fields & payload.values.keys():
        mark_edit_barrier(board["id"], f"{resource}:{row_id}")
    changed_record = f"{existing['row_id']}:{existing['column_id']}" if resource == "md-cells" else row_id
    for field in payload.values.keys() - structural_fields:
        mark_edit_barrier(board["id"], f"{resource}:{changed_record}:{field}")
    return updated


@router.delete("/{key}/{resource}/{row_id}")
def delete_resource(key: str, resource: str, row_id: int, current_user: AuthenticatedUser) -> dict:
    if current_user.role_code != "admin":
        raise forbidden("Only admin can delete rows")
    table, _ = _resource(resource, key)
    if resource not in SOFT_DELETE_RESOURCES:
        raise bad_request("This resource cannot be deleted")
    board = _board(key)
    existing = _row(table, row_id)
    if int(existing["board_id"]) != int(board["id"]):
        raise not_found("Row not found")
    result = response_single(
        repository.table(table).update({"deleted_at": _now(), "deleted_by": current_user.auth_user_id, "updated_by": current_user.auth_user_id, "updated_at": _now()})
        .eq("id", row_id).select("*").execute(), "Row could not be deleted",
    )
    mark_edit_barrier(board["id"], f"{resource}:{row_id}")
    return result


@router.put("/{key}/{resource}/order")
def reorder_resource(key: str, resource: str, payload: ReorderPayload, current_user: BusinessEditorUser) -> dict:
    table, _ = _resource(resource, key)
    board = _board(key)
    for item in payload.items:
        existing = _row(table, item.id)
        if int(existing["board_id"]) != int(board["id"]):
            raise not_found("Row not found")
        _require_write(current_user, resource, {}, existing)
    for item in payload.items:
        repository.table(table).update({"sort_order": item.sort_order, "updated_by": current_user.auth_user_id, "updated_at": _now()}).eq("id", item.id).execute()
    return {"ok": True}


@router.put("/{key}/lock")
def update_lock(key: str, payload: LockPayload, current_user: AuthenticatedUser) -> dict:
    if current_user.role_code not in {"admin", "leader"}:
        raise forbidden("Only admin or leader can change locks")
    board = _board(key)
    if key == "drink-refill":
        if payload.store_id is None or payload.scope is None or payload.column_key not in {"status", "name", "max_quantity", "requested_quantity", "note"}:
            raise bad_request("Invalid drink table lock")
        values = {"board_id": board["id"], "store_id": payload.store_id, "scope": payload.scope, "column_key": payload.column_key}
        table = "dtable_locks"
        conflict = "board_id,store_id,scope,column_key"
    elif key == "meal-drink":
        if payload.floor_group is None or payload.column_key != "booth":
            raise bad_request("Invalid meal drink lock")
        values = {"board_id": board["id"], "floor_group": payload.floor_group, "column_key": payload.column_key}
        table = "mdtable_locks"
        conflict = "board_id,floor_group,column_key"
    else:
        raise bad_request("This board has no shared locks")
    values.update({"is_locked": payload.is_locked, "updated_by": current_user.auth_user_id, "updated_at": _now()})
    result = response_single(repository.table(table).upsert(values, on_conflict=conflict).select("*").execute(), "Lock could not be saved")
    scope = f"store:{payload.store_id}:{payload.scope}" if key == "drink-refill" else f"floor:{payload.floor_group}"
    mark_edit_barrier(board["id"], scope)
    return result


@router.post("/{key}/actions/clear")
def clear_board(key: str, payload: ClearPayload, current_user: AuthenticatedUser) -> dict:
    if current_user.role_code != "admin":
        raise forbidden("Only admin can clear a board")
    board = _board(key)
    snapshot = _snapshot(board, current_user.auth_user_id, "clear")
    common = {"updated_by": current_user.auth_user_id, "updated_at": _now()}
    if key == "drink-refill":
        if payload.store_id is None or payload.scope is None:
            raise bad_request("Store and scope are required")
        repository.table("dtable_rows").update({**common, "status": "pending", "requested_quantity": 0, "note": ""}).eq("board_id", board["id"]).eq("store_id", payload.store_id).eq("scope", payload.scope).is_("deleted_at", "null").execute()
    elif key == "meal-drink":
        if payload.floor_group is None:
            raise bad_request("Floor group is required")
        row_ids = [row["id"] for row in _active_rows("mdtable_rows", int(board["id"])) if row["floor_group"] == payload.floor_group]
        if row_ids:
            repository.table("mdtable_cells").update({**common, "value": ""}).eq("board_id", board["id"]).in_("row_id", row_ids).execute()
    elif key == "inventory":
        repository.table("mtable_rows").update({**common, "actual_quantity": 0, "note": "", "is_confirmed": False}).eq("board_id", board["id"]).is_("deleted_at", "null").execute()
    elif key == "meal-food":
        repository.table("mftable_rows").update({**common, "note": ""}).eq("board_id", board["id"]).is_("deleted_at", "null").execute()
        repository.table("mftable_containers").update({**common, "quantity": 0}).eq("board_id", board["id"]).is_("deleted_at", "null").execute()
    else:
        raise bad_request("Unsupported board")
    scope = "all"
    if key == "drink-refill":
        scope = f"store:{payload.store_id}:{payload.scope}"
    elif key == "meal-drink":
        scope = f"floor:{payload.floor_group}"
    mark_edit_barrier(board["id"], scope)
    return {"ok": True, "snapshot_id": snapshot["id"]}


@router.get("/{key}/snapshots")
def list_snapshots(key: str, current_user: AuthenticatedUser) -> list[dict]:
    if current_user.role_code != "admin":
        raise forbidden("Only admin can view snapshots")
    board = _board(key)
    response = repository.table("board_snapshots").select("id,reason,created_at,created_by").eq("board_id", board["id"]).order("created_at", desc=True).limit(50).execute()
    return getattr(response, "data", None) or []


@router.post("/{key}/snapshots/{snapshot_id}/restore")
def restore_snapshot(key: str, snapshot_id: int, current_user: AuthenticatedUser) -> dict:
    if current_user.role_code != "admin":
        raise forbidden("Only admin can restore snapshots")
    board = _board(key)
    response = repository.table("board_snapshots").select("snapshot").eq("id", snapshot_id).eq("board_id", board["id"]).maybe_single().execute()
    data = getattr(response, "data", None)
    if not data:
        raise not_found("Snapshot not found")
    _snapshot(board, current_user.auth_user_id, "before_restore")
    for table, rows in data["snapshot"].items():
        if table not in BOARD_TABLES[key]:
            continue
        snapshot_ids = {int(row["id"]) for row in rows}
        removed = [current["id"] for current in _active_rows(table, int(board["id"]))
                   if current["id"] not in snapshot_ids]
        if removed:
            query = repository.table(table)
            if table in {"mdtable_cells", "dtable_locks", "mdtable_locks"}:
                query.delete()
            else:
                query.update({"deleted_at": _now(), "deleted_by": current_user.auth_user_id,
                              "updated_by": current_user.auth_user_id, "updated_at": _now()})
            query.eq("board_id", board["id"]).in_("id", removed).execute()
        for saved_row in rows:
            row = dict(saved_row)
            row_id = row.pop("id")
            row.pop("created_at", None)
            row.pop("difference", None)
            row.update({"updated_by": current_user.auth_user_id, "updated_at": _now()})
            if table not in {"mdtable_cells", "dtable_locks", "mdtable_locks"}:
                row.update({"deleted_at": None, "deleted_by": None})
            restored = repository.table(table).update(row).eq("id", row_id).eq("board_id", board["id"]).execute().data
            if not restored and table in {"mdtable_cells", "dtable_locks", "mdtable_locks"}:
                # A prior restore may have removed a row added after that snapshot.
                row["id"] = row_id
                if "created_at" in saved_row:
                    row["created_at"] = saved_row["created_at"]
                insert_with_identity(table, row)
            if restored and table == "mtable_rows":
                _inventory_replace(restored[0], current_user.auth_user_id)
    mark_edit_barrier(board["id"], "all")
    return {"ok": True}
