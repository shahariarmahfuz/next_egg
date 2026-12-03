import math
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies.db import get_db
from app.dependencies.permissions import RequirePermission
from app.models.user import User
from app.schemas.common import PaginatedResponse, ResponseModel
from app.core.datetime_utils import normalize_date_range, resolve_calendar_date_bounds
from app.exceptions.custom import NotFoundException
from app.repositories.customer_repository import customer_repository
from app.repositories.product_repository import product_repository
from app.schemas.customer import CustomerResponse
from app.schemas.sale import (
    CashSaleRemainderContextResponse,
    CashSaleRemainderRequest,
    CashSaleRemainderResponse,
    SaleCreate,
    SaleReportSummary,
    SaleResponse,
    SaleUpdate,
)
from app.services.sale_service import sale_service
from app.services.setting_service import setting_service

router = APIRouter(prefix="/sales", tags=["Sales"])


@router.get("", response_model=ResponseModel[PaginatedResponse[SaleResponse]])
async def list_sales(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None),
    customer_id: Optional[str] = Query(None),
    payment_status: Optional[str] = Query(None),
    product_id: Optional[str] = Query(None),
    start_date: Optional[datetime] = Query(None),
    end_date: Optional[datetime] = Query(None),
    from_date: Optional[datetime] = Query(None),
    to_date: Optional[datetime] = Query(None),
    sort_by: Optional[str] = Query("newest", description="newest, oldest, highest_amount, lowest_amount"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("sales.view")),
):
    """Server-side paginated sales list with search, customer, payment status, date range, and sorting."""
    settings = await setting_service.get_business_settings(db)
    tz_str = settings.timezone or "UTC"
    effective_start = from_date or start_date
    effective_end = to_date or end_date
    start_date, end_date = normalize_date_range(effective_start, effective_end, tz_str=tz_str, default_to_today=False)

    skip = (page - 1) * size
    sales, total = await sale_service.get_sales_paginated(
        db,
        skip=skip,
        limit=size,
        search=search,
        customer_id=customer_id,
        payment_status=payment_status,
        product_id=product_id,
        start_date=start_date,
        end_date=end_date,
        sort_by=sort_by,
    )
    pages = math.ceil(total / size) if total > 0 else 0

    # Fetch aggregate totals for the filtered dataset
    aggregate = await sale_service.get_sale_reports(
        db,
        search=search,
        customer_id=customer_id,
        payment_status=payment_status,
        product_id=product_id,
        start_date=start_date,
        end_date=end_date,
    )


    items = [SaleResponse.model_validate(s) for s in sales]
    paginated_data = PaginatedResponse[SaleResponse](
        items=items,
        total=total,
        page=page,
        size=size,
        pages=pages,
        aggregate=aggregate
    )

    return ResponseModel[PaginatedResponse[SaleResponse]](
        success=True,
        message="Sales invoices retrieved successfully",
        data=paginated_data,
    )


@router.get("/reports", response_model=ResponseModel[SaleReportSummary])
async def get_sales_reports(
    search: Optional[str] = Query(None),
    customer_id: Optional[str] = Query(None),
    payment_status: Optional[str] = Query(None),
    product_id: Optional[str] = Query(None),
    start_date: Optional[datetime] = Query(None),
    end_date: Optional[datetime] = Query(None),
    from_date: Optional[datetime] = Query(None),
    to_date: Optional[datetime] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission(["reports.view", "sales.report.view"])),
):
    """Generates aggregated sales metrics (total sales, total sale amount, total discount, total paid, total due, total items sold)."""
    settings = await setting_service.get_business_settings(db)
    tz_str = settings.timezone or "UTC"
    effective_start = from_date or start_date
    effective_end = to_date or end_date
    start_date, end_date = normalize_date_range(effective_start, effective_end, tz_str=tz_str, default_to_today=False)

    summary = await sale_service.get_sale_reports(
        db,
        search=search,
        customer_id=customer_id,
        payment_status=payment_status,
        product_id=product_id,
        start_date=start_date,
        end_date=end_date,
    )
    return ResponseModel[SaleReportSummary](
        success=True,
        message="Sales report summary generated",
        data=SaleReportSummary(**summary),
    )


@router.get("/cash-remainder/context", response_model=ResponseModel[CashSaleRemainderContextResponse])
async def get_cash_sale_remainder_context(
    date: Optional[str] = Query(None, description="Business date (YYYY-MM-DD; defaults to today)"),
    customer_id: Optional[str] = Query(None, description="Explicit customer UUID; auto-resolves default cash customer if omitted"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("sales.create")),
):
    """Return the default/selected cash-sale customer and already-entered sales for the target date."""
    settings = await setting_service.get_business_settings(db)
    target_date_str, day_start_utc, day_end_utc, _ = resolve_calendar_date_bounds(settings.timezone, date)

    customer = None
    if customer_id and customer_id.strip():
        customer = await customer_repository.get_by_id(db, id=customer_id.strip())
        if not customer:
            raise NotFoundException(f"Customer with ID '{customer_id}' not found.")
    else:
        _, matches, _ = await sale_service.find_default_cash_sale_customer_matches(db)
        if len(matches) == 1:
            customer = matches[0]

    already_entered = []
    if customer is not None:
        _, already_entered = await sale_service.get_customer_day_sales_summary(
            db,
            customer_id=customer.id,
            day_start_utc=day_start_utc,
            day_end_utc=day_end_utc,
        )

    return ResponseModel[CashSaleRemainderContextResponse](
        success=True,
        message="Cash sale remainder context retrieved",
        data=CashSaleRemainderContextResponse(
            date=target_date_str,
            customer=CustomerResponse.model_validate(customer) if customer else None,
            already_entered_today=already_entered,
        ),
    )


@router.post("/cash-remainder", response_model=ResponseModel[CashSaleRemainderResponse])
async def create_or_preview_cash_sale_remainder(
    payload: CashSaleRemainderRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("sales.create")),
):
    """
    Preview (`dry_run=true`) or commit (`dry_run=false`) a 100%-paid cash sale remainder invoice,
    calculating remainder product quantities/amounts and subtracting earlier same-day entries.
    """
    settings = await setting_service.get_business_settings(db)
    target_date_str, day_start_utc, day_end_utc, tx_dt = resolve_calendar_date_bounds(
        settings.timezone, payload.date
    )

    customer = await sale_service.resolve_cash_sale_customer_by_id_or_default(db, payload.customer_id)
    remainder_product = await product_repository.get_by_id(db, id=payload.remainder_product_id)
    if not remainder_product:
        raise NotFoundException(f"Product with ID '{payload.remainder_product_id}' not found.")

    resolved_known = []
    for ki in payload.known_items:
        prod = await product_repository.get_by_id(db, id=ki.product_id)
        if not prod:
            raise NotFoundException(f"Product with ID '{ki.product_id}' not found.")
        resolved_known.append(
            {
                "product": prod,
                "quantity": ki.quantity,
                "total_price": ki.total_price,
                "unit_price": ki.unit_price,
            }
        )

    clarification, target_items = sale_service.prepare_cash_sale_remainder_targets(
        customer=customer,
        target_date_str=target_date_str,
        total_quantity=payload.total_quantity,
        total_amount=payload.total_amount,
        known_items=resolved_known,
        remainder_product=remainder_product,
        remainder_unit_price=payload.remainder_unit_price,
    )
    if clarification is not None:
        return ResponseModel[CashSaleRemainderResponse](
            success=True,
            message=clarification.get("message") or "Additional pricing detail needed",
            data=CashSaleRemainderResponse(**clarification),
        )

    result = await sale_service.execute_cash_sale_remainder(
        db,
        user_id=current_user.id,
        customer=customer,
        target_date_str=target_date_str,
        tx_dt=tx_dt,
        day_start_utc=day_start_utc,
        day_end_utc=day_end_utc,
        target_items=target_items,
        subtract_existing_today=payload.subtract_existing_today,
        dry_run=payload.dry_run,
        invoice_no=payload.invoice_no,
        notes=payload.notes,
    )
    return ResponseModel[CashSaleRemainderResponse](
        success=True,
        message=(
            result.get("message")
            or ("Cash sale remainder preview calculated" if payload.dry_run else "Cash sale remainder invoice created successfully")
        ),
        data=CashSaleRemainderResponse(**result),
    )


@router.post("", response_model=ResponseModel[SaleResponse], status_code=status.HTTP_201_CREATED)
async def create_sale(
    sale_in: SaleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("sales.create")),
):
    """
    Create a new Sale invoice.
    Automatically decreases product current_stock and updates customer due balance.
    Executes in a single atomic database transaction.
    """
    sale = await sale_service.create_sale(db, current_user.id, sale_in)
    return ResponseModel[SaleResponse](
        success=True,
        message="Sale invoice created successfully",
        data=SaleResponse.model_validate(sale),
    )


@router.get("/{sale_id}", response_model=ResponseModel[SaleResponse])
async def get_sale(
    sale_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("sales.view")),
):
    """Get single Sale invoice by UUID."""
    sale = await sale_service.get_sale(db, sale_id)
    return ResponseModel[SaleResponse](
        success=True,
        message="Sale invoice retrieved",
        data=SaleResponse.model_validate(sale),
    )


@router.put("/{sale_id}", response_model=ResponseModel[SaleResponse])
async def update_sale(
    sale_id: str,
    sale_in: SaleUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("sales.edit")),
):
    """
    Update Sale invoice details.
    Recalculates product stock differences and customer balance.
    """
    sale = await sale_service.update_sale(db, sale_id, sale_in)
    return ResponseModel[SaleResponse](
        success=True,
        message="Sale invoice updated successfully",
        data=SaleResponse.model_validate(sale),
    )


@router.delete("/{sale_id}", response_model=ResponseModel[dict])
async def delete_sale(
    sale_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("sales.delete")),
):
    """
    Delete Sale invoice.
    Restores product current_stock and reduces customer due balance.
    """
    await sale_service.delete_sale(db, sale_id)
    return ResponseModel[dict](
        success=True,
        message="Sale invoice deleted successfully",
        data={"id": sale_id},
    )


@router.delete("/{sale_id}/hard-delete", response_model=ResponseModel[dict])
async def hard_delete_sale(
    sale_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("sales.delete")),
):
    """Hard delete Sale invoice and linked returns/collections permanently."""
    await sale_service.hard_delete_sale(db, sale_id)
    return ResponseModel[dict](
        success=True,
        message="Sale invoice and all dependent records deleted permanently",
        data={"id": sale_id},
    )
