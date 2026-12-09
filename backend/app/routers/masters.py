from fastapi import APIRouter

from app.core.auth import AuthenticatedUser
from app.schemas.business import ProductCategory, ProductRead, StoreRead
from app.core.repository import repository

router = APIRouter(tags=["masters"])

STORE_SELECT = (
    "id,name,store_type,is_active,drink_refill_visible,"
    "drink_refill_sort_order,created_at,updated_at"
)
PRODUCT_SELECT = "id,name,category,unit,is_active,created_at,updated_at"


@router.get("/stores", response_model=list[StoreRead])
def read_stores(_: AuthenticatedUser) -> list[dict]:
    return (
        repository.table("stores")
        .select(STORE_SELECT)
        .eq("is_active", True)
        .order("name")
        .execute()
        .data
        or []
    )


@router.get("/products", response_model=list[ProductRead])
def read_products(_: AuthenticatedUser, category: ProductCategory | None = None) -> list[dict]:
    query = repository.table("products").select(PRODUCT_SELECT).eq("is_active", True)
    if category:
        query = query.eq("category", category)
    return query.order("category").order("name").execute().data or []
