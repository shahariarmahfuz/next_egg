import hashlib
import json
import zoneinfo
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import get_business_tz
from app.exceptions.custom import ConflictException, ForbiddenException
from app.mcp.helpers import (
    normalize_payment_method,
    parse_flexible_date,
)
from app.mcp.resolver import (
    EntityResolutionError,
    resolve_customer,
    resolve_expense_category,
    resolve_product,
)
from app.models.activity_log import ActivityLog
from app.models.mcp_api_key import McpApiKey
from app.models.mcp_idempotency import McpIdempotencyRecord
from app.schemas.cash_out import CashOutCreate
from app.schemas.customer_collection import CustomerCollectionCreate
from app.schemas.expense import ExpenseCreate
from app.schemas.sale import SaleCreate, SaleItemCreate
from app.services.cash_book_service import cash_book_service
from app.services.cash_out_service import cash_out_service
from app.services.customer_collection_service import customer_collection_service
from app.services.expense_service import expense_service
from app.services.sale_service import sale_service
from app.services.setting_service import setting_service


class BatchValidationError(Exception):
    """Raised when daily batch validation, cash match, or permissions fail prior to commit."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


def _hash_payload(payload: Any) -> str:
    serialized = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


async def run_with_idempotency(
    db: AsyncSession,
    *,
    api_key_id: str,
    operation: str,
    idempotency_key: Optional[str],
    payload_obj: Any,
    fn: Callable[[], Awaitable[Dict[str, Any]]],
) -> Dict[str, Any]:
    """
    Execute a single write operation idempotently when idempotency_key is provided.
    If idempotency_key was already used with the same payload, returns the cached response.
    """
    if not idempotency_key or not idempotency_key.strip():
        return await fn()

    idem_key = idempotency_key.strip()
    req_hash = _hash_payload(payload_obj)

    existing = (
        await db.execute(
            select(McpIdempotencyRecord).where(
                McpIdempotencyRecord.mcp_api_key_id == api_key_id,
                McpIdempotencyRecord.operation == operation,
                McpIdempotencyRecord.idempotency_key == idem_key,
            )
        )
    ).scalar_one_or_none()

    if existing:
        if existing.request_hash != req_hash:
            raise ConflictException(
                f"Idempotency key '{idem_key}' was already used for '{operation}' with a different payload."
            )
        cached = json.loads(existing.response_json)
        if isinstance(cached, dict):
            cached["idempotent_replay"] = True
        return cached

    result = await fn()
    record = McpIdempotencyRecord(
        mcp_api_key_id=api_key_id,
        idempotency_key=idem_key,
        operation=operation,
        request_hash=req_hash,
        response_json=json.dumps(result, default=str),
    )
    db.add(record)
    await db.commit()
    return result


async def resolve_business_datetime(
    db: AsyncSession,
    target_date_str: Optional[str] = None,
    explicit_dt: Optional[datetime] = None,
) -> Tuple[str, datetime]:
    """
    Resolve target business date (YYYY-MM-DD) and UTC transaction timestamp
    respecting the configured business timezone. Supports 'today', 'yesterday',
    Bengali date aliases/digits, and ISO dates.
    """
    settings = await setting_service.get_business_settings(db)
    tz = get_business_tz(settings.timezone or "Asia/Dhaka")

    if explicit_dt is not None:
        if explicit_dt.tzinfo is None:
            dt_tz = explicit_dt.replace(tzinfo=tz)
        else:
            dt_tz = explicit_dt.astimezone(tz)
        return dt_tz.strftime("%Y-%m-%d"), dt_tz.astimezone(timezone.utc)

    if target_date_str and target_date_str.strip():
        d = parse_flexible_date(target_date_str, tz)
        if d is not None:
            dt_tz = datetime(d.year, d.month, d.day, 12, 0, 0, tzinfo=tz)
            return d.strftime("%Y-%m-%d"), dt_tz.astimezone(timezone.utc)

    now_tz = datetime.now(tz)
    return now_tz.strftime("%Y-%m-%d"), now_tz.astimezone(timezone.utc)


def _compute_sale_preview_totals(
    sale_dict: Dict[str, Any], resolved_items: List[Dict[str, Any]]
) -> Dict[str, Any]:
    subtotal_dec = Decimal("0.00")
    for it in resolved_items:
        qty_dec = Decimal(str(it["quantity"]))
        disc_dec = Decimal(str(it.get("discount", 0.0) or 0.0))
        mode = it.get("pricing_mode") or "unit_price"
        if mode == "total_price" and it.get("total_price") is not None:
            line_total_dec = max(Decimal("0.00"), Decimal(str(it["total_price"])))
        else:
            unit_price_dec = Decimal(str(it["unit_price"]))
            line_total_dec = max(Decimal("0.00"), (qty_dec * unit_price_dec) - disc_dec)
        it["computed_total_price"] = float(line_total_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        subtotal_dec += line_total_dec

    discount_dec = Decimal(str(sale_dict.get("discount_amount", 0.0) or 0.0))
    tax_dec = Decimal(str(sale_dict.get("tax_amount", 0.0) or 0.0))
    grand_total_dec = max(Decimal("0.00"), subtotal_dec - discount_dec + tax_dec)

    if sale_dict.get("pay_full"):
        paid_dec = grand_total_dec
    else:
        paid_dec = Decimal(str(sale_dict.get("paid_amount", 0.0) or 0.0))

    due_dec = max(Decimal("0.00"), grand_total_dec - paid_dec)

    return {
        "subtotal": float(subtotal_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "grand_total": float(grand_total_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "paid_amount": float(paid_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "due_amount": float(due_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
    }


async def preview_and_reconcile_daily_batch(
    db: AsyncSession,
    *,
    target_date: Optional[str] = None,
    physical_cash_in_hand: Optional[float] = None,
    sales: Optional[List[Dict[str, Any]]] = None,
    collections: Optional[List[Dict[str, Any]]] = None,
    expenses: Optional[List[Dict[str, Any]]] = None,
    cash_outs: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Read-only Dry Run & Cash-in-Hand Reconciliation.
    Resolves all customer/product/category references, validates business rules
    (e.g. collection <= customer running due), tallies product cash/due units,
    and projects closing Cash-in-Hand against the authoritative Cash Book.
    """
    resolved_date, default_tx_dt = await resolve_business_datetime(db, target_date)
    cash_book = await cash_book_service.get_cash_book(db, target_date=resolved_date)

    sales_input = sales or []
    collections_input = collections or []
    expenses_input = expenses or []
    cash_outs_input = cash_outs or []

    errors: List[Dict[str, Any]] = []
    ambiguities: List[Dict[str, Any]] = []

    simulated_customer_balances: Dict[str, float] = {}
    resolved_sales: List[Dict[str, Any]] = []
    resolved_collections: List[Dict[str, Any]] = []
    resolved_expenses: List[Dict[str, Any]] = []
    resolved_cash_outs: List[Dict[str, Any]] = []

    product_unit_tally: Dict[str, Dict[str, Any]] = {}

    pending_sales_total = Decimal("0.00")
    pending_sales_paid = Decimal("0.00")
    pending_sales_due = Decimal("0.00")
    pending_collections_cash = Decimal("0.00")
    pending_collections_non_cash = Decimal("0.00")
    pending_expenses_cash = Decimal("0.00")
    pending_expenses_non_cash = Decimal("0.00")
    pending_cash_outs = Decimal("0.00")

    # 1. Resolve & Simulate Sales
    for idx, raw_sale in enumerate(sales_input):
        cust_ref = raw_sale.get("customer_id") or raw_sale.get("customer") or ""
        try:
            cust = await resolve_customer(db, str(cust_ref))
        except EntityResolutionError as e:
            entry = {"section": "sales", "index": idx, **e.to_dict()}
            if e.kind == "ambiguous":
                ambiguities.append(entry)
            else:
                errors.append(entry)
            continue

        if cust.id not in simulated_customer_balances:
            simulated_customer_balances[cust.id] = round(float(cust.current_balance or 0.0), 2)

        raw_items = raw_sale.get("items") or []
        if not raw_items:
            errors.append({
                "section": "sales",
                "index": idx,
                "error_type": "validation",
                "message": "Sale must contain at least one line item.",
            })
            continue

        resolved_items: List[Dict[str, Any]] = []
        item_failed = False
        for item_idx, raw_item in enumerate(raw_items):
            prod_ref = raw_item.get("product_id") or raw_item.get("product") or ""
            try:
                prod = await resolve_product(db, str(prod_ref), allow_farm=False)
            except EntityResolutionError as e:
                entry = {"section": "sales", "index": idx, "item_index": item_idx, **e.to_dict()}
                if e.kind == "ambiguous":
                    ambiguities.append(entry)
                else:
                    errors.append(entry)
                item_failed = True
                continue

            qty = float(raw_item.get("quantity", 0) or 0)
            if qty <= 0:
                errors.append({
                    "section": "sales",
                    "index": idx,
                    "item_index": item_idx,
                    "error_type": "validation",
                    "message": f"Product '{prod.name}' quantity must be > 0.",
                })
                item_failed = True
                continue

            raw_unit_price = raw_item.get("unit_price")
            raw_total_price = raw_item.get("total_price")
            pricing_mode = raw_item.get("pricing_mode")

            if raw_total_price is not None and raw_unit_price is None:
                # Authoritative total price: let sale_service auto-compute unit_price = total / qty
                pricing_mode = "total_price"
                unit_price = 0.0
            elif raw_unit_price is None:
                pricing_mode = pricing_mode or "unit_price"
                unit_price = float(prod.selling_price or 0.0)
            else:
                pricing_mode = pricing_mode or "unit_price"
                unit_price = float(raw_unit_price)

            resolved_items.append({
                "product_id": prod.id,
                "product_name": prod.name,
                "product_code": prod.product_code,
                "unit": prod.unit,
                "quantity": qty,
                "unit_price": unit_price,
                "discount": float(raw_item.get("discount", 0.0) or 0.0),
                "total_price": raw_total_price,
                "pricing_mode": pricing_mode,
            })

        if item_failed:
            continue

        totals = _compute_sale_preview_totals(raw_sale, resolved_items)
        if raw_sale.get("sale_date") is not None:
            _, sale_dt = await resolve_business_datetime(db, explicit_dt=raw_sale.get("sale_date"))
        else:
            sale_dt = default_tx_dt

        simulated_customer_balances[cust.id] = round(
            simulated_customer_balances[cust.id] + totals["due_amount"], 2
        )

        pending_sales_total += Decimal(str(totals["grand_total"]))
        pending_sales_paid += Decimal(str(totals["paid_amount"]))
        pending_sales_due += Decimal(str(totals["due_amount"]))

        for it in resolved_items:
            p_key = it["product_id"]
            if p_key not in product_unit_tally:
                product_unit_tally[p_key] = {
                    "product_id": p_key,
                    "product_name": it["product_name"],
                    "unit": it["unit"],
                    "total_units": 0.0,
                    "cash_sale_units": 0.0,
                    "due_sale_units": 0.0,
                    "partial_sale_units": 0.0,
                }
            tally = product_unit_tally[p_key]
            tally["total_units"] = round(tally["total_units"] + it["quantity"], 4)
            if totals["due_amount"] <= 0:
                tally["cash_sale_units"] = round(tally["cash_sale_units"] + it["quantity"], 4)
            elif totals["paid_amount"] <= 0:
                tally["due_sale_units"] = round(tally["due_sale_units"] + it["quantity"], 4)
            else:
                tally["partial_sale_units"] = round(tally["partial_sale_units"] + it["quantity"], 4)

        resolved_sales.append({
            "index": idx,
            "customer_id": cust.id,
            "customer_name": cust.name,
            "customer_code": cust.customer_code,
            "physical_page_number": cust.physical_page_number,
            "invoice_no": raw_sale.get("invoice_no"),
            "sale_date": sale_dt,
            "discount_amount": float(raw_sale.get("discount_amount", 0.0) or 0.0),
            "tax_amount": float(raw_sale.get("tax_amount", 0.0) or 0.0),
            "paid_amount": totals["paid_amount"],
            "due_amount": totals["due_amount"],
            "grand_total": totals["grand_total"],
            "subtotal": totals["subtotal"],
            "notes": raw_sale.get("notes") or raw_sale.get("note"),
            "items": resolved_items,
        })

    # 2. Resolve & Simulate Collections
    for idx, raw_col in enumerate(collections_input):
        cust_ref = raw_col.get("customer_id") or raw_col.get("customer") or ""
        try:
            cust = await resolve_customer(db, str(cust_ref))
        except EntityResolutionError as e:
            entry = {"section": "collections", "index": idx, **e.to_dict()}
            if e.kind == "ambiguous":
                ambiguities.append(entry)
            else:
                errors.append(entry)
            continue

        if cust.id not in simulated_customer_balances:
            simulated_customer_balances[cust.id] = round(float(cust.current_balance or 0.0), 2)

        amount = round(float(raw_col.get("amount", 0.0) or 0.0), 2)
        discount_amount = round(float(raw_col.get("discount_amount", 0.0) or 0.0), 2)
        if raw_col.get("pay_full_due") and amount <= 0:
            avail_due = max(0.0, simulated_customer_balances[cust.id])
            amount = round(max(0.0, avail_due - discount_amount), 2)
        total_reduction = round(amount + discount_amount, 2)
        payment_method = normalize_payment_method(raw_col.get("payment_method"), expense_style=False)

        if amount < 0 or discount_amount < 0 or total_reduction <= 0:
            errors.append({
                "section": "collections",
                "index": idx,
                "error_type": "validation",
                "message": f"Collection for '{cust.name}' must have positive amount or discount.",
            })
            continue

        current_sim_due = simulated_customer_balances[cust.id]
        if current_sim_due > 0 or discount_amount > 0:
            avail_due = max(0.0, current_sim_due)
            if total_reduction > round(avail_due + 1e-6, 2):
                errors.append({
                    "section": "collections",
                    "index": idx,
                    "error_type": "validation",
                    "message": (
                        f"Collection ({amount:.2f}) + discount ({discount_amount:.2f}) for '{cust.name}' "
                        f"exceeds projected customer due ({avail_due:.2f})."
                    ),
                })
                continue

        simulated_customer_balances[cust.id] = round(current_sim_due - total_reduction, 2)
        if payment_method == "cash":
            pending_collections_cash += Decimal(str(amount))
        else:
            pending_collections_non_cash += Decimal(str(amount))

        if raw_col.get("collection_date") is not None:
            _, col_dt = await resolve_business_datetime(db, explicit_dt=raw_col.get("collection_date"))
        else:
            col_dt = default_tx_dt
        resolved_collections.append({
            "index": idx,
            "customer_id": cust.id,
            "customer_name": cust.name,
            "customer_code": cust.customer_code,
            "physical_page_number": cust.physical_page_number,
            "amount": amount,
            "discount_amount": discount_amount,
            "payment_method": payment_method,
            "reference_no": raw_col.get("reference_no"),
            "sale_id": raw_col.get("sale_id"),
            "collection_date": col_dt,
            "notes": raw_col.get("notes") or raw_col.get("note"),
        })

    # 3. Resolve & Simulate Expenses
    for idx, raw_exp in enumerate(expenses_input):
        cat_ref = raw_exp.get("category_id") or raw_exp.get("category") or ""
        try:
            cat = await resolve_expense_category(db, str(cat_ref))
        except EntityResolutionError as e:
            entry = {"section": "expenses", "index": idx, **e.to_dict()}
            if e.kind == "ambiguous":
                ambiguities.append(entry)
            else:
                errors.append(entry)
            continue

        amount = round(float(raw_exp.get("amount", 0.0) or 0.0), 2)
        if amount <= 0:
            errors.append({
                "section": "expenses",
                "index": idx,
                "error_type": "validation",
                "message": f"Expense for category '{cat.name}' must be greater than 0.",
            })
            continue

        payment_method = normalize_payment_method(raw_exp.get("payment_method"), expense_style=True)
        if payment_method.lower() == "cash":
            pending_expenses_cash += Decimal(str(amount))
        else:
            pending_expenses_non_cash += Decimal(str(amount))

        if raw_exp.get("expense_date") is not None:
            _, exp_dt = await resolve_business_datetime(db, explicit_dt=raw_exp.get("expense_date"))
        else:
            exp_dt = default_tx_dt
        resolved_expenses.append({
            "index": idx,
            "category_id": cat.id,
            "category_name": cat.name,
            "amount": amount,
            "expense_date": exp_dt,
            "payment_method": payment_method,
            "reference_no": raw_exp.get("reference_no"),
            "description": raw_exp.get("description") or raw_exp.get("notes") or raw_exp.get("note"),
        })

    # 4. Resolve & Simulate Cash Outs
    for idx, raw_co in enumerate(cash_outs_input):
        amount = round(float(raw_co.get("amount", 0.0) or 0.0), 2)
        reason = str(raw_co.get("reason") or "").strip()
        if amount <= 0:
            errors.append({
                "section": "cash_outs",
                "index": idx,
                "error_type": "validation",
                "message": "Cash out amount must be greater than 0.",
            })
            continue
        if not reason:
            errors.append({
                "section": "cash_outs",
                "index": idx,
                "error_type": "validation",
                "message": "Cash out reason is required.",
            })
            continue

        pending_cash_outs += Decimal(str(amount))
        if raw_co.get("cash_out_date") is not None:
            _, co_dt = await resolve_business_datetime(db, explicit_dt=raw_co.get("cash_out_date"))
        else:
            co_dt = default_tx_dt
        resolved_cash_outs.append({
            "index": idx,
            "amount": amount,
            "reason": reason,
            "cash_out_date": co_dt,
            "notes": raw_co.get("notes") or raw_co.get("note"),
        })

    # 5. Compute Projected Cash-in-Hand & Reconciliation Status
    pending_cash_in = (pending_sales_paid + pending_collections_cash).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    pending_cash_out = (pending_expenses_cash + pending_cash_outs).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    existing_cash_in_hand = Decimal(str(cash_book.cash_in_hand))
    projected_cash_dec = (existing_cash_in_hand + pending_cash_in - pending_cash_out).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    projected_cash = float(projected_cash_dec)

    difference: Optional[float] = None
    reconciliation_status = "PROJECTED_ONLY"
    reconciliation_message = (
        f"Projected Cash in Hand for {resolved_date} is {cash_book.currency_symbol}{projected_cash:,.2f}. "
        "Provide physical_cash_in_hand to verify cash match."
    )

    if physical_cash_in_hand is not None:
        phys_dec = Decimal(str(physical_cash_in_hand)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        diff_dec = (phys_dec - projected_cash_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        difference = float(diff_dec)
        if abs(diff_dec) < Decimal("0.01"):
            reconciliation_status = "EXACT_MATCH"
            reconciliation_message = (
                f"EXACT MATCH: Physical cash ({cash_book.currency_symbol}{float(phys_dec):,.2f}) "
                f"matches projected Cash in Hand ({cash_book.currency_symbol}{projected_cash:,.2f})."
            )
        elif diff_dec > Decimal("0.00"):
            reconciliation_status = "CASH_SURPLUS"
            reconciliation_message = (
                f"CASH SURPLUS of {cash_book.currency_symbol}{difference:,.2f}: Physical cash "
                f"({cash_book.currency_symbol}{float(phys_dec):,.2f}) is HIGHER than system projected "
                f"({cash_book.currency_symbol}{projected_cash:,.2f}). Possibly a missing cash sale or collection."
            )
        else:
            reconciliation_status = "CASH_SHORTAGE"
            reconciliation_message = (
                f"CASH SHORTAGE of {cash_book.currency_symbol}{abs(difference):,.2f}: Physical cash "
                f"({cash_book.currency_symbol}{float(phys_dec):,.2f}) is LOWER than system projected "
                f"({cash_book.currency_symbol}{projected_cash:,.2f}). Possibly an unrecorded expense, cash-out, or unpaid due marked as paid."
            )

    ready_to_commit = len(errors) == 0 and len(ambiguities) == 0

    return {
        "ready_to_commit": ready_to_commit,
        "target_date": resolved_date,
        "timezone": cash_book.timezone,
        "currency_symbol": cash_book.currency_symbol,
        "errors": errors,
        "ambiguities": ambiguities,
        "existing_cash_book": {
            "previous_balance": cash_book.previous_balance,
            "today_cash_received": cash_book.today_cash_received,
            "today_cash_expense": cash_book.today_cash_expense,
            "today_cash_out": cash_book.today_cash_out,
            "total_refund_paid": cash_book.total_refund_paid,
            "cash_in_hand": cash_book.cash_in_hand,
        },
        "pending_summary": {
            "sales_count": len(resolved_sales),
            "sales_grand_total": float(pending_sales_total),
            "sales_cash_paid": float(pending_sales_paid),
            "sales_due_created": float(pending_sales_due),
            "collections_count": len(resolved_collections),
            "collections_cash_received": float(pending_collections_cash),
            "collections_non_cash": float(pending_collections_non_cash),
            "expenses_count": len(resolved_expenses),
            "expenses_cash_paid": float(pending_expenses_cash),
            "expenses_non_cash": float(pending_expenses_non_cash),
            "cash_outs_count": len(resolved_cash_outs),
            "cash_outs_total": float(pending_cash_outs),
            "net_pending_cash_in": float(pending_cash_in),
            "net_pending_cash_out": float(pending_cash_out),
            "product_units_breakdown": list(product_unit_tally.values()),
        },
        "projected_cash_in_hand": projected_cash,
        "physical_cash_in_hand": physical_cash_in_hand,
        "difference": difference,
        "reconciliation_status": reconciliation_status,
        "reconciliation_message": reconciliation_message,
        "resolved_preview": {
            "sales": resolved_sales,
            "collections": resolved_collections,
            "expenses": resolved_expenses,
            "cash_outs": resolved_cash_outs,
        },
    }


async def commit_daily_batch(
    db: AsyncSession,
    *,
    api_key: McpApiKey,
    user_id: str,
    key_permissions: Set[str],
    idempotency_key: str,
    target_date: Optional[str] = None,
    physical_cash_in_hand: Optional[float] = None,
    require_cash_match: bool = False,
    sales: Optional[List[Dict[str, Any]]] = None,
    collections: Optional[List[Dict[str, Any]]] = None,
    expenses: Optional[List[Dict[str, Any]]] = None,
    cash_outs: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Atomically commit a validated batch of daily Sales, Collections, Expenses, and Cash Outs
    inside a single database transaction with idempotency protection.
    """
    idem_key = (idempotency_key or "").strip()
    if not idem_key:
        raise BatchValidationError("idempotency_key is required for commit_daily_batch.")

    api_key_id = api_key.id
    api_key_name = api_key.name

    sales_input = sales or []
    collections_input = collections or []
    expenses_input = expenses or []
    cash_outs_input = cash_outs or []

    if not (sales_input or collections_input or expenses_input or cash_outs_input):
        raise BatchValidationError("Batch contains no sales, collections, expenses, or cash_outs to commit.")

    # Enforce per-section permissions
    missing_perms = []
    if sales_input and "sales.create" not in key_permissions:
        missing_perms.append("sales.create")
    if collections_input and "collection.create" not in key_permissions:
        missing_perms.append("collection.create")
    if expenses_input and "expense.create" not in key_permissions:
        missing_perms.append("expense.create")
    if cash_outs_input and "accounts.cash_out.create" not in key_permissions:
        missing_perms.append("accounts.cash_out.create")
    if missing_perms:
        raise ForbiddenException(
            f"API key lacks permission(s) for batch sections: {', '.join(missing_perms)}"
        )

    req_hash = _hash_payload({
        "target_date": target_date,
        "physical_cash_in_hand": physical_cash_in_hand,
        "require_cash_match": require_cash_match,
        "sales": sales_input,
        "collections": collections_input,
        "expenses": expenses_input,
        "cash_outs": cash_outs_input,
    })

    # Idempotency check BEFORE executing writes
    existing_idem = (
        await db.execute(
            select(McpIdempotencyRecord).where(
                McpIdempotencyRecord.mcp_api_key_id == api_key_id,
                McpIdempotencyRecord.operation == "commit_daily_batch",
                McpIdempotencyRecord.idempotency_key == idem_key,
            )
        )
    ).scalar_one_or_none()

    if existing_idem:
        if existing_idem.request_hash != req_hash:
            raise ConflictException(
                f"Idempotency key '{idem_key}' was already used with different batch contents."
            )
        cached = json.loads(existing_idem.response_json)
        cached["idempotent_replay"] = True
        return cached

    # Run dry-run resolution & simulation first
    preview = await preview_and_reconcile_daily_batch(
        db,
        target_date=target_date,
        physical_cash_in_hand=physical_cash_in_hand,
        sales=sales_input,
        collections=collections_input,
        expenses=expenses_input,
        cash_outs=cash_outs_input,
    )

    if not preview["ready_to_commit"]:
        raise BatchValidationError(
            "Batch could not be committed due to unresolved/ambiguous entities or validation errors.",
            preview,
        )

    if (
        require_cash_match
        and physical_cash_in_hand is not None
        and preview["reconciliation_status"] != "EXACT_MATCH"
    ):
        raise BatchValidationError(
            f"Commit blocked because require_cash_match=true and cash reconciliation is {preview['reconciliation_status']}. "
            + preview["reconciliation_message"],
            preview,
        )

    resolved = preview["resolved_preview"]
    created_sales = []
    created_collections = []
    created_expenses = []
    created_cash_outs = []

    try:
        # 1. Sales
        for s in resolved["sales"]:
            sale_obj = SaleCreate(
                customer_id=s["customer_id"],
                invoice_no=s.get("invoice_no"),
                sale_date=s["sale_date"],
                discount_amount=s["discount_amount"],
                tax_amount=s["tax_amount"],
                paid_amount=s["paid_amount"],
                notes=s.get("notes"),
                items=[
                    SaleItemCreate(
                        product_id=it["product_id"],
                        quantity=it["quantity"],
                        unit_price=it["unit_price"],
                        discount=it["discount"],
                        total_price=it["total_price"],
                        pricing_mode=it["pricing_mode"],
                    )
                    for it in s["items"]
                ],
            )
            saved_sale = await sale_service.create_sale(db, user_id, sale_obj, commit=False)
            created_sales.append({
                "id": saved_sale.id,
                "invoice_no": saved_sale.invoice_no,
                "customer_name": s["customer_name"],
                "grand_total": saved_sale.grand_total,
                "paid_amount": saved_sale.paid_amount,
                "due_amount": saved_sale.due_amount,
            })

        # 2. Collections
        for c in resolved["collections"]:
            col_obj = CustomerCollectionCreate(
                customer_id=c["customer_id"],
                amount=c["amount"],
                discount_amount=c["discount_amount"],
                payment_method=c["payment_method"],
                collection_date=c["collection_date"],
                reference_no=c.get("reference_no"),
                sale_id=c.get("sale_id"),
                notes=c.get("notes"),
            )
            saved_col = await customer_collection_service.create_collection(
                db, user_id, col_obj, commit=False
            )
            created_collections.append({
                "id": saved_col.id,
                "collection_no": saved_col.collection_no,
                "customer_name": c["customer_name"],
                "amount": saved_col.amount,
                "discount_amount": saved_col.discount_amount,
                "payment_method": saved_col.payment_method,
            })

        # 3. Expenses
        for e in resolved["expenses"]:
            exp_obj = ExpenseCreate(
                category_id=e["category_id"],
                amount=e["amount"],
                expense_date=e["expense_date"],
                payment_method=e["payment_method"],
                reference_no=e.get("reference_no"),
                description=e.get("description"),
            )
            saved_exp = await expense_service.create_expense(
                db, exp_obj, user_id=user_id, commit=False
            )
            created_expenses.append({
                "id": saved_exp.id,
                "voucher_no": saved_exp.voucher_no,
                "category_name": saved_exp.category_name,
                "amount": saved_exp.amount,
                "payment_method": saved_exp.payment_method,
            })

        # 4. Cash Outs
        for co in resolved["cash_outs"]:
            co_obj = CashOutCreate(
                amount=co["amount"],
                cash_out_date=co["cash_out_date"],
                reason=co["reason"],
                notes=co.get("notes"),
            )
            saved_co = await cash_out_service.create_cash_out(
                db, user_id, co_obj, commit=False
            )
            created_cash_outs.append({
                "id": saved_co.id,
                "cash_out_no": saved_co.cash_out_no,
                "reason": saved_co.reason,
                "amount": saved_co.amount,
            })

        # Re-read updated cash book within transaction before storing idempotency response
        final_cb = await cash_book_service.get_cash_book(db, target_date=preview["target_date"])

        response_payload = {
            "committed": True,
            "idempotent_replay": False,
            "idempotency_key": idem_key,
            "target_date": preview["target_date"],
            "currency_symbol": preview["currency_symbol"],
            "created_counts": {
                "sales": len(created_sales),
                "collections": len(created_collections),
                "expenses": len(created_expenses),
                "cash_outs": len(created_cash_outs),
            },
            "created": {
                "sales": created_sales,
                "collections": created_collections,
                "expenses": created_expenses,
                "cash_outs": created_cash_outs,
            },
            "final_cash_book": {
                "cash_in_hand": final_cb.cash_in_hand,
                "today_cash_received": final_cb.today_cash_received,
                "today_cash_expense": final_cb.today_cash_expense,
                "today_cash_out": final_cb.today_cash_out,
            },
            "reconciliation_status": preview["reconciliation_status"],
            "physical_cash_in_hand": physical_cash_in_hand,
        }

        db.add(
            McpIdempotencyRecord(
                mcp_api_key_id=api_key_id,
                idempotency_key=idem_key,
                operation="commit_daily_batch",
                request_hash=req_hash,
                response_json=json.dumps(response_payload, default=str),
            )
        )
        db.add(
            ActivityLog(
                user_id=user_id,
                action="mcp.commit_daily_batch",
                entity_type="mcp_tool",
                entity_id=api_key_id,
                payload=json.dumps({
                    "key_id": api_key_id,
                    "key_name": api_key_name,
                    "tool": "commit_daily_batch",
                    "status": "success",
                    "summary": (
                        f"Committed {len(created_sales)} sales, {len(created_collections)} collections, "
                        f"{len(created_expenses)} expenses, {len(created_cash_outs)} cash-outs for {preview['target_date']}"
                    ),
                }),
            )
        )

        await db.commit()
        return response_payload

    except Exception:
        await db.rollback()
        raise
