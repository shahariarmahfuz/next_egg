import math
from typing import Optional
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies.db import get_db
from app.dependencies.permissions import RequirePermission
from app.exceptions.custom import ForbiddenException
from app.models.user import User
from app.schemas.common import PaginatedResponse, ResponseModel
from app.schemas.product import (
    ProductCreate,
    ProductResponse,
    ProductStatusUpdate,
    ProductUpdate,
    ProductStockCorrection,
    StockAdjustmentResponse,
)
from app.services.product_service import product_service

router = APIRouter(prefix="/products", tags=["Products"])


def _user_has_permission(user: User, code: str) -> bool:
    if user.role and user.role.code in ("owner", "super_admin"):
        return True
    if not user.role or not user.role.permissions:
        return False
    return any(p.code == code for p in user.role.permissions)


@router.get("", response_model=ResponseModel[PaginatedResponse[ProductResponse]])
async def list_products(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    brand: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    product_type: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("product.view")),
):
    """Server-side paginated product catalog directory with search, category, brand, and status filtering."""
    skip = (page - 1) * size
    products, total = await product_service.get_products_paginated(
        db, skip=skip, limit=size, search=search, category=category, brand=brand, status=status, product_type=product_type
    )
    pages = math.ceil(total / size) if total > 0 else 0

    items = [ProductResponse.model_validate(p) for p in products]
    paginated_data = PaginatedResponse[ProductResponse](
        items=items,
        total=total,
        page=page,
        size=size,
        pages=pages,
    )

    return ResponseModel[PaginatedResponse[ProductResponse]](
        success=True,
        message="Products retrieved successfully",
        data=paginated_data,
    )


@router.get("/categories", response_model=ResponseModel[list[str]])
async def list_categories(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("product.view")),
):
    """Get list of unique product categories."""
    categories = await product_service.get_categories(db)
    return ResponseModel[list[str]](
        success=True,
        message="Categories retrieved",
        data=categories,
    )


@router.post("", response_model=ResponseModel[ProductResponse], status_code=status.HTTP_201_CREATED)
async def create_product(
    product_in: ProductCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("product.create")),
):
    """Create a new product catalog item."""
    product = await product_service.create_product(db, product_in)
    return ResponseModel[ProductResponse](
        success=True,
        message="Product created successfully",
        data=ProductResponse.model_validate(product),
    )


@router.get("/{product_id}", response_model=ResponseModel[ProductResponse])
async def get_product(
    product_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("product.view")),
):
    """Get single product profile by UUID."""
    product = await product_service.get_product(db, product_id)
    return ResponseModel[ProductResponse](
        success=True,
        message="Product retrieved",
        data=ProductResponse.model_validate(product),
    )


@router.put("/{product_id}", response_model=ResponseModel[ProductResponse])
async def update_product(
    product_id: str,
    product_in: ProductUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("product.edit")),
):
    """Update product profile attributes (Stock cannot be modified directly here)."""
    product = await product_service.update_product(db, product_id, product_in)
    return ResponseModel[ProductResponse](
        success=True,
        message="Product updated successfully",
        data=ProductResponse.model_validate(product),
    )


@router.patch("/{product_id}/status", response_model=ResponseModel[ProductResponse])
async def update_product_status(
    product_id: str,
    status_in: ProductStatusUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("product.edit")),
):
    """Quick status toggle (active / inactive)."""
    product = await product_service.update_product(
        db, product_id, ProductUpdate(status=status_in.status)
    )
    return ResponseModel[ProductResponse](
        success=True,
        message="Product status updated",
        data=ProductResponse.model_validate(product),
    )


@router.patch("/{product_id}/correct-stock", response_model=ResponseModel[ProductResponse])
async def correct_product_stock(
    product_id: str,
    correction_in: ProductStockCorrection,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(
        RequirePermission(["product.stock.adjust", "product.stock.direct_adjust"])
    ),
):
    """Correct product stock using either 'tracked' or owner-controlled 'direct' adjustment mode."""
    required_perm = (
        "product.stock.direct_adjust"
        if correction_in.adjustment_type == "direct"
        else "product.stock.adjust"
    )
    if not _user_has_permission(current_user, required_perm):
        raise ForbiddenException(
            f"Permission denied. Required permission: {required_perm}"
        )

    product = await product_service.correct_stock(
        db,
        product_id=product_id,
        new_stock=correction_in.actual_stock,
        adjustment_type=correction_in.adjustment_type,
        adjustment_date=correction_in.adjustment_date,
        reason=correction_in.reason,
        notes=correction_in.notes,
        current_user=current_user,
    )
    return ResponseModel[ProductResponse](
        success=True,
        message="Stock updated successfully.",
        data=ProductResponse.model_validate(product),
    )


@router.get("/{product_id}/stock-adjustments", response_model=ResponseModel[list[StockAdjustmentResponse]])
async def list_product_stock_adjustments(
    product_id: str,
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(
        RequirePermission(["product.view", "product.stock.adjust", "product.stock.direct_adjust"])
    ),
):
    """List stock adjustments for a product (direct adjustments only visible with product.stock.direct_adjust)."""
    include_direct = _user_has_permission(current_user, "product.stock.direct_adjust")
    adjustments = await product_service.get_stock_adjustments(
        db, product_id=product_id, include_direct=include_direct, limit=limit
    )
    return ResponseModel[list[StockAdjustmentResponse]](
        success=True,
        message="Stock adjustments retrieved",
        data=[StockAdjustmentResponse.model_validate(a) for a in adjustments],
    )


@router.delete("/{product_id}", response_model=ResponseModel[dict])
async def delete_product(
    product_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("product.delete")),
):
    """Delete product profile."""
    await product_service.delete_product(db, product_id)
    return ResponseModel[dict](
        success=True,
        message="Product deleted successfully",
        data={"id": product_id},
    )


@router.delete("/{product_id}/hard-delete", response_model=ResponseModel[dict])
async def hard_delete_product(
    product_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("product.delete")),
):
    """Hard delete product profile and all transaction line items permanently."""
    await product_service.hard_delete_product(db, product_id)
    return ResponseModel[dict](
        success=True,
        message="Product and all related transaction items deleted permanently",
        data={"id": product_id},
    )
