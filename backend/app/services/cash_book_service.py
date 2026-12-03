from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional, Tuple, Union
import zoneinfo

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.datetime_utils import normalize_date_range
from app.models.currency import Currency
from app.models.customer import Customer
from app.models.customer_collection import CustomerCollection
from app.models.cash_out import CashOut
from app.models.expense import Expense
from app.models.product import Product
from app.models.stock_adjustment import StockAdjustment
from app.models.product_return import ProductReturn, ProductReturnItem
from app.models.purchase import Purchase, PurchaseItem
from app.models.sale import Sale, SaleItem
from app.models.sale_return import SaleReturn, SaleReturnItem
from app.repositories.setting_repository import setting_repository
from app.schemas.cash_book import (
    CashBookItem,
    CashBookStockItem,
    CashBookSummary,
    SupplierDailyAccount,
    SupplierPrintSummary,
)
from app.services.setting_service import setting_service


class CashBookService:
    """
    Authoritative Financial Service for Daily Cash Book & Cash Ledger.
    Tracks all actual physical CASH inflows and outflows using Decimal precision.
    """

    async def get_cash_book(
        self,
        db: AsyncSession,
        target_date: Optional[Union[date, str]] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
    ) -> CashBookSummary:
        # 1. Fetch business configuration (Timezone, Currency, Business Profile)
        settings = await setting_service.get_business_settings(db)
        tz_str = settings.timezone or "UTC"
        try:
            tz = zoneinfo.ZoneInfo(tz_str)
        except Exception:
            tz = timezone.utc

        currency_symbol = "৳"
        if settings.default_currency_id:
            curr = (await db.execute(select(Currency).where(Currency.id == settings.default_currency_id))).scalar_one_or_none()
            if curr:
                currency_symbol = curr.symbol
        else:
            curr = (await db.execute(select(Currency).where(Currency.is_default == True))).scalar_one_or_none()
            if curr:
                currency_symbol = curr.symbol

        # 2. Determine target business date and UTC boundaries
        if target_date is not None:
            if isinstance(target_date, str):
                target_date_clean = target_date.strip().split("T")[0]
                target_d = date.fromisoformat(target_date_clean)
            else:
                target_d = target_date

            start_dt_local = datetime(target_d.year, target_d.month, target_d.day, 0, 0, 0, 0, tzinfo=tz)
            end_dt_local = datetime(target_d.year, target_d.month, target_d.day, 23, 59, 59, 999999, tzinfo=tz)
            start_utc = start_dt_local.astimezone(timezone.utc)
            end_utc = end_dt_local.astimezone(timezone.utc)
            display_date = target_d.strftime("%Y-%m-%d")
            local_start_date = target_d
            local_end_date = target_d
        elif start_date is not None or end_date is not None:
            norm_start, norm_end = normalize_date_range(start_date, end_date, tz_str=tz_str, default_to_today=True)
            start_utc = norm_start or datetime.now(timezone.utc)
            end_utc = norm_end or datetime.now(timezone.utc)
            s_loc = start_utc.astimezone(tz)
            e_loc = end_utc.astimezone(tz)
            if s_loc.date() == e_loc.date():
                display_date = s_loc.strftime("%Y-%m-%d")
            else:
                display_date = f"{s_loc.strftime('%Y-%m-%d')} to {e_loc.strftime('%Y-%m-%d')}"
            local_start_date = s_loc.date()
            local_end_date = e_loc.date()
        else:
            # Default to today in business timezone
            now_tz = datetime.now(tz)
            today_d = now_tz.date()
            start_dt_local = datetime(today_d.year, today_d.month, today_d.day, 0, 0, 0, 0, tzinfo=tz)
            end_dt_local = datetime(today_d.year, today_d.month, today_d.day, 23, 59, 59, 999999, tzinfo=tz)
            start_utc = start_dt_local.astimezone(timezone.utc)
            end_utc = end_dt_local.astimezone(timezone.utc)
            display_date = today_d.strftime("%Y-%m-%d")
            local_start_date = today_d
            local_end_date = today_d

        # 3. Daily Cash Book Starts From ZERO:
        # Every day starts independently from ZERO (0.00). No prior-day balance is carried forward.
        previous_balance_dec = Decimal("0.00")

        # 4. Query transactions within [start_utc, end_utc]
        raw_transactions = []

        # A. Sales (Cash Received)
        q_curr_sales = (
            select(Sale)
            .options(selectinload(Sale.customer))
            .where(
                Sale.sale_date >= start_utc,
                Sale.sale_date <= end_utc,
                Sale.paid_amount > 0,
            )
        )
        sales_records = (await db.execute(q_curr_sales)).scalars().all()
        for s in sales_records:
            cust_name = s.customer.name if s.customer else "Walk-in Customer"
            cust_code = s.customer.customer_code if (s.customer and s.customer.customer_code) else "—"
            raw_transactions.append({
                "id": f"sale-{s.id}",
                "timestamp": s.sale_date,
                "description": "Sale Product in Cash",
                "code": cust_code,
                "name": cust_name,
                "invoice": s.invoice_no,
                "transaction_type": "cash_sale",
                "debit": Decimal("0.00"),
                "credit": Decimal(str(s.paid_amount)),
            })

        # B. Customer Collections (Cash Received)
        q_curr_cols = (
            select(CustomerCollection)
            .options(selectinload(CustomerCollection.customer))
            .where(
                CustomerCollection.collection_date >= start_utc,
                CustomerCollection.collection_date <= end_utc,
                CustomerCollection.amount > 0,
                func.lower(func.coalesce(CustomerCollection.payment_method, "cash")) == "cash",
            )
        )
        col_records = (await db.execute(q_curr_cols)).scalars().all()
        for c in col_records:
            cust_name = c.customer.name if c.customer else "Customer"
            cust_code = c.customer.customer_code if (c.customer and c.customer.customer_code) else (c.reference_no or "—")
            raw_transactions.append({
                "id": f"col-{c.id}",
                "timestamp": c.collection_date,
                "description": "Customer Collection",
                "code": cust_code,
                "name": cust_name,
                "invoice": c.collection_no,
                "transaction_type": "collection",
                "debit": Decimal("0.00"),
                "credit": Decimal(str(c.amount)),
            })

        # C. Expenses (Cash Outflow)
        q_curr_expenses = (
            select(Expense)
            .options(selectinload(Expense.category))
            .where(
                Expense.expense_date >= start_utc,
                Expense.expense_date <= end_utc,
                Expense.amount > 0,
                func.lower(func.coalesce(Expense.payment_method, "cash")) == "cash",
            )
        )
        exp_records = (await db.execute(q_curr_expenses)).scalars().all()
        for e in exp_records:
            cat_name = e.category.name if e.category else "Expense"
            desc = e.description.strip() if (e.description and e.description.strip()) else cat_name
            raw_transactions.append({
                "id": f"exp-{e.id}",
                "timestamp": e.expense_date,
                "description": desc,
                "code": e.reference_no or "—",
                "name": cat_name,
                "invoice": e.voucher_no,
                "transaction_type": "expense",
                "debit": Decimal(str(e.amount)),
                "credit": Decimal("0.00"),
            })

        # D. Cash Out (Non-Expense Cash Outflow)
        q_curr_cash_outs = (
            select(CashOut)
            .where(
                CashOut.cash_out_date >= start_utc,
                CashOut.cash_out_date <= end_utc,
                CashOut.amount > 0,
            )
        )
        co_records = (await db.execute(q_curr_cash_outs)).scalars().all()
        for co in co_records:
            desc = f"Cash Out - {co.reason.strip()}" if co.reason else "Cash Out"
            raw_transactions.append({
                "id": f"co-{co.id}",
                "timestamp": co.cash_out_date,
                "description": desc,
                "code": co.cash_out_no,
                "name": co.reason.strip(),
                "invoice": co.cash_out_no,
                "transaction_type": "cash_out",
                "debit": Decimal(str(co.amount)),
                "credit": Decimal("0.00"),
            })

        # E. Sale Return Cash Refunds (Cash Outflow)
        q_curr_sret_refunds = (
            select(SaleReturn)
            .options(selectinload(SaleReturn.customer))
            .where(
                SaleReturn.return_date >= start_utc,
                SaleReturn.return_date <= end_utc,
                SaleReturn.refund_amount > 0,
            )
        )
        sret_refund_records = (await db.execute(q_curr_sret_refunds)).scalars().all()
        for sr in sret_refund_records:
            cust_name = sr.customer.name if sr.customer else "Walk-in Customer"
            cust_code = sr.customer.customer_code if (sr.customer and sr.customer.customer_code) else "—"
            desc = (
                f"Sale Return Refund - {sr.reason.strip()}"
                if (sr.reason and sr.reason.strip())
                else "Sale Return Refund"
            )
            raw_transactions.append({
                "id": f"sret-{sr.id}",
                "timestamp": sr.return_date,
                "description": desc,
                "code": cust_code,
                "name": cust_name,
                "invoice": sr.return_no,
                "transaction_type": "sale_return",
                "debit": Decimal(str(sr.refund_amount)),
                "credit": Decimal("0.00"),
            })

        # 5. Sort transactions chronologically (normalize naive datetimes e.g. from SQLite)
        def _ts_utc(ts: datetime) -> datetime:
            return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)

        raw_transactions.sort(key=lambda item: (_ts_utc(item["timestamp"]), item["id"]))

        # 6. Build formatted Cash Book Items with Running Balance starting from ZERO (0.00)
        items: List[CashBookItem] = []
        running_balance = Decimal("0.00")
        total_credit_dec = Decimal("0.00")
        total_debit_dec = Decimal("0.00")
        total_expense_dec = Decimal("0.00")
        total_cash_out_dec = Decimal("0.00")
        total_refund_dec = Decimal("0.00")

        # Opening row for Previous / Opening Balance = 0.00
        start_local_dt = start_utc.astimezone(tz)
        opening_item = CashBookItem(
            id="opening-balance",
            date=start_utc,
            formatted_date=start_local_dt.strftime("%d-%m-%Y"),
            formatted_time="—",
            description="Opening Balance",
            code="—",
            name="—",
            invoice="—",
            transaction_type="opening_balance",
            debit=0.0,
            credit=0.0,
            balance=0.0,
        )
        items.append(opening_item)

        for tx in raw_transactions:
            credit_val = tx["credit"]
            debit_val = tx["debit"]
            total_credit_dec += credit_val
            total_debit_dec += debit_val

            tx_type = tx["transaction_type"]
            if tx_type == "expense":
                total_expense_dec += debit_val
            elif tx_type == "cash_out":
                total_cash_out_dec += debit_val
            elif tx_type == "sale_return":
                total_refund_dec += debit_val

            running_balance = (running_balance + credit_val - debit_val).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )

            tx_utc_dt = _ts_utc(tx["timestamp"])
            tx_local_dt = tx_utc_dt.astimezone(tz)
            items.append(
                CashBookItem(
                    id=tx["id"],
                    date=tx["timestamp"],
                    formatted_date=tx_local_dt.strftime("%d-%m-%Y"),
                    formatted_time=tx_local_dt.strftime("%I:%M %p"),
                    description=tx["description"],
                    code=tx["code"],
                    name=tx["name"],
                    invoice=tx["invoice"],
                    transaction_type=tx["transaction_type"],
                    debit=float(debit_val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
                    credit=float(credit_val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
                    balance=float(running_balance),
                )
            )

        closing_cash_dec = (total_credit_dec - total_debit_dec).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        # 7. Fetch Owner-configured Supplier Print daily statement if configured
        supplier_summary = None
        try:
            supplier_print_setting = await setting_repository.get_by_key(db, "supplier_print_supplier_id")
            if supplier_print_setting and supplier_print_setting.value and supplier_print_setting.value.strip():
                supplier_id = supplier_print_setting.value.strip()
                from app.services.supplier_service import supplier_service
                daily_data = await supplier_service.get_supplier_daily_accounts(
                    db=db,
                    supplier_id=supplier_id,
                    start_date_local=local_start_date,
                    end_date_local=local_end_date,
                    tz=tz,
                )
                supplier_summary = SupplierPrintSummary(
                    supplier_id=daily_data["supplier_id"],
                    supplier_name=daily_data["supplier_name"],
                    supplier_code=daily_data.get("supplier_code"),
                    company_name=daily_data.get("company_name"),
                    phone=daily_data.get("phone"),
                    previous_due=daily_data["previous_due"],
                    purchase_amount=daily_data["purchase_amount"],
                    return_amount=daily_data["return_amount"],
                    payment_amount=daily_data["payment_amount"],
                    closing_due=daily_data["closing_due"],
                    daily_accounts=[
                        SupplierDailyAccount(**da) for da in daily_data["daily_accounts"]
                    ],
                )
        except Exception:
            supplier_summary = None

        stock_summary: List[CashBookStockItem] = []
        tracked_customer_name: Optional[str] = None
        try:
            cust_setting = await setting_repository.get_by_key(db, "stock_report_customer_id")
            configured_customer_id = (
                cust_setting.value.strip()
                if cust_setting and cust_setting.value and cust_setting.value.strip()
                else None
            )
            if configured_customer_id:
                cust_obj = (
                    await db.execute(select(Customer).where(Customer.id == configured_customer_id))
                ).scalar_one_or_none()
                if cust_obj:
                    tracked_customer_name = cust_obj.name
                else:
                    configured_customer_id = None

            active_products = (
                await db.execute(
                    select(Product)
                    .where(Product.status == "active", Product.product_type != "FARM")
                    .order_by(Product.created_at.asc(), Product.name.asc())
                )
            ).scalars().all()

            if active_products:
                day_purch_map = dict(
                    (
                        await db.execute(
                            select(PurchaseItem.product_id, func.coalesce(func.sum(PurchaseItem.quantity), 0.0))
                            .join(Purchase, PurchaseItem.purchase_id == Purchase.id)
                            .where(Purchase.purchase_date >= start_utc, Purchase.purchase_date <= end_utc)
                            .group_by(PurchaseItem.product_id)
                        )
                    ).all()
                )
                day_pret_map = dict(
                    (
                        await db.execute(
                            select(ProductReturnItem.product_id, func.coalesce(func.sum(ProductReturnItem.quantity), 0.0))
                            .join(ProductReturn, ProductReturnItem.product_return_id == ProductReturn.id)
                            .where(ProductReturn.return_date >= start_utc, ProductReturn.return_date <= end_utc)
                            .group_by(ProductReturnItem.product_id)
                        )
                    ).all()
                )
                day_sales_map = dict(
                    (
                        await db.execute(
                            select(SaleItem.product_id, func.coalesce(func.sum(SaleItem.quantity), 0.0))
                            .join(Sale, SaleItem.sale_id == Sale.id)
                            .where(Sale.sale_date >= start_utc, Sale.sale_date <= end_utc)
                            .group_by(SaleItem.product_id)
                        )
                    ).all()
                )
                cash_qty_case = case(
                    (Sale.grand_total > 0, SaleItem.quantity * (Sale.paid_amount / Sale.grand_total)),
                    (Sale.paid_amount > 0, SaleItem.quantity),
                    else_=0.0,
                )
                day_cash_sales_map = dict(
                    (
                        await db.execute(
                            select(SaleItem.product_id, func.coalesce(func.sum(cash_qty_case), 0.0))
                            .join(Sale, SaleItem.sale_id == Sale.id)
                            .where(Sale.sale_date >= start_utc, Sale.sale_date <= end_utc)
                            .group_by(SaleItem.product_id)
                        )
                    ).all()
                )
                due_qty_case = case(
                    (Sale.grand_total > 0, SaleItem.quantity * (Sale.due_amount / Sale.grand_total)),
                    (Sale.paid_amount <= 0, SaleItem.quantity),
                    else_=0.0,
                )
                day_due_sales_map = dict(
                    (
                        await db.execute(
                            select(SaleItem.product_id, func.coalesce(func.sum(due_qty_case), 0.0))
                            .join(Sale, SaleItem.sale_id == Sale.id)
                            .where(Sale.sale_date >= start_utc, Sale.sale_date <= end_utc)
                            .group_by(SaleItem.product_id)
                        )
                    ).all()
                )
                day_tracked_sales_map = {}
                if configured_customer_id:
                    day_tracked_sales_map = dict(
                        (
                            await db.execute(
                                select(SaleItem.product_id, func.coalesce(func.sum(SaleItem.quantity), 0.0))
                                .join(Sale, SaleItem.sale_id == Sale.id)
                                .where(
                                    Sale.sale_date >= start_utc,
                                    Sale.sale_date <= end_utc,
                                    Sale.customer_id == configured_customer_id,
                                )
                                .group_by(SaleItem.product_id)
                            )
                        ).all()
                    )

                day_sret_map = dict(
                    (
                        await db.execute(
                            select(SaleReturnItem.product_id, func.coalesce(func.sum(SaleReturnItem.quantity), 0.0))
                            .join(SaleReturn, SaleReturnItem.sale_return_id == SaleReturn.id)
                            .where(SaleReturn.return_date >= start_utc, SaleReturn.return_date <= end_utc)
                            .group_by(SaleReturnItem.product_id)
                        )
                    ).all()
                )

                after_purch_map = dict(
                    (
                        await db.execute(
                            select(PurchaseItem.product_id, func.coalesce(func.sum(PurchaseItem.quantity), 0.0))
                            .join(Purchase, PurchaseItem.purchase_id == Purchase.id)
                            .where(Purchase.purchase_date > end_utc)
                            .group_by(PurchaseItem.product_id)
                        )
                    ).all()
                )
                after_pret_map = dict(
                    (
                        await db.execute(
                            select(ProductReturnItem.product_id, func.coalesce(func.sum(ProductReturnItem.quantity), 0.0))
                            .join(ProductReturn, ProductReturnItem.product_return_id == ProductReturn.id)
                            .where(ProductReturn.return_date > end_utc)
                            .group_by(ProductReturnItem.product_id)
                        )
                    ).all()
                )
                after_sales_map = dict(
                    (
                        await db.execute(
                            select(SaleItem.product_id, func.coalesce(func.sum(SaleItem.quantity), 0.0))
                            .join(Sale, SaleItem.sale_id == Sale.id)
                            .where(Sale.sale_date > end_utc)
                            .group_by(SaleItem.product_id)
                        )
                    ).all()
                )
                after_sret_map = dict(
                    (
                        await db.execute(
                            select(SaleReturnItem.product_id, func.coalesce(func.sum(SaleReturnItem.quantity), 0.0))
                            .join(SaleReturn, SaleReturnItem.sale_return_id == SaleReturn.id)
                            .where(SaleReturn.return_date > end_utc)
                            .group_by(SaleReturnItem.product_id)
                        )
                    ).all()
                )

                day_adj_rows = (
                    await db.execute(
                        select(
                            StockAdjustment.product_id,
                            StockAdjustment.adjustment_type,
                            func.coalesce(func.sum(StockAdjustment.quantity_change), 0.0),
                        )
                        .where(
                            StockAdjustment.adjustment_date >= start_utc,
                            StockAdjustment.adjustment_date <= end_utc,
                        )
                        .group_by(StockAdjustment.product_id, StockAdjustment.adjustment_type)
                    )
                ).all()
                day_tracked_adj_map: dict[str, float] = {}
                day_direct_adj_map: dict[str, float] = {}
                for pid, adj_t, qty_sum in day_adj_rows:
                    if adj_t == "tracked":
                        day_tracked_adj_map[pid] = float(qty_sum or 0.0)
                    elif adj_t == "direct":
                        day_direct_adj_map[pid] = float(qty_sum or 0.0)

                after_adj_map = dict(
                    (
                        await db.execute(
                            select(
                                StockAdjustment.product_id,
                                func.coalesce(func.sum(StockAdjustment.quantity_change), 0.0),
                            )
                            .where(StockAdjustment.adjustment_date > end_utc)
                            .group_by(StockAdjustment.product_id)
                        )
                    ).all()
                )

                for prod in active_products:
                    live_stock = float(prod.current_stock or 0.0)
                    after_in = (float(after_purch_map.get(prod.id, 0.0)) - float(after_pret_map.get(prod.id, 0.0))) + float(
                        after_sret_map.get(prod.id, 0.0)
                    )
                    after_out = float(after_sales_map.get(prod.id, 0.0))
                    after_adj = float(after_adj_map.get(prod.id, 0.0))
                    closing_stock = round(live_stock - after_in + after_out - after_adj, 4)
                    if abs(closing_stock) < 1e-6:
                        closing_stock = 0.0

                    day_purch = round(float(day_purch_map.get(prod.id, 0.0)) - float(day_pret_map.get(prod.id, 0.0)), 4)
                    if abs(day_purch) < 1e-6:
                        day_purch = 0.0

                    tracked_sold = round(float(day_tracked_sales_map.get(prod.id, 0.0)), 4)
                    if abs(tracked_sold) < 1e-6:
                        tracked_sold = 0.0

                    gross_sales = float(day_sales_map.get(prod.id, 0.0))
                    sret_qty = round(float(day_sret_map.get(prod.id, 0.0)), 4)
                    if abs(sret_qty) < 1e-6:
                        sret_qty = 0.0

                    # Regular sales = Gross sales - tracked customer sales (returns are reported separately)
                    regular_sold = round(max(0.0, gross_sales - tracked_sold), 4)
                    if abs(regular_sold) < 1e-6:
                        regular_sold = 0.0

                    # Total gross sales across all parties
                    day_sold = round(regular_sold + tracked_sold, 4)
                    if abs(day_sold) < 1e-6:
                        day_sold = 0.0

                    # Cash and Due breakdown
                    cash_sold = round(float(day_cash_sales_map.get(prod.id, 0.0)), 4)
                    due_sold = round(float(day_due_sales_map.get(prod.id, 0.0)), 4)
                    if abs(cash_sold) < 1e-6:
                        cash_sold = 0.0
                    if abs(due_sold) < 1e-6:
                        due_sold = 0.0

                    tracked_adj = round(float(day_tracked_adj_map.get(prod.id, 0.0)), 4)
                    if abs(tracked_adj) < 1e-6:
                        tracked_adj = 0.0
                    direct_adj = round(float(day_direct_adj_map.get(prod.id, 0.0)), 4)
                    if abs(direct_adj) < 1e-6:
                        direct_adj = 0.0
                    total_adj = round(tracked_adj + direct_adj, 4)

                    previous_stock = round(closing_stock - day_purch - sret_qty + day_sold - total_adj, 4)
                    if abs(previous_stock) < 1e-6:
                        previous_stock = 0.0

                    if (
                        previous_stock != 0
                        or day_purch != 0
                        or sret_qty != 0
                        or day_sold != 0
                        or tracked_adj != 0
                        or direct_adj != 0
                        or closing_stock != 0
                    ):
                        stock_summary.append(
                            CashBookStockItem(
                                product_id=prod.id,
                                product_name=prod.name,
                                unit=prod.unit or "pcs",
                                previous_stock=previous_stock,
                                purchases=day_purch,
                                sale_returns=sret_qty,
                                cash_sales=cash_sold,
                                due_sales=due_sold,
                                regular_sales=regular_sold,
                                tracked_customer_sales=tracked_sold,
                                sales=day_sold,
                                stock_adjustment=tracked_adj,
                                closing_stock=closing_stock,
                            )
                        )
        except Exception:
            stock_summary = []
            tracked_customer_name = None

        return CashBookSummary(
            date=display_date,
            start_date=start_utc,
            end_date=end_utc,
            timezone=tz_str,
            currency_symbol=currency_symbol,
            previous_balance=0.0,
            today_cash_received=float(total_credit_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            today_cash_expense=float(total_expense_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            total_expense=float(total_expense_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            today_cash_out=float(total_cash_out_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            total_cash_out=float(total_cash_out_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            total_purchase_paid=0.0,
            total_supplier_paid=0.0,
            total_refund_paid=float(total_refund_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            cash_in_hand=float(closing_cash_dec),
            total_cash_received=float(total_credit_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            total_cash_paid=float(total_debit_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            closing_cash_balance=float(closing_cash_dec),
            company_name=settings.business_name,
            company_address=settings.business_address,
            company_phone=settings.business_phone,
            company_logo=settings.business_logo,
            items=items,
            supplier_summary=supplier_summary,
            tracked_customer_name=tracked_customer_name,
            stock_summary=stock_summary,
        )


cash_book_service = CashBookService()
