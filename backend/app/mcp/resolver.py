from typing import Any, Dict, List, Optional
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.customer import Customer
from app.models.expense import ExpenseCategory
from app.models.farm import Farm
from app.models.product import Product
from app.models.supplier import Supplier
from app.services.expense_service import expense_service


class EntityResolutionError(Exception):
    """Raised when an entity reference is missing or ambiguous (never auto-creates)."""

    def __init__(
        self,
        *,
        kind: str,  # "not_found" | "ambiguous" | "inactive" | "invalid"
        entity_type: str,
        query: str,
        message: str,
        candidates: Optional[List[Dict[str, Any]]] = None,
    ):
        super().__init__(message)
        self.kind = kind
        self.entity_type = entity_type
        self.query = query
        self.message = message
        self.candidates = candidates or []

    def to_dict(self) -> Dict[str, Any]:
        return {
            "error_type": self.kind,
            "entity_type": self.entity_type,
            "query": self.query,
            "message": self.message,
            "candidates": self.candidates,
        }


def _strip_page_prefix(raw: str) -> Optional[str]:
    s = raw.strip()
    lower = s.lower()
    for prefix in ("page no.", "page no", "page#", "page ", "p.", "pg.", "pg ", "#"):
        if lower.startswith(prefix):
            rest = s[len(prefix):].strip()
            if rest:
                return rest
    return None


def _customer_candidate(c: Customer) -> Dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "customer_code": c.customer_code,
        "physical_page_number": c.physical_page_number,
        "phone": c.phone,
        "current_balance": round(float(c.current_balance or 0.0), 2),
        "status": c.status,
    }


def _product_candidate(p: Product) -> Dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "product_code": p.product_code,
        "barcode": p.barcode,
        "unit": p.unit,
        "selling_price": float(p.selling_price or 0.0),
        "current_stock": float(p.current_stock or 0.0),
        "product_type": p.product_type,
        "status": p.status,
    }


def _supplier_candidate(s: Supplier) -> Dict[str, Any]:
    return {
        "id": s.id,
        "name": s.name,
        "supplier_code": s.supplier_code,
        "company_name": s.company_name,
        "phone": s.phone,
        "current_balance": round(float(s.current_balance or 0.0), 2),
        "status": s.status,
    }


def _category_candidate(c: ExpenseCategory) -> Dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "status": c.status,
    }


def _farm_candidate(f: Farm) -> Dict[str, Any]:
    return {
        "id": f.id,
        "name": f.name,
        "code": f.code,
        "status": f.status,
    }


async def resolve_customer(
    db: AsyncSession, ref: str, *, require_active: bool = True
) -> Customer:
    q = (ref or "").strip()
    if not q:
        raise EntityResolutionError(
            kind="invalid",
            entity_type="customer",
            query=ref,
            message="Customer reference cannot be empty.",
        )

    # 1. Exact UUID
    by_id = (await db.execute(select(Customer).where(Customer.id == q))).scalar_one_or_none()
    if by_id:
        if require_active and by_id.status != "active":
            raise EntityResolutionError(
                kind="inactive",
                entity_type="customer",
                query=q,
                message=f"Customer '{by_id.name}' is inactive.",
                candidates=[_customer_candidate(by_id)],
            )
        return by_id

    # 2. Exact customer_code (case-insensitive)
    by_code = (
        await db.execute(select(Customer).where(func.lower(Customer.customer_code) == q.lower()))
    ).scalars().all()
    if len(by_code) == 1:
        c = by_code[0]
        if require_active and c.status != "active":
            raise EntityResolutionError(
                kind="inactive",
                entity_type="customer",
                query=q,
                message=f"Customer '{c.name}' ({c.customer_code}) is inactive.",
                candidates=[_customer_candidate(c)],
            )
        return c

    # 3. Exact physical_page_number (e.g. "12" or "page 12")
    page_token = _strip_page_prefix(q) or q
    page_matches = (
        await db.execute(
            select(Customer).where(
                func.lower(func.trim(Customer.physical_page_number)) == page_token.lower()
            )
        )
    ).scalars().all()
    active_page = [c for c in page_matches if not require_active or c.status == "active"]
    if len(active_page) == 1:
        return active_page[0]
    if len(active_page) > 1:
        raise EntityResolutionError(
            kind="ambiguous",
            entity_type="customer",
            query=q,
            message=f"Multiple customers share physical page '{page_token}'. Ask the user to pick one by ID or code.",
            candidates=[_customer_candidate(c) for c in active_page[:10]],
        )

    # 4. Exact name (case-insensitive)
    exact_names = (
        await db.execute(select(Customer).where(func.lower(func.trim(Customer.name)) == q.lower()))
    ).scalars().all()
    active_exact = [c for c in exact_names if not require_active or c.status == "active"]
    if len(active_exact) == 1:
        return active_exact[0]
    if len(active_exact) > 1:
        raise EntityResolutionError(
            kind="ambiguous",
            entity_type="customer",
            query=q,
            message=f"Multiple customers match exact name '{q}'. Ask the user to specify by customer_code, physical_page_number, or ID.",
            candidates=[_customer_candidate(c) for c in active_exact[:10]],
        )

    # 5. Partial match across name, phone, code, physical_page_number
    pat = f"%{q}%"
    partial = (
        await db.execute(
            select(Customer)
            .where(
                or_(
                    Customer.name.ilike(pat),
                    Customer.phone.ilike(pat),
                    Customer.customer_code.ilike(pat),
                    Customer.physical_page_number.ilike(pat),
                )
            )
            .limit(15)
        )
    ).scalars().all()
    active_partial = [c for c in partial if not require_active or c.status == "active"]

    if len(active_partial) == 1:
        return active_partial[0]
    if len(active_partial) > 1:
        raise EntityResolutionError(
            kind="ambiguous",
            entity_type="customer",
            query=q,
            message=f"Multiple customers match '{q}'. Please clarify with the user.",
            candidates=[_customer_candidate(c) for c in active_partial[:10]],
        )

    raise EntityResolutionError(
        kind="not_found",
        entity_type="customer",
        query=q,
        message=f"No active customer found matching '{q}'. Confirm the spelling/page number or create the customer explicitly if permitted.",
        candidates=[],
    )


async def resolve_product(
    db: AsyncSession,
    ref: str,
    *,
    require_active: bool = True,
    allow_farm: bool = False,
) -> Product:
    q = (ref or "").strip()
    if not q:
        raise EntityResolutionError(
            kind="invalid",
            entity_type="product",
            query=ref,
            message="Product reference cannot be empty.",
        )

    def _filter_candidates(rows: List[Product]) -> List[Product]:
        res = []
        for p in rows:
            if require_active and p.status != "active":
                continue
            if not allow_farm and p.product_type == "FARM":
                continue
            res.append(p)
        return res

    by_id = (await db.execute(select(Product).where(Product.id == q))).scalar_one_or_none()
    if by_id:
        if require_active and by_id.status != "active":
            raise EntityResolutionError(
                kind="inactive",
                entity_type="product",
                query=q,
                message=f"Product '{by_id.name}' is inactive.",
                candidates=[_product_candidate(by_id)],
            )
        if not allow_farm and by_id.product_type == "FARM":
            raise EntityResolutionError(
                kind="invalid",
                entity_type="product",
                query=q,
                message=f"Farm product '{by_id.name}' cannot be used in regular sales/purchases.",
                candidates=[_product_candidate(by_id)],
            )
        return by_id

    by_code = (
        await db.execute(
            select(Product).where(
                or_(
                    func.lower(Product.product_code) == q.lower(),
                    func.lower(func.coalesce(Product.barcode, "")) == q.lower(),
                )
            )
        )
    ).scalars().all()
    filtered_code = _filter_candidates(list(by_code))
    if len(filtered_code) == 1:
        return filtered_code[0]

    exact_names = (
        await db.execute(select(Product).where(func.lower(func.trim(Product.name)) == q.lower()))
    ).scalars().all()
    filtered_exact = _filter_candidates(list(exact_names))
    if len(filtered_exact) == 1:
        return filtered_exact[0]
    if len(filtered_exact) > 1:
        raise EntityResolutionError(
            kind="ambiguous",
            entity_type="product",
            query=q,
            message=f"Multiple products match '{q}'. Specify by product_code or ID.",
            candidates=[_product_candidate(p) for p in filtered_exact[:10]],
        )

    pat = f"%{q}%"
    partial = (
        await db.execute(
            select(Product)
            .where(
                or_(
                    Product.name.ilike(pat),
                    Product.product_code.ilike(pat),
                    Product.barcode.ilike(pat),
                )
            )
            .limit(15)
        )
    ).scalars().all()
    filtered_partial = _filter_candidates(list(partial))
    if len(filtered_partial) == 1:
        return filtered_partial[0]
    if len(filtered_partial) > 1:
        raise EntityResolutionError(
            kind="ambiguous",
            entity_type="product",
            query=q,
            message=f"Multiple products match '{q}'. Please clarify which product.",
            candidates=[_product_candidate(p) for p in filtered_partial[:10]],
        )

    raise EntityResolutionError(
        kind="not_found",
        entity_type="product",
        query=q,
        message=f"No matching product found for '{q}'.",
        candidates=[],
    )


async def resolve_expense_category(
    db: AsyncSession, ref: str, *, require_active: bool = True
) -> ExpenseCategory:
    q = (ref or "").strip()
    if not q:
        raise EntityResolutionError(
            kind="invalid",
            entity_type="expense_category",
            query=ref,
            message="Expense category reference cannot be empty.",
        )

    await expense_service.ensure_default_categories(db)

    by_id = (
        await db.execute(select(ExpenseCategory).where(ExpenseCategory.id == q))
    ).scalar_one_or_none()
    if by_id:
        if require_active and by_id.status != "active":
            raise EntityResolutionError(
                kind="inactive",
                entity_type="expense_category",
                query=q,
                message=f"Expense category '{by_id.name}' is inactive.",
                candidates=[_category_candidate(by_id)],
            )
        return by_id

    exact = (
        await db.execute(
            select(ExpenseCategory).where(func.lower(func.trim(ExpenseCategory.name)) == q.lower())
        )
    ).scalars().all()
    active_exact = [c for c in exact if not require_active or c.status == "active"]
    if len(active_exact) == 1:
        return active_exact[0]

    pat = f"%{q}%"
    partial = (
        await db.execute(select(ExpenseCategory).where(ExpenseCategory.name.ilike(pat)).limit(15))
    ).scalars().all()
    active_partial = [c for c in partial if not require_active or c.status == "active"]
    if len(active_partial) == 1:
        return active_partial[0]
    if len(active_partial) > 1:
        raise EntityResolutionError(
            kind="ambiguous",
            entity_type="expense_category",
            query=q,
            message=f"Multiple expense categories match '{q}'. Please clarify.",
            candidates=[_category_candidate(c) for c in active_partial[:10]],
        )

    raise EntityResolutionError(
        kind="not_found",
        entity_type="expense_category",
        query=q,
        message=f"No active expense category found matching '{q}'.",
        candidates=[],
    )


async def resolve_supplier(
    db: AsyncSession, ref: str, *, require_active: bool = True
) -> Supplier:
    q = (ref or "").strip()
    if not q:
        raise EntityResolutionError(
            kind="invalid",
            entity_type="supplier",
            query=ref,
            message="Supplier reference cannot be empty.",
        )

    by_id = (await db.execute(select(Supplier).where(Supplier.id == q))).scalar_one_or_none()
    if by_id:
        if require_active and by_id.status != "active":
            raise EntityResolutionError(
                kind="inactive",
                entity_type="supplier",
                query=q,
                message=f"Supplier '{by_id.name}' is inactive.",
                candidates=[_supplier_candidate(by_id)],
            )
        return by_id

    by_code = (
        await db.execute(select(Supplier).where(func.lower(Supplier.supplier_code) == q.lower()))
    ).scalars().all()
    if len(by_code) == 1:
        s = by_code[0]
        if require_active and s.status != "active":
            raise EntityResolutionError(
                kind="inactive",
                entity_type="supplier",
                query=q,
                message=f"Supplier '{s.name}' is inactive.",
                candidates=[_supplier_candidate(s)],
            )
        return s

    exact = (
        await db.execute(select(Supplier).where(func.lower(func.trim(Supplier.name)) == q.lower()))
    ).scalars().all()
    active_exact = [s for s in exact if not require_active or s.status == "active"]
    if len(active_exact) == 1:
        return active_exact[0]
    if len(active_exact) > 1:
        raise EntityResolutionError(
            kind="ambiguous",
            entity_type="supplier",
            query=q,
            message=f"Multiple suppliers match '{q}'. Specify by supplier_code or ID.",
            candidates=[_supplier_candidate(s) for s in active_exact[:10]],
        )

    pat = f"%{q}%"
    partial = (
        await db.execute(
            select(Supplier)
            .where(
                or_(
                    Supplier.name.ilike(pat),
                    Supplier.company_name.ilike(pat),
                    Supplier.phone.ilike(pat),
                    Supplier.supplier_code.ilike(pat),
                )
            )
            .limit(15)
        )
    ).scalars().all()
    active_partial = [s for s in partial if not require_active or s.status == "active"]
    if len(active_partial) == 1:
        return active_partial[0]
    if len(active_partial) > 1:
        raise EntityResolutionError(
            kind="ambiguous",
            entity_type="supplier",
            query=q,
            message=f"Multiple suppliers match '{q}'. Please clarify.",
            candidates=[_supplier_candidate(s) for s in active_partial[:10]],
        )

    raise EntityResolutionError(
        kind="not_found",
        entity_type="supplier",
        query=q,
        message=f"No active supplier found matching '{q}'.",
        candidates=[],
    )


async def resolve_farm(
    db: AsyncSession, ref: str, *, require_active: bool = True
) -> Farm:
    q = (ref or "").strip()
    if not q:
        raise EntityResolutionError(
            kind="invalid",
            entity_type="farm",
            query=ref,
            message="Farm reference cannot be empty.",
        )

    by_id = (await db.execute(select(Farm).where(Farm.id == q))).scalar_one_or_none()
    if by_id:
        if require_active and by_id.status != "active":
            raise EntityResolutionError(
                kind="inactive",
                entity_type="farm",
                query=q,
                message=f"Farm '{by_id.name}' is inactive.",
                candidates=[_farm_candidate(by_id)],
            )
        return by_id

    by_code = (
        await db.execute(select(Farm).where(func.lower(Farm.code) == q.lower()))
    ).scalars().all()
    if len(by_code) == 1:
        return by_code[0]

    exact = (
        await db.execute(select(Farm).where(func.lower(func.trim(Farm.name)) == q.lower()))
    ).scalars().all()
    active_exact = [f for f in exact if not require_active or f.status == "active"]
    if len(active_exact) == 1:
        return active_exact[0]

    pat = f"%{q}%"
    partial = (
        await db.execute(
            select(Farm).where(or_(Farm.name.ilike(pat), Farm.code.ilike(pat))).limit(15)
        )
    ).scalars().all()
    active_partial = [f for f in partial if not require_active or f.status == "active"]
    if len(active_partial) == 1:
        return active_partial[0]
    if len(active_partial) > 1:
        raise EntityResolutionError(
            kind="ambiguous",
            entity_type="farm",
            query=q,
            message=f"Multiple farms match '{q}'. Please clarify.",
            candidates=[_farm_candidate(f) for f in active_partial[:10]],
        )

    raise EntityResolutionError(
        kind="not_found",
        entity_type="farm",
        query=q,
        message=f"No active farm found matching '{q}'.",
        candidates=[],
    )
