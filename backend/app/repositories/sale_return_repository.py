from datetime import datetime
from typing import Dict, Optional, Sequence
from sqlalchemy import case, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.datetime_utils import get_preset_date_ranges
from app.models.customer import Customer
from app.models.sale import Sale
from app.models.sale_return import SaleReturn, SaleReturnItem
from app.repositories.base import BaseRepository
from app.schemas.sale_return import SaleReturnCreate, SaleReturnUpdate


class SaleReturnRepository(BaseRepository[SaleReturn, SaleReturnCreate, SaleReturnUpdate]):
    def __init__(self):
        super().__init__(SaleReturn)

    def _apply_filters(
        self,
        query,
        *,
        search: Optional[str] = None,
        customer_id: Optional[str] = None,
        sale_id: Optional[str] = None,
        product_id: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        include_product_exists: bool = True,
    ):
        if search and search.strip():
            pattern = f"%{search.strip()}%"
            query = query.where(
                or_(
                    SaleReturn.return_no.ilike(pattern),
                    SaleReturn.reason.ilike(pattern),
                    Sale.invoice_no.ilike(pattern),
                    Customer.name.ilike(pattern),
                    Customer.customer_code.ilike(pattern),
                    Customer.phone.ilike(pattern),
                )
            )

        if customer_id and customer_id.strip():
            query = query.where(SaleReturn.customer_id == customer_id.strip())

        if sale_id and sale_id.strip():
            query = query.where(SaleReturn.sale_id == sale_id.strip())

        if include_product_exists and product_id and product_id.strip():
            clean_product_id = product_id.strip()
            query = query.where(
                exists().where(
                    SaleReturnItem.sale_return_id == SaleReturn.id,
                    SaleReturnItem.product_id == clean_product_id,
                )
            )

        if start_date:
            query = query.where(SaleReturn.return_date >= start_date)

        if end_date:
            query = query.where(SaleReturn.return_date <= end_date)

        return query

    async def get_by_return_no(self, db: AsyncSession, return_no: str) -> Optional[SaleReturn]:
        query = select(SaleReturn).where(SaleReturn.return_no == return_no)
        result = await db.execute(query)
        return result.scalars().first()

    async def generate_return_no(self, db: AsyncSession) -> str:
        """Generates unique sale return voucher number in format SR-00001."""
        query = select(func.count(SaleReturn.id))
        result = await db.execute(query)
        count = (result.scalar() or 0) + 1

        candidate = f"SR-{count:05d}"
        while await self.get_by_return_no(db, candidate):
            count += 1
            candidate = f"SR-{count:05d}"

        return candidate

    async def get_filtered(
        self,
        db: AsyncSession,
        *,
        skip: int = 0,
        limit: int = 100,
        search: Optional[str] = None,
        customer_id: Optional[str] = None,
        sale_id: Optional[str] = None,
        product_id: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        sort_by: Optional[str] = "newest",
    ) -> tuple[Sequence[SaleReturn], int]:
        query = (
            select(SaleReturn)
            .join(Customer, SaleReturn.customer_id == Customer.id)
            .outerjoin(Sale, SaleReturn.sale_id == Sale.id)
        )
        query = self._apply_filters(
            query,
            search=search,
            customer_id=customer_id,
            sale_id=sale_id,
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
            query = query.order_by(SaleReturn.return_date.asc(), SaleReturn.created_at.asc())
        elif sort_by == "amount_desc":
            query = query.order_by(SaleReturn.grand_total.desc(), SaleReturn.created_at.desc())
        elif sort_by == "amount_asc":
            query = query.order_by(SaleReturn.grand_total.asc(), SaleReturn.created_at.desc())
        else:
            query = query.order_by(SaleReturn.return_date.desc(), SaleReturn.created_at.desc())

        # Pagination & Relationships
        query = (
            query.offset(skip)
            .limit(limit)
            .options(
                selectinload(SaleReturn.customer),
                selectinload(SaleReturn.sale),
                selectinload(SaleReturn.user),
                selectinload(SaleReturn.items).selectinload(SaleReturnItem.product),
            )
        )

        result = await db.execute(query)
        returns = result.scalars().all()

        return returns, total

    async def get_previously_returned_quantities(
        self, db: AsyncSession, sale_id: str, exclude_return_id: Optional[str] = None
    ) -> Dict[str, float]:
        """Returns dict mapping product_id -> sum of returned quantity for a sale."""
        query = (
            select(
                SaleReturnItem.product_id,
                func.coalesce(func.sum(SaleReturnItem.quantity), 0.0),
            )
            .join(SaleReturn, SaleReturnItem.sale_return_id == SaleReturn.id)
            .where(SaleReturn.sale_id == sale_id)
        )

        if exclude_return_id:
            query = query.where(SaleReturn.id != exclude_return_id)

        query = query.group_by(SaleReturnItem.product_id)
        result = await db.execute(query)

        return {str(row[0]): float(row[1]) for row in result.all()}

    async def get_report_data(
        self,
        db: AsyncSession,
        *,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        search: Optional[str] = None,
        customer_id: Optional[str] = None,
        product_id: Optional[str] = None,
    ) -> dict:
        preset_bounds = get_preset_date_ranges()
        today_start, today_end = preset_bounds["today"]
        yesterday_start, yesterday_end = preset_bounds["yesterday"]
        week_start, _ = preset_bounds["this_week"]
        month_start, _ = preset_bounds["this_month"]

        date_trunc_col = func.date(SaleReturn.return_date)
        clean_product_id = product_id.strip() if product_id and product_id.strip() else None

        if clean_product_id:
            refund_expr = case(
                (
                    SaleReturn.grand_total > 0,
                    SaleReturnItem.total_price * (SaleReturn.refund_amount / SaleReturn.grand_total),
                ),
                else_=0.0,
            )
            sum_query = (
                select(
                    func.coalesce(func.sum(SaleReturnItem.total_price), 0.0),
                    func.coalesce(func.sum(refund_expr), 0.0),
                    func.count(func.distinct(SaleReturn.id)),
                    func.coalesce(func.sum(SaleReturnItem.quantity), 0.0),
                )
                .join(SaleReturn, SaleReturnItem.sale_return_id == SaleReturn.id)
                .join(Customer, SaleReturn.customer_id == Customer.id)
                .outerjoin(Sale, SaleReturn.sale_id == Sale.id)
                .where(SaleReturnItem.product_id == clean_product_id)
            )
            sum_query = self._apply_filters(
                sum_query,
                search=search,
                customer_id=customer_id,
                start_date=start_date,
                end_date=end_date,
                include_product_exists=False,
            )
            row = (await db.execute(sum_query)).first()
            total_returned_amount = float(row[0]) if row else 0.0
            total_refund_amount = float(row[1]) if row else 0.0
            total_returns_count = int(row[2]) if row else 0
            total_return_units = float(row[3]) if row else 0.0

            daily_query = (
                select(
                    date_trunc_col,
                    func.coalesce(func.sum(SaleReturnItem.total_price), 0.0),
                    func.count(func.distinct(SaleReturn.id)),
                )
                .join(SaleReturn, SaleReturnItem.sale_return_id == SaleReturn.id)
                .join(Customer, SaleReturn.customer_id == Customer.id)
                .outerjoin(Sale, SaleReturn.sale_id == Sale.id)
                .where(SaleReturnItem.product_id == clean_product_id)
            )
            daily_query = self._apply_filters(
                daily_query,
                search=search,
                customer_id=customer_id,
                start_date=start_date,
                end_date=end_date,
                include_product_exists=False,
            )
            daily_query = daily_query.group_by(date_trunc_col).order_by(date_trunc_col.desc())
        else:
            sum_query = (
                select(
                    func.coalesce(func.sum(SaleReturn.grand_total), 0.0),
                    func.coalesce(func.sum(SaleReturn.refund_amount), 0.0),
                    func.count(SaleReturn.id),
                )
                .join(Customer, SaleReturn.customer_id == Customer.id)
                .outerjoin(Sale, SaleReturn.sale_id == Sale.id)
            )
            sum_query = self._apply_filters(
                sum_query,
                search=search,
                customer_id=customer_id,
                start_date=start_date,
                end_date=end_date,
            )
            row = (await db.execute(sum_query)).first()
            total_returned_amount = float(row[0]) if row else 0.0
            total_refund_amount = float(row[1]) if row else 0.0
            total_returns_count = int(row[2]) if row else 0

            units_query = (
                select(func.coalesce(func.sum(SaleReturnItem.quantity), 0.0))
                .join(SaleReturn, SaleReturnItem.sale_return_id == SaleReturn.id)
                .join(Customer, SaleReturn.customer_id == Customer.id)
                .outerjoin(Sale, SaleReturn.sale_id == Sale.id)
            )
            units_query = self._apply_filters(
                units_query,
                search=search,
                customer_id=customer_id,
                start_date=start_date,
                end_date=end_date,
            )
            total_return_units = float((await db.execute(units_query)).scalar() or 0.0)

            daily_query = (
                select(
                    date_trunc_col,
                    func.coalesce(func.sum(SaleReturn.grand_total), 0.0),
                    func.count(SaleReturn.id),
                )
                .join(Customer, SaleReturn.customer_id == Customer.id)
                .outerjoin(Sale, SaleReturn.sale_id == Sale.id)
            )
            daily_query = self._apply_filters(
                daily_query,
                search=search,
                customer_id=customer_id,
                start_date=start_date,
                end_date=end_date,
            )
            daily_query = daily_query.group_by(date_trunc_col).order_by(date_trunc_col.desc())

        async def _get_sum_for_range(s_date: datetime, e_date: datetime) -> float:
            q = select(func.coalesce(func.sum(SaleReturn.grand_total), 0.0)).where(
                SaleReturn.return_date >= s_date,
                SaleReturn.return_date <= e_date,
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
            "total_refund_amount": round(total_refund_amount, 2),
            "total_return_units": round(total_return_units, 4),
            "today_amount": round(today_amount, 2),
            "yesterday_amount": round(yesterday_amount, 2),
            "this_week_amount": round(this_week_amount, 2),
            "this_month_amount": round(this_month_amount, 2),
            "daily_breakdown": daily_breakdown,
        }


sale_return_repository = SaleReturnRepository()
