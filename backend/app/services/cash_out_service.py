import json
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Set, Tuple
from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.text_utils import format_clean_amount, strip_bengali_diacritics_for_fuzzy
from app.exceptions.custom import BadRequestException, NotFoundException
from app.models.activity_log import ActivityLog
from app.models.cash_out import CashOut
from app.models.customer import Customer
from app.models.customer_collection import CustomerCollection
from app.models.sale import Sale
from app.models.user import User
from app.repositories.customer_repository import customer_repository
from app.schemas.cash_out import CashOutCreate, CashOutResponse, CashOutUpdate


class CashOutService:
    async def _generate_cash_out_no(self, db: AsyncSession) -> str:
        """Generates sequential voucher number, e.g. CO-00001"""
        res = await db.execute(select(CashOut.cash_out_no))
        existing = set(res.scalars().all())
        max_num = 0
        for v in existing:
            if v and v.startswith("CO-"):
                try:
                    num = int(v.replace("CO-", "", 1))
                    if num > max_num:
                        max_num = num
                except ValueError:
                    pass

        candidate_num = max_num + 1
        candidate = f"CO-{candidate_num:05d}"
        while candidate in existing:
            candidate_num += 1
            candidate = f"CO-{candidate_num:05d}"
        return candidate

    async def create_cash_out(
        self, db: AsyncSession, user_id: str, data: CashOutCreate, *, commit: bool = True
    ) -> CashOutResponse:
        if data.amount <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cash out amount must be greater than 0.",
            )

        if not data.reason or not data.reason.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Reason for cash out is required.",
            )

        cash_out_no = await self._generate_cash_out_no(db)

        # Ensure timezone-aware UTC datetime
        dt = data.cash_out_date
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)

        cash_out = CashOut(
            cash_out_no=cash_out_no,
            amount=data.amount,
            cash_out_date=dt,
            reason=data.reason.strip(),
            notes=data.notes.strip() if data.notes else None,
            created_by_id=user_id,
        )
        db.add(cash_out)
        if commit:
            await db.commit()
        else:
            await db.flush()
        await db.refresh(cash_out)

        # Fetch with user
        user_res = await db.execute(select(User.full_name).where(User.id == user_id))
        user_name = user_res.scalar_one_or_none()

        return CashOutResponse(
            id=cash_out.id,
            cash_out_no=cash_out.cash_out_no,
            amount=cash_out.amount,
            cash_out_date=cash_out.cash_out_date,
            reason=cash_out.reason,
            notes=cash_out.notes,
            note=cash_out.notes,
            created_by_id=cash_out.created_by_id,
            created_by_name=user_name,
            created_at=cash_out.created_at,
            updated_at=cash_out.updated_at,
        )

    async def get_cash_outs(
        self,
        db: AsyncSession,
        skip: int = 0,
        limit: int = 50,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        search: Optional[str] = None,
    ) -> Tuple[List[CashOutResponse], int]:
        query = select(CashOut).options(selectinload(CashOut.created_by))
        count_query = select(func.count(CashOut.id))

        if start_date:
            query = query.where(CashOut.cash_out_date >= start_date)
            count_query = count_query.where(CashOut.cash_out_date >= start_date)
        if end_date:
            query = query.where(CashOut.cash_out_date <= end_date)
            count_query = count_query.where(CashOut.cash_out_date <= end_date)
        if search:
            pattern = f"%{search.strip()}%"
            query = query.where(
                (CashOut.reason.ilike(pattern))
                | (CashOut.cash_out_no.ilike(pattern))
                | (CashOut.notes.ilike(pattern))
            )
            count_query = count_query.where(
                (CashOut.reason.ilike(pattern))
                | (CashOut.cash_out_no.ilike(pattern))
                | (CashOut.notes.ilike(pattern))
            )

        query = query.order_by(CashOut.cash_out_date.desc(), CashOut.created_at.desc()).offset(skip).limit(limit)

        total = (await db.execute(count_query)).scalar() or 0
        records = (await db.execute(query)).scalars().all()

        items = [
            CashOutResponse(
                id=r.id,
                cash_out_no=r.cash_out_no,
                amount=r.amount,
                cash_out_date=r.cash_out_date,
                reason=r.reason,
                notes=r.notes,
                note=r.notes,
                created_by_id=r.created_by_id,
                created_by_name=r.created_by.full_name if r.created_by else None,
                created_at=r.created_at,
                updated_at=r.updated_at,
            )
            for r in records
        ]
        return items, total

    async def get_cash_out(self, db: AsyncSession, cash_out_id: str) -> CashOutResponse:
        result = await db.execute(
            select(CashOut).options(selectinload(CashOut.created_by)).where(CashOut.id == cash_out_id)
        )
        record = result.scalar_one_or_none()
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Cash out voucher not found.",
            )
        return CashOutResponse(
            id=record.id,
            cash_out_no=record.cash_out_no,
            amount=record.amount,
            cash_out_date=record.cash_out_date,
            reason=record.reason,
            notes=record.notes,
            note=record.notes,
            created_by_id=record.created_by_id,
            created_by_name=record.created_by.full_name if record.created_by else None,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )

    async def update_cash_out(
        self, db: AsyncSession, cash_out_id: str, data: CashOutUpdate
    ) -> CashOutResponse:
        result = await db.execute(
            select(CashOut).options(selectinload(CashOut.created_by)).where(CashOut.id == cash_out_id)
        )
        record = result.scalar_one_or_none()
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Cash out voucher not found.",
            )

        if data.amount is not None:
            if data.amount <= 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Cash out amount must be greater than 0.",
                )
            record.amount = data.amount

        if data.cash_out_date is not None:
            dt = data.cash_out_date
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            else:
                dt = dt.astimezone(timezone.utc)
            record.cash_out_date = dt

        if data.reason is not None:
            if not data.reason.strip():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Reason for cash out cannot be empty.",
                )
            record.reason = data.reason.strip()

        if data.notes is not None:
            record.notes = data.notes.strip() if data.notes.strip() else None

        record.updated_at = datetime.now(timezone.utc)
        await db.commit()
        await db.refresh(record)

        return CashOutResponse(
            id=record.id,
            cash_out_no=record.cash_out_no,
            amount=record.amount,
            cash_out_date=record.cash_out_date,
            reason=record.reason,
            notes=record.notes,
            note=record.notes,
            created_by_id=record.created_by_id,
            created_by_name=record.created_by.full_name if record.created_by else None,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )

    async def delete_cash_out(self, db: AsyncSession, cash_out_id: str) -> None:
        result = await db.execute(select(CashOut).where(CashOut.id == cash_out_id))
        record = result.scalar_one_or_none()
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Cash out voucher not found.",
            )
        await db.delete(record)
        await db.commit()

    def format_smart_reason(
        self,
        *,
        source_type: str,
        customer_name: Optional[str] = None,
        amount: Optional[float] = None,
        reason_style: str = "with_amount",
        custom_reason: Optional[str] = None,
    ) -> str:
        """Build default Bengali cash-out reason unless an explicit custom reason was entered."""
        if custom_reason and custom_reason.strip():
            return custom_reason.strip()
        if source_type == "customer_collection" and customer_name:
            if reason_style == "short":
                return f"{customer_name} এর টাকা জমা"
            amt_str = format_clean_amount(amount or 0.0)
            return f"{customer_name} এর {amt_str} টাকা জমা"
        if source_type == "cash_sale":
            if reason_style == "short":
                return "নগদ বিক্রি এর টাকা জমা"
            if reason_style == "with_amount_cash_sale" and amount is not None:
                return f"নগদ বিক্রি এর {format_clean_amount(amount)} টাকা জমা"
            return "নগদ বিক্রি এর টাকা জমা"
        raise BadRequestException("Reason is required for non-collection cash out entries.")

    async def _load_smart_cash_out_audit_links(
        self, db: AsyncSession, cash_out_ids: Set[str]
    ) -> Dict[str, Tuple[Optional[str], Optional[str]]]:
        links: Dict[str, Tuple[Optional[str], Optional[str]]] = {}
        if not cash_out_ids:
            return links
        log_rows = (
            await db.execute(
                select(ActivityLog)
                .where(ActivityLog.action.in_(["mcp.create_cash_out", "cash_out.smart_create"]))
                .order_by(ActivityLog.created_at.desc())
                .limit(500)
            )
        ).scalars().all()
        for row in log_rows:
            if not row.payload:
                continue
            try:
                pl = json.loads(row.payload)
            except Exception:
                continue
            co_id = pl.get("cash_out_id")
            if co_id in cash_out_ids and co_id not in links:
                links[co_id] = (pl.get("source_type"), pl.get("customer_id"))
        return links

    async def inspect_customer_day_cash_outs(
        self,
        db: AsyncSession,
        *,
        customer: Customer,
        day_start_utc: datetime,
        day_end_utc: datetime,
    ) -> Tuple[Decimal, Decimal, Decimal]:
        """Return `(already_cashed_dec, collected_total_dec, remaining_dec)` for `customer` within day bounds."""
        day_cos = (
            await db.execute(
                select(CashOut).where(
                    CashOut.cash_out_date >= day_start_utc,
                    CashOut.cash_out_date <= day_end_utc,
                )
            )
        ).scalars().all()
        day_co_ids = {co.id for co in day_cos}
        audit_links = await self._load_smart_cash_out_audit_links(db, day_co_ids)
        linked_co_ids = {
            co_id
            for co_id, (src, cid) in audit_links.items()
            if src == "customer_collection" and cid == customer.id
        }

        cust_norm = strip_bengali_diacritics_for_fuzzy(customer.name)
        already_cashed_dec = Decimal("0.00")
        for existing_co in day_cos:
            hay = strip_bengali_diacritics_for_fuzzy(f"{existing_co.reason or ''} {existing_co.notes or ''}")
            if existing_co.id in linked_co_ids or (len(cust_norm) >= 2 and cust_norm in hay):
                already_cashed_dec += Decimal(str(existing_co.amount or 0.0))

        col_sum_raw = (
            await db.execute(
                select(func.coalesce(func.sum(CustomerCollection.amount), 0.0)).where(
                    CustomerCollection.customer_id == customer.id,
                    CustomerCollection.collection_date >= day_start_utc,
                    CustomerCollection.collection_date <= day_end_utc,
                )
            )
        ).scalar() or 0.0

        collected_dec = Decimal(str(col_sum_raw)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        already_cashed_dec = already_cashed_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        remaining_dec = (collected_dec - already_cashed_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return already_cashed_dec, collected_dec, remaining_dec

    async def get_smart_cash_out_status(
        self,
        db: AsyncSession,
        *,
        target_date_str: str,
        day_start_utc: datetime,
        day_end_utc: datetime,
    ) -> Dict[str, Any]:
        """Cross-match collections and cash sales against cash-outs on a business date."""
        cols = (
            await db.execute(
                select(CustomerCollection)
                .options(selectinload(CustomerCollection.customer))
                .where(
                    CustomerCollection.collection_date >= day_start_utc,
                    CustomerCollection.collection_date <= day_end_utc,
                )
                .order_by(CustomerCollection.collection_date.asc())
            )
        ).scalars().all()

        cash_outs = (
            await db.execute(
                select(CashOut)
                .where(
                    CashOut.cash_out_date >= day_start_utc,
                    CashOut.cash_out_date <= day_end_utc,
                )
                .order_by(CashOut.cash_out_date.asc())
            )
        ).scalars().all()

        total_cash_sales_raw = (
            await db.execute(
                select(func.coalesce(func.sum(Sale.paid_amount), 0.0)).where(
                    Sale.sale_date >= day_start_utc,
                    Sale.sale_date <= day_end_utc,
                    Sale.paid_amount > 0,
                )
            )
        ).scalar() or 0.0
        total_cash_sales_dec = Decimal(str(total_cash_sales_raw)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        by_cust: Dict[str, Dict[str, Any]] = {}
        for c in cols:
            cid = c.customer_id
            if cid not in by_cust:
                by_cust[cid] = {
                    "customer_id": cid,
                    "customer_name": c.customer.name if c.customer else cid,
                    "physical_page_number": c.customer.physical_page_number if c.customer else None,
                    "collected_dec": Decimal("0.00"),
                    "cash_collected_dec": Decimal("0.00"),
                    "non_cash_collected_dec": Decimal("0.00"),
                    "collections": [],
                    "cashed_out_dec": Decimal("0.00"),
                    "cash_outs": [],
                }
            amt_dec = Decimal(str(c.amount or 0.0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            by_cust[cid]["collected_dec"] += amt_dec
            if (c.payment_method or "cash").strip().lower() == "cash":
                by_cust[cid]["cash_collected_dec"] += amt_dec
            else:
                by_cust[cid]["non_cash_collected_dec"] += amt_dec
            by_cust[cid]["collections"].append({
                "collection_no": c.collection_no,
                "amount": float(amt_dec),
                "payment_method": c.payment_method,
            })

        co_ids = {co.id for co in cash_outs}
        audit_links = await self._load_smart_cash_out_audit_links(db, co_ids)

        collected_name_matchers = sorted(
            [
                (cid, strip_bengali_diacritics_for_fuzzy(info["customer_name"]))
                for cid, info in by_cust.items()
                if len(strip_bengali_diacritics_for_fuzzy(info["customer_name"])) >= 2
            ],
            key=lambda x: len(x[1]),
            reverse=True,
        )
        cash_sale_tokens = (
            strip_bengali_diacritics_for_fuzzy("নগদ বিক্রি"),
            strip_bengali_diacritics_for_fuzzy("নগদ বিক্রয়"),
            "cash sale",
        )

        other_cash_outs: List[Dict[str, Any]] = []
        cash_sale_cos: List[Dict[str, Any]] = []
        cash_sale_cashed_dec = Decimal("0.00")
        total_all_co_dec = Decimal("0.00")

        for co in cash_outs:
            co_amt = Decimal(str(co.amount or 0.0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            total_all_co_dec += co_amt

            matched_cid: Optional[str] = None
            match_method = "unmatched"
            link_info = audit_links.get(co.id)
            if link_info:
                src_type, linked_cid = link_info
                if src_type == "customer_collection" and linked_cid in by_cust:
                    matched_cid = linked_cid
                    match_method = "audit_link"
                elif src_type == "cash_sale":
                    match_method = "cash_sale"

            haystack = strip_bengali_diacritics_for_fuzzy(f"{co.reason or ''} {co.notes or ''}")
            if matched_cid is None and match_method == "unmatched":
                for cid, norm_name in collected_name_matchers:
                    if norm_name in haystack:
                        matched_cid = cid
                        match_method = "reason_match"
                        break
                if matched_cid is None and any(tok in haystack for tok in cash_sale_tokens):
                    match_method = "cash_sale"

            if matched_cid is not None:
                by_cust[matched_cid]["cashed_out_dec"] += co_amt
                by_cust[matched_cid]["cash_outs"].append({
                    "id": co.id,
                    "cash_out_no": co.cash_out_no,
                    "amount": float(co_amt),
                    "reason": co.reason,
                    "match_method": match_method,
                })
            else:
                entry = {
                    "id": co.id,
                    "cash_out_no": co.cash_out_no,
                    "amount": float(co_amt),
                    "reason": co.reason,
                    "notes": co.notes,
                    "source_type": "cash_sale" if match_method == "cash_sale" else "other",
                }
                other_cash_outs.append(entry)
                if match_method == "cash_sale":
                    cash_sale_cashed_dec += co_amt
                    cash_sale_cos.append(entry)

        cashed_out: List[Dict[str, Any]] = []
        partially_cashed_out: List[Dict[str, Any]] = []
        not_cashed_out: List[Dict[str, Any]] = []

        total_collected_dec = Decimal("0.00")
        total_cash_collected_dec = Decimal("0.00")
        total_cashed_from_col_dec = Decimal("0.00")
        total_pending_dec = Decimal("0.00")

        for info in by_cust.values():
            col_d = info["collected_dec"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            cash_col_d = info["cash_collected_dec"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            non_cash_col_d = info["non_cash_collected_dec"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            co_d = info["cashed_out_dec"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            pending_d = max(Decimal("0.00"), (col_d - co_d)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            cash_pending_d = max(Decimal("0.00"), (cash_col_d - co_d)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )

            total_collected_dec += col_d
            total_cash_collected_dec += cash_col_d
            total_cashed_from_col_dec += co_d
            total_pending_dec += pending_d

            row = {
                "customer_id": info["customer_id"],
                "customer_name": info["customer_name"],
                "physical_page_number": info["physical_page_number"],
                "collected_amount": float(col_d),
                "cash_collected": float(cash_col_d),
                "non_cash_collected": float(non_cash_col_d),
                "cashed_out_amount": float(co_d),
                "pending_amount": float(pending_d),
                "cash_pending_amount": float(cash_pending_d),
                "collections": info["collections"],
                "cash_outs": info["cash_outs"],
            }

            if co_d <= Decimal("0.00"):
                not_cashed_out.append(row)
            elif pending_d <= Decimal("0.01"):
                cashed_out.append(row)
            else:
                partially_cashed_out.append(row)

        cash_sale_pending_dec = max(Decimal("0.00"), (total_cash_sales_dec - cash_sale_cashed_dec)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        return {
            "date": target_date_str,
            "summary": {
                "customers_collected_count": len(by_cust),
                "cashed_out_count": len(cashed_out),
                "partially_cashed_out_count": len(partially_cashed_out),
                "not_cashed_out_count": len(not_cashed_out),
                "total_collected": float(total_collected_dec),
                "total_cash_collected": float(total_cash_collected_dec),
                "total_cashed_out_from_collections": float(total_cashed_from_col_dec),
                "total_pending_cash_out": float(total_pending_dec),
                "total_all_cash_outs": float(total_all_co_dec),
            },
            "cash_sale_summary": {
                "total_cash_sales": float(total_cash_sales_dec),
                "cashed_out_amount": float(cash_sale_cashed_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
                "pending_amount": float(cash_sale_pending_dec),
                "cash_outs": cash_sale_cos,
            },
            "cashed_out": cashed_out,
            "partially_cashed_out": partially_cashed_out,
            "not_cashed_out": not_cashed_out,
            "other_cash_outs": other_cash_outs,
        }

    async def create_smart_cash_outs_batch(
        self,
        db: AsyncSession,
        *,
        user_id: str,
        target_date_str: str,
        co_dt: datetime,
        day_start_utc: datetime,
        day_end_utc: datetime,
        items: List[Dict[str, Any]],
        reason_style: str = "with_amount",
    ) -> Dict[str, Any]:
        """Atomically create one or multiple smart cash-out vouchers with collection/cash-sale attribution."""
        if not items:
            raise BadRequestException("Provide at least one smart cash-out item.")

        status_snapshot = None
        created_results: List[Dict[str, Any]] = []
        grand_total_dec = Decimal("0.00")

        for item in items:
            src_type = (item.get("source_type") or "").strip().lower()
            cust: Optional[Customer] = None
            warning_msg: Optional[str] = None

            if src_type == "customer_collection":
                cid = (item.get("customer_id") or "").strip()
                if not cid:
                    raise BadRequestException("Customer ID is required for customer_collection items.")
                cust = await customer_repository.get_by_id(db, id=cid)
                if not cust:
                    raise NotFoundException(f"Customer with ID '{cid}' not found.")

                already_cashed_dec, _, remaining_dec = await self.inspect_customer_day_cash_outs(
                    db,
                    customer=cust,
                    day_start_utc=day_start_utc,
                    day_end_utc=day_end_utc,
                )
                raw_amt = item.get("amount")
                if raw_amt is None:
                    if remaining_dec <= Decimal("0.00"):
                        raise BadRequestException(
                            f"No pending un-cashed-out collection found for '{cust.name}' on {target_date_str}."
                        )
                    final_amount = float(remaining_dec)
                else:
                    final_amount = round(float(raw_amt), 2)
                    if final_amount <= 0:
                        raise BadRequestException("Cash out amount must be greater than 0.")

                if already_cashed_dec > Decimal("0.00"):
                    warning_msg = (
                        f"Note: '{cust.name}' already has {format_clean_amount(float(already_cashed_dec))} "
                        f"cashed out on {target_date_str}."
                    )

                final_reason = self.format_smart_reason(
                    source_type="customer_collection",
                    customer_name=cust.name,
                    amount=final_amount,
                    reason_style=reason_style,
                    custom_reason=item.get("reason"),
                )

            elif src_type == "cash_sale":
                raw_amt = item.get("amount")
                if raw_amt is None:
                    if status_snapshot is None:
                        status_snapshot = await self.get_smart_cash_out_status(
                            db,
                            target_date_str=target_date_str,
                            day_start_utc=day_start_utc,
                            day_end_utc=day_end_utc,
                        )
                    pending_cs = status_snapshot["cash_sale_summary"]["pending_amount"]
                    if pending_cs <= 0:
                        raise BadRequestException(
                            f"No pending cash sale amount found on {target_date_str}."
                        )
                    final_amount = round(float(pending_cs), 2)
                else:
                    final_amount = round(float(raw_amt), 2)
                    if final_amount <= 0:
                        raise BadRequestException("Cash out amount must be greater than 0.")

                final_reason = self.format_smart_reason(
                    source_type="cash_sale",
                    amount=final_amount,
                    reason_style=reason_style,
                    custom_reason=item.get("reason"),
                )
            else:
                raw_amt = item.get("amount")
                if raw_amt is None or float(raw_amt) <= 0:
                    raise BadRequestException("Positive amount is required for cash out.")
                final_amount = round(float(raw_amt), 2)
                final_reason = self.format_smart_reason(
                    source_type="other",
                    amount=final_amount,
                    reason_style=reason_style,
                    custom_reason=item.get("reason"),
                )
                src_type = "other"

            co = await self.create_cash_out(
                db,
                user_id,
                CashOutCreate(
                    amount=final_amount,
                    cash_out_date=co_dt,
                    reason=final_reason,
                    notes=item.get("notes"),
                ),
                commit=False,
            )

            db.add(
                ActivityLog(
                    user_id=user_id,
                    action="cash_out.smart_create",
                    entity_type="cash_out",
                    entity_id=co.id,
                    payload=json.dumps(
                        {
                            "cash_out_id": co.id,
                            "source_type": src_type,
                            "customer_id": cust.id if cust else None,
                            "customer_name": cust.name if cust else None,
                            "target_date": target_date_str,
                        },
                        ensure_ascii=False,
                    ),
                )
            )
            await db.flush()

            grand_total_dec += Decimal(str(final_amount))
            created_results.append({
                "cash_out": co,
                "source_type": src_type,
                "customer_id": cust.id if cust else None,
                "customer_name": cust.name if cust else None,
                "warning": warning_msg,
            })

        await db.commit()

        return {
            "date": target_date_str,
            "created_count": len(created_results),
            "total_amount": float(grand_total_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "items": created_results,
        }


cash_out_service = CashOutService()
