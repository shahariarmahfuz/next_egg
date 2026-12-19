from datetime import datetime
from typing import Dict, Optional, Sequence
from sqlalchemy import case, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.datetime_utils import get_preset_date_ranges
from app.models.product_return import ProductReturn, ProductReturnItem
from app.models.purchase import Purchase
from app.models.supplier import Supplier
from app.repositories.base import BaseRepository
from app.schemas.product_return import ProductReturnCreate, ProductReturnUpdate


class ProductReturnRepository(BaseRepository[ProductReturn, ProductReturnCreate, ProductReturnUpdate]):
    def __init__(self):
        super().__init__(ProductReturn)

    def _apply_filters(
        self,
        query,
        *,
        search: Optional[str] = None,
        supplier_id: Optional[str] = None,
        purchase_id: Optional[str] = None,
        product_id: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        include_product_exists: bool = True,
    ):
        if search and search.strip():
            pattern = f"%{search.strip()}%"
            query = query.where(
                or_(
                    ProductReturn.return_no.ilike(pattern),
                    ProductReturn.reason.ilike(pattern),
                    Purchase.purchase_no.ilike(pattern),
                    Purchase.invoice_no.ilike(pattern),
                    Supplier.name.ilike(pattern),
                    Supplier.supplier_code.ilike(pattern),
                    Supplier.phone.ilike(pattern),
                )
            )

        if supplier_id and supplier_id.strip():
            query = query.where(ProductReturn.supplier_id == supplier_id.strip())

        if purchase_id and purchase_id.strip():
            query = query.where(ProductReturn.purchase_id == purchase_id.strip())

        if include_product_exists and product_id and product_id.strip():
            clean_product_id = product_id.strip()
            query = query.where(
                exists().where(
                    ProductReturnItem.product_return_id == ProductReturn.id,
                    ProductReturnItem.product_id == clean_product_id,
                )
            )

        if start_date:
            query = query.where(ProductReturn.return_date >= start_date)

        if end_date:
            query = query.where(ProductReturn.return_date <= end_date)

        return query

    async def get_by_return_no(self, db: AsyncSession, return_no: str) -> Optional[ProductReturn]:
        query = select(ProductReturn).where(ProductReturn.return_no == return_no)
        result = await db.execute(query)
        return result.scalars().first()

    async def generate_return_no(self, db: AsyncSession) -> str:
        """Generates unique product return voucher number in format PR-00001."""
        query = select(func.count(ProductReturn.id))
        result = await db.execute(query)
        count = (result.scalar() or 0) + 1

        candidate = f"PR-{count:05d}"
        while await self.get_by_return_no(db, candidate):
            count += 1
            candidate = f"PR-{count:05d}"

        return candidate

    async def get_filtered(
        self,
        db: AsyncSession,
        *,
        skip: int = 0,
        limit: int = 100,
        search: Optional[str] = None,
        supplier_id: Optional[str] = None,
        purchase_id: Optional[str] = None,
        product_id: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        sort_by: Optional[str] = "newest",
    ) -> tuple[Sequence[ProductReturn], int]:
        query = (
            select(ProductReturn)
            .join(Supplier, ProductReturn.supplier_id == Supplier.id)
            .outerjoin(Purchase, ProductReturn.purchase_id == Purchase.id)
        )
        query = self._apply_filters(
            query,
            search=search,
            supplier_id=supplier_id,
            purchase_id=purchase_id,
            product_id=product_id,
            start_date=start_date,
            end_date=end_date,
        )

        # Count query
        count_query = select(func.count()).select_from(query.subquery())
        total_result = await db.execute(count_query)
        total = total_result.scalar() or 0

        # Sorting
        if sort_by == "oldest":
            query = query.order_by(ProductReturn.return_date.asc(), ProductReturn.created_at.asc())
        elif sort_by == "amount_desc":
            query = query.order_by(ProductReturn.grand_total.desc(), ProductReturn.created_at.desc())
        elif sort_by == "amount_asc":
            query = query.order_by(ProductReturn.grand_total.asc(), ProductReturn.created_at.desc())
        else:
            query = query.order_by(ProductReturn.return_date.desc(), ProductReturn.created_at.desc())

        # Pagination & Eager loading
        query = (
            query.offset(skip)
            .limit(limit)
            .options(
                selectinload(ProductReturn.supplier),
                selectinload(ProductReturn.purchase),
                selectinload(ProductReturn.user),
                selectinload(ProductReturn.items).selectinload(ProductReturnItem.product),
            )
        )

        result = await db.execute(query)
        returns = result.scalars().all()

        return returns, total

    async def get_previously_returned_quantities(
        self, db: AsyncSession, purchase_id: str, exclude_return_id: Optional[str] = None
    ) -> Dict[str, float]:
        """Returns dict mapping product_id -> sum of returned quantity for a purchase."""
        query = (
            select(
                ProductReturnItem.product_id,
                func.coalesce(func.sum(ProductReturnItem.quantity), 0.0),
            )
            .join(ProductReturn, ProductReturnItem.product_return_id == ProductReturn.id)
            .where(ProductReturn.purchase_id == purchase_id)
        )

        if exclude_return_id:
            query = query.where(ProductReturn.id != exclude_return_id)

        query = query.group_by(ProductReturnItem.product_id)
        result = await db.execute(query)

        return {str(row[0]): float(row[1]) for row in result.all()}

    async def get_report_data(
        self,
        db: AsyncSession,
        *,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        search: Optional[str] = None,
        supplier_id: Optional[str] = None,
        product_id: Optional[str] = None,
    ) -> dict:
        preset_bounds = get_preset_date_ranges()
        today_start, today_end = preset_bounds["today"]
        yesterday_start, yesterday_end = preset_bounds["yesterday"]
        week_start, _ = preset_bounds["this_week"]
        month_start, _ = preset_bounds["this_month"]

        date_trunc_col = func.date(ProductReturn.return_date)
        clean_product_id = product_id.strip() if product_id and product_id.strip() else None

        if clean_product_id:
            refund_expr = case(
                (
                    ProductReturn.grand_total > 0,
                    ProductReturnItem.total_price * (ProductReturn.refund_received / ProductReturn.grand_total),
                ),
                else_=0.0,
            )
            sum_query = (
                select(
                    func.coalesce(func.sum(ProductReturnItem.total_price), 0.0),
                    func.coalesce(func.sum(refund_expr), 0.0),
                    func.count(func.distinct(ProductReturn.id)),
                    func.coalesce(func.sum(ProductReturnItem.quantity), 0.0),
                )
                .join(ProductReturn, ProductReturnItem.product_return_id == ProductReturn.id)
                .join(Supplier, ProductReturn.supplier_id == Supplier.id)
                .outerjoin(Purchase, ProductReturn.purchase_id == Purchase.id)
                .where(ProductReturnItem.product_id == clean_product_id)
            )
            sum_query = self._apply_filters(
                sum_query,
                search=search,
                supplier_id=supplier_id,
                start_date=start_date,
                end_date=end_date,
                include_product_exists=False,
            )
            row = (await db.execute(sum_query)).first()
            total_returned_amount = float(row[0]) if row else 0.0
            total_refund_received = float(row[1]) if row else 0.0
            total_returns_count = int(row[2]) if row else 0
            total_return_units = float(row[3]) if row else 0.0

            daily_query = (
                select(
                    date_trunc_col,
                    func.coalesce(func.sum(ProductReturnItem.total_price), 0.0),
                    func.count(func.distinct(ProductReturn.id)),
                )
                .join(ProductReturn, ProductReturnItem.product_return_id == ProductReturn.id)
                .join(Supplier, ProductReturn.supplier_id == Supplier.id)
                .outerjoin(Purchase, ProductReturn.purchase_id == Purchase.id)
                .where(ProductReturnItem.product_id == clean_product_id)
            )
            daily_query = self._apply_filters(
                daily_query,
                search=search,
                supplier_id=supplier_id,
                start_date=start_date,
                end_date=end_date,
                include_product_exists=False,
            )
            daily_query = daily_query.group_by(date_trunc_col).order_by(date_trunc_col.desc())
        else:
            sum_query = (
                select(
                    func.coalesce(func.sum(ProductReturn.grand_total), 0.0),
                    func.coalesce(func.sum(ProductReturn.refund_received), 0.0),
                    func.count(ProductReturn.id),
                )
                .join(Supplier, ProductReturn.supplier_id == Supplier.id)
                .outerjoin(Purchase, ProductReturn.purchase_id == Purchase.id)
            )
            sum_query = self._apply_filters(
                sum_query,
                search=search,
                supplier_id=supplier_id,
                start_date=start_date,
                end_date=end_date,
            )
            row = (await db.execute(sum_query)).first()
            total_returned_amount = float(row[0]) if row else 0.0
            total_refund_received = float(row[1]) if row else 0.0
            total_returns_count = int(row[2]) if row else 0

            units_query = (
                select(func.coalesce(func.sum(ProductReturnItem.quantity), 0.0))
                .join(ProductReturn, ProductReturnItem.product_return_id == ProductReturn.id)
                .join(Supplier, ProductReturn.supplier_id == Supplier.id)
                .outerjoin(Purchase, ProductReturn.purchase_id == Purchase.id)
            )
            units_query = self._apply_filters(
                units_query,
                search=search,
                supplier_id=supplier_id,
                start_date=start_date,
                end_date=end_date,
            )
            total_return_units = float((await db.execute(units_query)).scalar() or 0.0)

            daily_query = (
                select(
                    date_trunc_col,
                    func.coalesce(func.sum(ProductReturn.grand_total), 0.0),
                    func.count(ProductReturn.id),
                )
                .join(Supplier, ProductReturn.supplier_id == Supplier.id)
                .outerjoin(Purchase, ProductReturn.purchase_id == Purchase.id)
            )
            daily_query = self._apply_filters(
                daily_query,
                search=search,
                supplier_id=supplier_id,
                start_date=start_date,
                end_date=end_date,
            )
            daily_query = daily_query.group_by(date_trunc_col).order_by(date_trunc_col.desc())

        async def _get_sum_for_range(s_date: datetime, e_date: datetime) -> float:
            q = select(func.coalesce(func.sum(ProductReturn.grand_total), 0.0)).where(
                ProductReturn.return_date >= s_date,
                ProductReturn.return_date <= e_date,
            )
            r = await db.execute(q)
            return float(r.scalar() or 0.0)

        today_amount = await _get_sum_for_range(today_start, today_end)
        yesterday_amount = await _get_sum_for_range(yesterday_start, yesterday_end)
        this_week_amount = await _get_sum_for_range(week_start, today_end)
        this_month_amount = await _get_sum_for_range(month_start, today_end)

        daily_res = await db.execute(daily_query)
        daily_breakdown = [
            {
                "date": str(r[0]),
                "total_amount": round(float(r[1]), 2),
                "count": int(r[2]),
            }
            for r in daily_res.all()
        ]

        return {
            "total_returns_count": total_returns_count,
            "total_returned_amount": round(total_returned_amount, 2),
            "total_refund_received": round(total_refund_received, 2),
            "total_return_units": round(total_return_units, 4),
            "today_amount": round(today_amount, 2),
            "yesterday_amount": round(yesterday_amount, 2),
            "this_week_amount": round(this_week_amount, 2),
            "this_month_amount": round(this_month_amount, 2),
            "daily_breakdown": daily_breakdown,
        }


product_return_repository = ProductReturnRepository()
