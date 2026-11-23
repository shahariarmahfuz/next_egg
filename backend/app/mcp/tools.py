import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple, Type

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import normalize_date_range
from app.exceptions.custom import AppException
from app.mcp.batch_service import (
    BatchValidationError,
    commit_daily_batch,
    preview_and_reconcile_daily_batch,
    resolve_business_datetime,
    run_with_idempotency,
)
from app.mcp.resolver import (
    EntityResolutionError,
    resolve_customer,
    resolve_expense_category,
    resolve_farm,
    resolve_product,
    resolve_supplier,
)
from app.models.activity_log import ActivityLog
from app.models.mcp_api_key import McpApiKey
from app.models.user import User
from app.schemas.cash_out import CashOutCreate, CashOutUpdate
from app.schemas.customer import CustomerCreate, CustomerUpdate
from app.schemas.customer_collection import CustomerCollectionCreate, CustomerCollectionUpdate
from app.schemas.expense import ExpenseCategoryCreate, ExpenseCreate, ExpenseUpdate
from app.schemas.farm import (
    FarmCreate,
    FarmDeliveryBatchCreate,
    FarmDeliveryCreate,
    FarmDeliveryUpdate,
    FarmProductionCreate,
    FarmProductionUpdate,
    FarmUpdate,
    DeliveryEntryItem,
)
from app.schemas.product import ProductCreate, ProductUpdate
from app.schemas.product_return import ProductReturnCreate, ProductReturnItemCreate, ProductReturnUpdate
from app.schemas.purchase import PurchaseCreate, PurchaseItemCreate, PurchaseUpdate
from app.schemas.sale import SaleCreate, SaleItemCreate, SaleUpdate
from app.schemas.sale_return import SaleReturnCreate, SaleReturnItemCreate, SaleReturnUpdate
from app.schemas.supplier import SupplierCreate, SupplierUpdate
from app.schemas.supplier_payment import SupplierPaymentCreate, SupplierPaymentUpdate
from app.services.cash_book_service import cash_book_service
from app.services.cash_out_service import cash_out_service
from app.services.customer_collection_service import customer_collection_service
from app.services.customer_service import customer_service
from app.services.dashboard_service import dashboard_service
from app.services.expense_service import expense_service
from app.services.farm_service import farm_service
from app.services.product_return_service import product_return_service
from app.services.product_service import product_service
from app.services.purchase_service import purchase_service
from app.services.report_service import report_service
from app.services.sale_return_service import sale_return_service
from app.services.sale_service import sale_service
from app.services.setting_service import setting_service
from app.services.supplier_payment_service import supplier_payment_service
from app.services.supplier_service import supplier_service


@dataclass
class McpExecutionContext:
    api_key: McpApiKey
    user: User
    permissions: Set[str]
    api_key_id: str = ""
    api_key_name: str = ""
    user_id: str = ""
    actor_name: str = ""
    ip_address: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.api_key_id and self.api_key is not None:
            self.api_key_id = self.api_key.id
        if not self.api_key_name and self.api_key is not None:
            self.api_key_name = self.api_key.name
        if not self.user_id and self.user is not None:
            self.user_id = self.user.id
        if not self.actor_name and self.user is not None:
            self.actor_name = self.user.full_name


ToolHandler = Callable[[AsyncSession, McpExecutionContext, BaseModel], Awaitable[Dict[str, Any]]]


@dataclass
class McpToolDefinition:
    name: str
    description: str
    required_permissions: List[str]
    args_model: Type[BaseModel]
    handler: ToolHandler
    read_only: bool = True
    destructive: bool = False
    idempotent: bool = False
    require_all: bool = False

    def is_allowed(self, key_perms: Set[str]) -> bool:
        if not self.required_permissions:
            return True
        if self.require_all:
            return all(p in key_perms for p in self.required_permissions)
        return any(p in key_perms for p in self.required_permissions)

    def to_mcp_schema(self) -> Dict[str, Any]:
        schema = self.args_model.model_json_schema()
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": schema,
            "annotations": {
                "readOnlyHint": self.read_only,
                "destructiveHint": self.destructive,
                "idempotentHint": self.idempotent,
                "openWorldHint": False,
            },
        }


def _dump(obj: Any) -> Any:
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        return float(obj)
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    if isinstance(obj, dict):
        return {str(k): _dump(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_dump(x) for x in obj]
    if hasattr(obj, "__table__"):
        return {c.name: _dump(getattr(obj, c.name, None)) for c in obj.__table__.columns}
    return jsonable_encoder(obj)


# ==============================================================================
# ARGUMENT MODELS
# ==============================================================================

class BatchSaleItemArgs(BaseModel):
    product: str = Field(..., description="Product ID, product_code, barcode, or name")
    quantity: float = Field(..., gt=0)
    unit_price: Optional[float] = Field(None, ge=0, description="Defaults to product selling_price if omitted")
    discount: float = Field(0.0, ge=0)
    total_price: Optional[float] = Field(None, ge=0)
    pricing_mode: str = Field("unit_price", description="'unit_price' or 'total_price'")


class BatchSaleArgs(BaseModel):
    customer: str = Field(..., description="Customer ID, customer_code, physical_page_number (e.g. '12'), or name")
    invoice_no: Optional[str] = None
    sale_date: Optional[datetime] = None
    discount_amount: float = Field(0.0, ge=0)
    tax_amount: float = Field(0.0, ge=0)
    paid_amount: float = Field(0.0, ge=0)
    notes: Optional[str] = None
    items: List[BatchSaleItemArgs] = Field(..., min_length=1)


class BatchCollectionArgs(BaseModel):
    customer: str = Field(..., description="Customer ID, customer_code, physical_page_number, or name")
    amount: float = Field(0.0, ge=0)
    discount_amount: float = Field(0.0, ge=0)
    payment_method: str = Field("cash", description="cash, bank_transfer, cheque, card, mobile_wallet")
    collection_date: Optional[datetime] = None
    reference_no: Optional[str] = None
    sale_id: Optional[str] = None
    notes: Optional[str] = None


class BatchExpenseArgs(BaseModel):
    category: str = Field(..., description="Expense category ID or name (e.g. Transport, Electricity Bill)")
    amount: float = Field(..., gt=0)
    expense_date: Optional[datetime] = None
    payment_method: str = Field("Cash")
    reference_no: Optional[str] = None
    description: Optional[str] = None


class BatchCashOutArgs(BaseModel):
    amount: float = Field(..., gt=0)
    reason: str = Field(..., min_length=1)
    cash_out_date: Optional[datetime] = None
    notes: Optional[str] = None


class ReconcileDailyCashArgs(BaseModel):
    target_date: Optional[str] = Field(None, description="Business date YYYY-MM-DD (defaults to today in business timezone)")
    physical_cash_in_hand: Optional[float] = Field(None, ge=0, description="Actual counted physical cash to verify against")
    sales: List[BatchSaleArgs] = Field(default_factory=list)
    collections: List[BatchCollectionArgs] = Field(default_factory=list)
    expenses: List[BatchExpenseArgs] = Field(default_factory=list)
    cash_outs: List[BatchCashOutArgs] = Field(default_factory=list)


class CommitDailyBatchArgs(ReconcileDailyCashArgs):
    idempotency_key: str = Field(..., min_length=4, max_length=128, description="Unique key for this batch so retries never duplicate entries")
    require_cash_match: bool = Field(False, description="If true and physical_cash_in_hand is provided, abort unless reconciliation_status == EXACT_MATCH")


# --- Customers ---
class SearchCustomersArgs(BaseModel):
    search: Optional[str] = Field(None, description="Search by name, phone, customer_code, or physical_page_number")
    status: Optional[str] = Field(None, description="active or inactive")
    due_only: bool = Field(False, description="Return only customers with outstanding due > 0")
    page: int = Field(1, ge=1)
    size: int = Field(20, ge=1, le=100)


class GetCustomerLedgerArgs(BaseModel):
    customer: str = Field(..., description="Customer ID, customer_code, physical_page_number, or name")
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    page: int = Field(1, ge=1)
    page_size: int = Field(25, ge=1, le=100)


class EmptyArgs(BaseModel):
    search: Optional[str] = None


class CreateCustomerArgs(BaseModel):
    name: str = Field(..., min_length=2, max_length=150)
    phone: Optional[str] = None
    customer_code: Optional[str] = None
    address: Optional[str] = None
    physical_page_number: Optional[str] = None
    opening_balance: float = Field(0.0, ge=0.0)
    notes: Optional[str] = None


class UpdateCustomerArgs(BaseModel):
    customer: str = Field(..., description="Customer ID, customer_code, physical_page_number, or name")
    name: Optional[str] = Field(None, min_length=2, max_length=150)
    phone: Optional[str] = None
    address: Optional[str] = None
    physical_page_number: Optional[str] = None
    status: Optional[str] = None
    notes: Optional[str] = None


class DeleteCustomerArgs(BaseModel):
    customer_id: str


# --- Products ---
class SearchProductsArgs(BaseModel):
    search: Optional[str] = None
    category: Optional[str] = None
    status: Optional[str] = None
    product_type: Optional[str] = None
    page: int = Field(1, ge=1)
    size: int = Field(20, ge=1, le=100)


class CreateProductArgs(BaseModel):
    name: str = Field(..., min_length=2, max_length=200)
    unit: str = Field(..., min_length=1, max_length=30)
    selling_price: float = Field(0.0, ge=0.0)
    opening_stock: float = Field(0.0, ge=0.0)
    opening_stock_unit_cost: float = Field(0.0, ge=0.0)
    minimum_stock: float = Field(0.0, ge=0.0)
    product_code: Optional[str] = None
    category: Optional[str] = None
    brand: Optional[str] = None
    barcode: Optional[str] = None
    notes: Optional[str] = None


class UpdateProductArgs(BaseModel):
    product: str = Field(..., description="Product ID, product_code, barcode, or name")
    name: Optional[str] = None
    unit: Optional[str] = None
    selling_price: Optional[float] = Field(None, ge=0.0)
    opening_stock_unit_cost: Optional[float] = Field(None, ge=0.0)
    minimum_stock: Optional[float] = Field(None, ge=0.0)
    category: Optional[str] = None
    brand: Optional[str] = None
    barcode: Optional[str] = None
    status: Optional[str] = None
    notes: Optional[str] = None


class DeleteProductArgs(BaseModel):
    product_id: str


# --- Sales ---
class ListSalesArgs(BaseModel):
    search: Optional[str] = None
    customer_id: Optional[str] = None
    payment_status: Optional[str] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    sort_by: str = Field("newest")
    page: int = Field(1, ge=1)
    size: int = Field(20, ge=1, le=100)


class CreateSaleArgs(BatchSaleArgs):
    idempotency_key: Optional[str] = Field(None, max_length=128)


class UpdateSaleArgs(BaseModel):
    sale_id: str
    customer_id: Optional[str] = None
    sale_date: Optional[datetime] = None
    discount_amount: Optional[float] = Field(None, ge=0.0)
    tax_amount: Optional[float] = Field(None, ge=0.0)
    paid_amount: Optional[float] = Field(None, ge=0.0)
    notes: Optional[str] = None
    items: Optional[List[BatchSaleItemArgs]] = None


class DeleteSaleArgs(BaseModel):
    sale_id: str


# --- Collections ---
class ListCollectionsArgs(BaseModel):
    search: Optional[str] = None
    customer_id: Optional[str] = None
    payment_method: Optional[str] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    page: int = Field(1, ge=1)
    size: int = Field(20, ge=1, le=100)


class CreateCollectionArgs(BatchCollectionArgs):
    idempotency_key: Optional[str] = Field(None, max_length=128)


class UpdateCollectionArgs(BaseModel):
    collection_id: str
    amount: Optional[float] = Field(None, ge=0.0)
    discount_amount: Optional[float] = Field(None, ge=0.0)
    payment_method: Optional[str] = None
    collection_date: Optional[datetime] = None
    reference_no: Optional[str] = None
    notes: Optional[str] = None


class DeleteCollectionArgs(BaseModel):
    collection_id: str


# --- Expenses ---
class ListExpenseCategoriesArgs(BaseModel):
    active_only: bool = True


class CreateExpenseCategoryArgs(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = None


class ListExpensesArgs(BaseModel):
    search: Optional[str] = None
    category_id: Optional[str] = None
    payment_method: Optional[str] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    page: int = Field(1, ge=1)
    size: int = Field(50, ge=1, le=100)


class CreateExpenseArgs(BatchExpenseArgs):
    idempotency_key: Optional[str] = Field(None, max_length=128)


class UpdateExpenseArgs(BaseModel):
    expense_id: str
    category: Optional[str] = None
    amount: Optional[float] = Field(None, gt=0)
    expense_date: Optional[datetime] = None
    payment_method: Optional[str] = None
    reference_no: Optional[str] = None
    description: Optional[str] = None


class DeleteExpenseArgs(BaseModel):
    expense_id: str


# --- Cash Book & Cash Out ---
class GetCashBookArgs(BaseModel):
    target_date: Optional[str] = Field(None, description="YYYY-MM-DD (defaults to today in business timezone)")
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None


class ListCashOutsArgs(BaseModel):
    search: Optional[str] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    page: int = Field(1, ge=1)
    size: int = Field(50, ge=1, le=100)


class CreateCashOutArgs(BatchCashOutArgs):
    idempotency_key: Optional[str] = Field(None, max_length=128)


class UpdateCashOutArgs(BaseModel):
    cash_out_id: str
    amount: Optional[float] = Field(None, gt=0)
    cash_out_date: Optional[datetime] = None
    reason: Optional[str] = None
    notes: Optional[str] = None


class DeleteCashOutArgs(BaseModel):
    cash_out_id: str


# --- Suppliers & Payments ---
class SearchSuppliersArgs(BaseModel):
    search: Optional[str] = None
    status: Optional[str] = None
    due_only: bool = False
    page: int = Field(1, ge=1)
    size: int = Field(20, ge=1, le=100)


class GetSupplierLedgerArgs(BaseModel):
    supplier: str = Field(..., description="Supplier ID, supplier_code, or name")
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    page: int = Field(1, ge=1)
    page_size: int = Field(25, ge=1, le=100)


class CreateSupplierArgs(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    phone: Optional[str] = None
    address: Optional[str] = None
    supplier_code: Optional[str] = None
    opening_balance: float = Field(0.0, ge=0.0)
    notes: Optional[str] = None


class UpdateSupplierArgs(BaseModel):
    supplier: str
    name: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    status: Optional[str] = None
    notes: Optional[str] = None


class DeleteSupplierArgs(BaseModel):
    supplier_id: str


class ListSupplierPaymentsArgs(BaseModel):
    search: Optional[str] = None
    supplier_id: Optional[str] = None
    payment_method: Optional[str] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    page: int = Field(1, ge=1)
    size: int = Field(20, ge=1, le=100)


class CreateSupplierPaymentArgs(BaseModel):
    supplier: str = Field(..., description="Supplier ID, supplier_code, or name")
    amount: float = Field(..., gt=0.0)
    payment_method: str = Field("cash")
    payment_date: Optional[datetime] = None
    reference_no: Optional[str] = None
    purchase_id: Optional[str] = None
    notes: Optional[str] = None
    idempotency_key: Optional[str] = Field(None, max_length=128)


class UpdateSupplierPaymentArgs(BaseModel):
    payment_id: str
    amount: Optional[float] = Field(None, gt=0.0)
    payment_method: Optional[str] = None
    payment_date: Optional[datetime] = None
    reference_no: Optional[str] = None
    notes: Optional[str] = None


class DeleteSupplierPaymentArgs(BaseModel):
    payment_id: str


# --- Purchases ---
class ListPurchasesArgs(BaseModel):
    search: Optional[str] = None
    supplier_id: Optional[str] = None
    payment_status: Optional[str] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    page: int = Field(1, ge=1)
    size: int = Field(20, ge=1, le=100)


class PurchaseItemArgs(BaseModel):
    product: str = Field(..., description="Product ID, product_code, barcode, or name")
    quantity: float = Field(..., gt=0.0)
    unit_price: float = Field(..., ge=0.0)
    discount: float = Field(0.0, ge=0.0)
    total_price: Optional[float] = Field(None, ge=0.0)
    pricing_mode: str = Field("unit_price")


class CreatePurchaseArgs(BaseModel):
    supplier: str = Field(..., description="Supplier ID, supplier_code, or name")
    purchase_no: Optional[str] = None
    invoice_no: Optional[str] = None
    purchase_date: Optional[datetime] = None
    discount_amount: float = Field(0.0, ge=0.0)
    tax_amount: float = Field(0.0, ge=0.0)
    paid_amount: float = Field(0.0, ge=0.0)
    notes: Optional[str] = None
    items: List[PurchaseItemArgs] = Field(..., min_length=1)
    idempotency_key: Optional[str] = Field(None, max_length=128)


class UpdatePurchaseArgs(BaseModel):
    purchase_id: str
    supplier_id: Optional[str] = None
    invoice_no: Optional[str] = None
    purchase_date: Optional[datetime] = None
    discount_amount: Optional[float] = Field(None, ge=0.0)
    tax_amount: Optional[float] = Field(None, ge=0.0)
    paid_amount: Optional[float] = Field(None, ge=0.0)
    notes: Optional[str] = None
    items: Optional[List[PurchaseItemArgs]] = None


class DeletePurchaseArgs(BaseModel):
    purchase_id: str


# --- Sale & Product Returns ---
class ListReturnsArgs(BaseModel):
    search: Optional[str] = None
    party_id: Optional[str] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    page: int = Field(1, ge=1)
    size: int = Field(20, ge=1, le=100)


class ReturnItemArgs(BaseModel):
    product: str
    quantity: float = Field(..., gt=0.0)
    unit_price: float = Field(..., ge=0.0)
    total_price: Optional[float] = Field(None, ge=0.0)
    notes: Optional[str] = None


class CreateSaleReturnArgs(BaseModel):
    customer: str
    sale_id: Optional[str] = None
    return_date: Optional[datetime] = None
    refund_amount: float = Field(0.0, ge=0.0)
    reason: Optional[str] = None
    items: List[ReturnItemArgs] = Field(..., min_length=1)


class UpdateSaleReturnArgs(BaseModel):
    return_id: str
    refund_amount: Optional[float] = Field(None, ge=0.0)
    reason: Optional[str] = None
    items: Optional[List[ReturnItemArgs]] = None


class DeleteReturnArgs(BaseModel):
    return_id: str


class CreateProductReturnArgs(BaseModel):
    supplier: str
    purchase_id: Optional[str] = None
    return_date: Optional[datetime] = None
    refund_received: float = Field(0.0, ge=0.0)
    reason: Optional[str] = None
    items: List[ReturnItemArgs] = Field(..., min_length=1)


class UpdateProductReturnArgs(BaseModel):
    return_id: str
    refund_received: Optional[float] = Field(None, ge=0.0)
    reason: Optional[str] = None
    items: Optional[List[ReturnItemArgs]] = None


# --- Farm ---
class ListFarmsArgs(BaseModel):
    status: Optional[str] = None


class CreateFarmArgs(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    code: Optional[str] = None
    previous_tray: float = Field(0.0, ge=0.0)
    address: Optional[str] = None
    contact_number: Optional[str] = None
    notes: Optional[str] = None


class UpdateFarmArgs(BaseModel):
    farm: str
    name: Optional[str] = None
    address: Optional[str] = None
    contact_number: Optional[str] = None
    status: Optional[str] = None
    previous_tray: Optional[float] = Field(None, ge=0.0)
    notes: Optional[str] = None


class DeleteFarmArgs(BaseModel):
    farm_id: str


class ListFarmRecordsArgs(BaseModel):
    farm: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    search: Optional[str] = None
    page: int = Field(1, ge=1)
    size: int = Field(50, ge=1, le=100)


class CreateFarmProductionArgs(BaseModel):
    farm: str = Field(..., description="Farm ID, code, or name")
    production_date: date
    tray_quantity: float = Field(..., gt=0.0)
    notes: Optional[str] = None


class UpdateFarmProductionArgs(BaseModel):
    production_id: str
    farm_id: Optional[str] = None
    production_date: Optional[date] = None
    tray_quantity: Optional[float] = Field(None, gt=0.0)
    notes: Optional[str] = None


class DeleteFarmRecordArgs(BaseModel):
    record_id: str


class DeliveryEntryArgs(BaseModel):
    destination: str = Field(..., min_length=1, max_length=200)
    tray_quantity: float = Field(..., gt=0.0)
    notes: Optional[str] = None


class CreateFarmDeliveryArgs(BaseModel):
    farm: str = Field(..., description="Farm ID, code, or name")
    delivery_date: date
    destination: Optional[str] = None
    tray_quantity: Optional[float] = Field(None, gt=0.0)
    notes: Optional[str] = None
    entries: Optional[List[DeliveryEntryArgs]] = Field(None, description="Optional batch of multiple destinations on the same date")


class UpdateFarmDeliveryArgs(BaseModel):
    delivery_id: str
    farm_id: Optional[str] = None
    delivery_date: Optional[date] = None
    destination: Optional[str] = None
    tray_quantity: Optional[float] = Field(None, gt=0.0)
    notes: Optional[str] = None


class GetFarmReportArgs(BaseModel):
    farm: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None


# --- Reports ---
class DashboardOverviewArgs(BaseModel):
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None


class DailyCashReportArgs(BaseModel):
    target_date: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None


class DailyStockReportArgs(BaseModel):
    product: str = Field(..., description="Product ID, product_code, barcode, or name")
    target_date: str = Field(..., description="YYYY-MM-DD")


class DateRangeReportArgs(BaseModel):
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    preset_range: Optional[str] = None
    search: Optional[str] = None


class CashOutReportArgs(BaseModel):
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    search: Optional[str] = None
    reason: Optional[str] = None
    page: int = Field(1, ge=1)
    page_size: int = Field(50, ge=1, le=200)


# ==============================================================================
# TOOL HANDLERS
# ==============================================================================

async def _h_reconcile_daily_cash(db: AsyncSession, ctx: McpExecutionContext, args: ReconcileDailyCashArgs) -> Dict[str, Any]:
    return await preview_and_reconcile_daily_batch(
        db,
        target_date=args.target_date,
        physical_cash_in_hand=args.physical_cash_in_hand,
        sales=[s.model_dump() for s in args.sales],
        collections=[c.model_dump() for c in args.collections],
        expenses=[e.model_dump() for e in args.expenses],
        cash_outs=[co.model_dump() for co in args.cash_outs],
    )


async def _h_commit_daily_batch(db: AsyncSession, ctx: McpExecutionContext, args: CommitDailyBatchArgs) -> Dict[str, Any]:
    return await commit_daily_batch(
        db,
        api_key=ctx.api_key,
        user_id=ctx.user_id,
        key_permissions=ctx.permissions,
        idempotency_key=args.idempotency_key,
        target_date=args.target_date,
        physical_cash_in_hand=args.physical_cash_in_hand,
        require_cash_match=args.require_cash_match,
        sales=[s.model_dump() for s in args.sales],
        collections=[c.model_dump() for c in args.collections],
        expenses=[e.model_dump() for e in args.expenses],
        cash_outs=[co.model_dump() for co in args.cash_outs],
    )


# --- Customers ---
async def _h_search_customers(db: AsyncSession, ctx: McpExecutionContext, args: SearchCustomersArgs) -> Dict[str, Any]:
    if args.due_only and "customer.due.view" not in ctx.permissions and "customer.view" not in ctx.permissions:
        raise EntityResolutionError(kind="invalid", entity_type="permission", query="customer.due.view", message="Missing customer.due.view")
    skip = (args.page - 1) * args.size
    items, total = await customer_service.get_customers_paginated(
        db, skip=skip, limit=args.size, search=args.search, status=args.status, due_only=args.due_only
    )
    return {
        "total": total,
        "page": args.page,
        "size": args.size,
        "items": [
            {
                "id": c.id,
                "customer_code": c.customer_code,
                "name": c.name,
                "phone": c.phone,
                "physical_page_number": c.physical_page_number,
                "current_balance": round(float(c.current_balance or 0.0), 2),
                "opening_balance": round(float(c.opening_balance or 0.0), 2),
                "status": c.status,
            }
            for c in items
        ],
    }


async def _h_get_customer_ledger(db: AsyncSession, ctx: McpExecutionContext, args: GetCustomerLedgerArgs) -> Dict[str, Any]:
    cust = await resolve_customer(db, args.customer, require_active=False)
    ledger = await customer_service.get_customer_ledger(
        db,
        cust.id,
        start_date=args.start_date,
        end_date=args.end_date,
        page=args.page,
        page_size=args.page_size,
        order="desc",
    )
    if "customer.ledger.summary.view" not in ctx.permissions:
        ledger["summary"] = None
    return _dump(ledger)


async def _h_get_customer_dues_summary(db: AsyncSession, ctx: McpExecutionContext, args: EmptyArgs) -> Dict[str, Any]:
    total_customers, total_amount = await customer_service.get_dues_summary(db, search=args.search)
    return {"total_customers_with_due": total_customers, "total_due_amount": total_amount}


async def _h_create_customer(db: AsyncSession, ctx: McpExecutionContext, args: CreateCustomerArgs) -> Dict[str, Any]:
    if args.physical_page_number is not None and "customer.physical_page.manage" not in ctx.permissions:
        raise HTTPException(status_code=403, detail="API key lacks customer.physical_page.manage to set physical_page_number.")
    cust = await customer_service.create_customer(db, CustomerCreate(**args.model_dump()))
    return {"customer": {
        "id": cust.id,
        "customer_code": cust.customer_code,
        "name": cust.name,
        "phone": cust.phone,
        "physical_page_number": cust.physical_page_number,
        "current_balance": cust.current_balance,
        "status": cust.status,
    }}


async def _h_update_customer(db: AsyncSession, ctx: McpExecutionContext, args: UpdateCustomerArgs) -> Dict[str, Any]:
    cust = await resolve_customer(db, args.customer, require_active=False)
    update_fields = args.model_dump(exclude={"customer"}, exclude_unset=True)
    if "physical_page_number" in update_fields and "customer.physical_page.manage" not in ctx.permissions:
        raise HTTPException(status_code=403, detail="API key lacks customer.physical_page.manage.")
    non_page_fields = {k: v for k, v in update_fields.items() if k != "physical_page_number"}
    if non_page_fields and "customer.edit" not in ctx.permissions:
        raise HTTPException(status_code=403, detail="API key lacks customer.edit for non-page fields.")
    updated = await customer_service.update_customer(db, cust.id, CustomerUpdate(**update_fields))
    return {"customer": {
        "id": updated.id,
        "customer_code": updated.customer_code,
        "name": updated.name,
        "phone": updated.phone,
        "physical_page_number": updated.physical_page_number,
        "current_balance": updated.current_balance,
        "status": updated.status,
    }}


async def _h_delete_customer(db: AsyncSession, ctx: McpExecutionContext, args: DeleteCustomerArgs) -> Dict[str, Any]:
    await customer_service.delete_customer(db, args.customer_id)
    return {"deleted": True, "id": args.customer_id}


# --- Products ---
async def _h_search_products(db: AsyncSession, ctx: McpExecutionContext, args: SearchProductsArgs) -> Dict[str, Any]:
    skip = (args.page - 1) * args.size
    items, total = await product_service.get_products_paginated(
        db, skip=skip, limit=args.size, search=args.search, category=args.category, status=args.status, product_type=args.product_type
    )
    return {
        "total": total,
        "page": args.page,
        "size": args.size,
        "items": [
            {
                "id": p.id,
                "product_code": p.product_code,
                "name": p.name,
                "category": p.category,
                "unit": p.unit,
                "selling_price": float(p.selling_price or 0.0),
                "current_stock": float(p.current_stock or 0.0),
                "product_type": p.product_type,
                "status": p.status,
            }
            for p in items
        ],
    }


async def _h_create_product(db: AsyncSession, ctx: McpExecutionContext, args: CreateProductArgs) -> Dict[str, Any]:
    prod = await product_service.create_product(db, ProductCreate(**args.model_dump()))
    return {"product": {"id": prod.id, "product_code": prod.product_code, "name": prod.name, "unit": prod.unit, "selling_price": prod.selling_price, "current_stock": prod.current_stock}}


async def _h_update_product(db: AsyncSession, ctx: McpExecutionContext, args: UpdateProductArgs) -> Dict[str, Any]:
    prod = await resolve_product(db, args.product, require_active=False, allow_farm=True)
    upd = args.model_dump(exclude={"product"}, exclude_unset=True)
    updated = await product_service.update_product(db, prod.id, ProductUpdate(**upd))
    return {"product": {"id": updated.id, "product_code": updated.product_code, "name": updated.name, "unit": updated.unit, "selling_price": updated.selling_price, "current_stock": updated.current_stock, "status": updated.status}}


async def _h_delete_product(db: AsyncSession, ctx: McpExecutionContext, args: DeleteProductArgs) -> Dict[str, Any]:
    await product_service.delete_product(db, args.product_id)
    return {"deleted": True, "id": args.product_id}


# --- Sales ---
async def _h_list_sales(db: AsyncSession, ctx: McpExecutionContext, args: ListSalesArgs) -> Dict[str, Any]:
    bs = await setting_service.get_business_settings(db)
    s_dt, e_dt = normalize_date_range(args.start_date, args.end_date, tz_str=bs.timezone or "UTC", default_to_today=False)
    skip = (args.page - 1) * args.size
    sales, total = await sale_service.get_sales_paginated(
        db, skip=skip, limit=args.size, search=args.search, customer_id=args.customer_id,
        payment_status=args.payment_status, start_date=s_dt, end_date=e_dt, sort_by=args.sort_by,
    )
    return {
        "total": total,
        "page": args.page,
        "size": args.size,
        "items": [
            {
                "id": s.id,
                "invoice_no": s.invoice_no,
                "customer_id": s.customer_id,
                "customer_name": s.customer.name if s.customer else None,
                "sale_date": s.sale_date.isoformat(),
                "grand_total": s.grand_total,
                "paid_amount": s.paid_amount,
                "due_amount": s.due_amount,
                "payment_status": s.payment_status,
                "created_by_user_id": s.user_id,
                "items_count": len(s.items),
            }
            for s in sales
        ],
    }


async def _h_create_sale(db: AsyncSession, ctx: McpExecutionContext, args: CreateSaleArgs) -> Dict[str, Any]:
    async def _do() -> Dict[str, Any]:
        cust = await resolve_customer(db, args.customer)
        resolved_items: List[SaleItemCreate] = []
        for it in args.items:
            prod = await resolve_product(db, it.product, allow_farm=False)
            price = it.unit_price if it.unit_price is not None else float(prod.selling_price or 0.0)
            resolved_items.append(
                SaleItemCreate(
                    product_id=prod.id,
                    quantity=it.quantity,
                    unit_price=price,
                    discount=it.discount,
                    total_price=it.total_price,
                    pricing_mode=it.pricing_mode,
                )
            )
        sale_dt = args.sale_date
        if sale_dt is None:
            _, sale_dt = await resolve_business_datetime(db)
        sale = await sale_service.create_sale(
            db,
            ctx.user_id,
            SaleCreate(
                customer_id=cust.id,
                invoice_no=args.invoice_no,
                sale_date=sale_dt,
                discount_amount=args.discount_amount,
                tax_amount=args.tax_amount,
                paid_amount=args.paid_amount,
                notes=args.notes,
                items=resolved_items,
            ),
        )
        return {
            "sale": {
                "id": sale.id,
                "invoice_no": sale.invoice_no,
                "customer_id": sale.customer_id,
                "customer_name": cust.name,
                "grand_total": sale.grand_total,
                "paid_amount": sale.paid_amount,
                "due_amount": sale.due_amount,
                "payment_status": sale.payment_status,
                "sale_date": sale.sale_date.isoformat(),
            }
        }

    return await run_with_idempotency(
        db,
        api_key_id=ctx.api_key_id,
        operation="create_sale",
        idempotency_key=args.idempotency_key,
        payload_obj=args.model_dump(mode="json", exclude={"idempotency_key"}),
        fn=_do,
    )


async def _h_update_sale(db: AsyncSession, ctx: McpExecutionContext, args: UpdateSaleArgs) -> Dict[str, Any]:
    resolved_items = None
    if args.items is not None:
        resolved_items = []
        for it in args.items:
            prod = await resolve_product(db, it.product, allow_farm=False)
            price = it.unit_price if it.unit_price is not None else float(prod.selling_price or 0.0)
            resolved_items.append(
                SaleItemCreate(
                    product_id=prod.id,
                    quantity=it.quantity,
                    unit_price=price,
                    discount=it.discount,
                    total_price=it.total_price,
                    pricing_mode=it.pricing_mode,
                )
            )
    sale = await sale_service.update_sale(
        db,
        args.sale_id,
        SaleUpdate(
            customer_id=args.customer_id,
            sale_date=args.sale_date,
            discount_amount=args.discount_amount,
            tax_amount=args.tax_amount,
            paid_amount=args.paid_amount,
            notes=args.notes,
            items=resolved_items,
        ),
    )
    return {"sale": {"id": sale.id, "invoice_no": sale.invoice_no, "grand_total": sale.grand_total, "paid_amount": sale.paid_amount, "due_amount": sale.due_amount}}


async def _h_delete_sale(db: AsyncSession, ctx: McpExecutionContext, args: DeleteSaleArgs) -> Dict[str, Any]:
    await sale_service.delete_sale(db, args.sale_id)
    return {"deleted": True, "id": args.sale_id}


# --- Collections ---
async def _h_list_collections(db: AsyncSession, ctx: McpExecutionContext, args: ListCollectionsArgs) -> Dict[str, Any]:
    skip = (args.page - 1) * args.size
    cols, total = await customer_collection_service.get_collections_paginated(
        db, skip=skip, limit=args.size, search=args.search, customer_id=args.customer_id,
        payment_method=args.payment_method, start_date=args.start_date, end_date=args.end_date,
    )
    return {
        "total": total,
        "page": args.page,
        "size": args.size,
        "items": [
            {
                "id": c.id,
                "collection_no": c.collection_no,
                "customer_id": c.customer_id,
                "customer_name": c.customer.name if c.customer else None,
                "amount": c.amount,
                "discount_amount": c.discount_amount,
                "payment_method": c.payment_method,
                "collection_date": c.collection_date.isoformat(),
            }
            for c in cols
        ],
    }


async def _h_create_collection(db: AsyncSession, ctx: McpExecutionContext, args: CreateCollectionArgs) -> Dict[str, Any]:
    async def _do() -> Dict[str, Any]:
        cust = await resolve_customer(db, args.customer)
        col_dt = args.collection_date
        if col_dt is None:
            _, col_dt = await resolve_business_datetime(db)
        col = await customer_collection_service.create_collection(
            db,
            ctx.user_id,
            CustomerCollectionCreate(
                customer_id=cust.id,
                amount=args.amount,
                discount_amount=args.discount_amount,
                payment_method=args.payment_method,
                collection_date=col_dt,
                reference_no=args.reference_no,
                sale_id=args.sale_id,
                notes=args.notes,
            ),
        )
        return {
            "collection": {
                "id": col.id,
                "collection_no": col.collection_no,
                "customer_id": col.customer_id,
                "customer_name": cust.name,
                "amount": col.amount,
                "discount_amount": col.discount_amount,
                "payment_method": col.payment_method,
                "collection_date": col.collection_date.isoformat(),
            }
        }

    return await run_with_idempotency(
        db,
        api_key_id=ctx.api_key_id,
        operation="create_collection",
        idempotency_key=args.idempotency_key,
        payload_obj=args.model_dump(mode="json", exclude={"idempotency_key"}),
        fn=_do,
    )


async def _h_update_collection(db: AsyncSession, ctx: McpExecutionContext, args: UpdateCollectionArgs) -> Dict[str, Any]:
    upd = args.model_dump(exclude={"collection_id"}, exclude_unset=True)
    col = await customer_collection_service.update_collection(
        db, ctx.user_id, args.collection_id, CustomerCollectionUpdate(**upd)
    )
    return {"collection": {"id": col.id, "collection_no": col.collection_no, "amount": col.amount, "discount_amount": col.discount_amount}}


async def _h_delete_collection(db: AsyncSession, ctx: McpExecutionContext, args: DeleteCollectionArgs) -> Dict[str, Any]:
    await customer_collection_service.delete_collection(db, ctx.user_id, args.collection_id)
    return {"deleted": True, "id": args.collection_id}


# --- Expenses ---
async def _h_list_expense_categories(db: AsyncSession, ctx: McpExecutionContext, args: ListExpenseCategoriesArgs) -> Dict[str, Any]:
    cats = await expense_service.list_categories(db, active_only=args.active_only)
    return {"items": _dump(cats)}


async def _h_create_expense_category(db: AsyncSession, ctx: McpExecutionContext, args: CreateExpenseCategoryArgs) -> Dict[str, Any]:
    cat = await expense_service.create_category(db, ExpenseCategoryCreate(name=args.name, description=args.description))
    return {"category": _dump(cat)}


async def _h_list_expenses(db: AsyncSession, ctx: McpExecutionContext, args: ListExpensesArgs) -> Dict[str, Any]:
    bs = await setting_service.get_business_settings(db)
    s_dt, e_dt = normalize_date_range(args.start_date, args.end_date, tz_str=bs.timezone or "UTC", default_to_today=False)
    items, total, agg = await expense_service.list_expenses(
        db, search=args.search, category_id=args.category_id, payment_method=args.payment_method,
        start_date=s_dt, end_date=e_dt, page=args.page, page_size=args.size,
    )
    return {"total": total, "page": args.page, "size": args.size, "aggregate": agg, "items": _dump(items)}


async def _h_create_expense(db: AsyncSession, ctx: McpExecutionContext, args: CreateExpenseArgs) -> Dict[str, Any]:
    async def _do() -> Dict[str, Any]:
        cat = await resolve_expense_category(db, args.category)
        exp_dt = args.expense_date
        if exp_dt is None:
            _, exp_dt = await resolve_business_datetime(db)
        exp = await expense_service.create_expense(
            db,
            ExpenseCreate(
                category_id=cat.id,
                amount=args.amount,
                expense_date=exp_dt,
                payment_method=args.payment_method,
                reference_no=args.reference_no,
                description=args.description,
            ),
            user_id=ctx.user_id,
        )
        return {"expense": _dump(exp)}

    return await run_with_idempotency(
        db,
        api_key_id=ctx.api_key_id,
        operation="create_expense",
        idempotency_key=args.idempotency_key,
        payload_obj=args.model_dump(mode="json", exclude={"idempotency_key"}),
        fn=_do,
    )


async def _h_update_expense(db: AsyncSession, ctx: McpExecutionContext, args: UpdateExpenseArgs) -> Dict[str, Any]:
    upd = args.model_dump(exclude={"expense_id", "category"}, exclude_unset=True)
    if args.category is not None:
        cat = await resolve_expense_category(db, args.category)
        upd["category_id"] = cat.id
    exp = await expense_service.update_expense(db, args.expense_id, ExpenseUpdate(**upd))
    return {"expense": _dump(exp)}


async def _h_delete_expense(db: AsyncSession, ctx: McpExecutionContext, args: DeleteExpenseArgs) -> Dict[str, Any]:
    await expense_service.delete_expense(db, args.expense_id)
    return {"deleted": True, "id": args.expense_id}


# --- Cash Book & Cash Out ---
async def _h_get_cash_book(db: AsyncSession, ctx: McpExecutionContext, args: GetCashBookArgs) -> Dict[str, Any]:
    summary = await cash_book_service.get_cash_book(
        db, target_date=args.target_date, start_date=args.start_date, end_date=args.end_date
    )
    return _dump(summary)


async def _h_list_cash_outs(db: AsyncSession, ctx: McpExecutionContext, args: ListCashOutsArgs) -> Dict[str, Any]:
    skip = (args.page - 1) * args.size
    items, total = await cash_out_service.get_cash_outs(
        db, skip=skip, limit=args.size, start_date=args.start_date, end_date=args.end_date, search=args.search
    )
    return {"total": total, "page": args.page, "size": args.size, "items": _dump(items)}


async def _h_create_cash_out(db: AsyncSession, ctx: McpExecutionContext, args: CreateCashOutArgs) -> Dict[str, Any]:
    async def _do() -> Dict[str, Any]:
        co_dt = args.cash_out_date
        if co_dt is None:
            _, co_dt = await resolve_business_datetime(db)
        co = await cash_out_service.create_cash_out(
            db, ctx.user_id, CashOutCreate(amount=args.amount, cash_out_date=co_dt, reason=args.reason, notes=args.notes)
        )
        return {"cash_out": _dump(co)}

    return await run_with_idempotency(
        db,
        api_key_id=ctx.api_key_id,
        operation="create_cash_out",
        idempotency_key=args.idempotency_key,
        payload_obj=args.model_dump(mode="json", exclude={"idempotency_key"}),
        fn=_do,
    )


async def _h_update_cash_out(db: AsyncSession, ctx: McpExecutionContext, args: UpdateCashOutArgs) -> Dict[str, Any]:
    upd = args.model_dump(exclude={"cash_out_id"}, exclude_unset=True)
    co = await cash_out_service.update_cash_out(db, args.cash_out_id, CashOutUpdate(**upd))
    return {"cash_out": _dump(co)}


async def _h_delete_cash_out(db: AsyncSession, ctx: McpExecutionContext, args: DeleteCashOutArgs) -> Dict[str, Any]:
    await cash_out_service.delete_cash_out(db, args.cash_out_id)
    return {"deleted": True, "id": args.cash_out_id}


# --- Suppliers & Payments ---
async def _h_search_suppliers(db: AsyncSession, ctx: McpExecutionContext, args: SearchSuppliersArgs) -> Dict[str, Any]:
    skip = (args.page - 1) * args.size
    items, total = await supplier_service.get_suppliers_paginated(
        db, skip=skip, limit=args.size, search=args.search, status=args.status, due_only=args.due_only
    )
    return {
        "total": total,
        "page": args.page,
        "size": args.size,
        "items": [
            {
                "id": s.id,
                "supplier_code": s.supplier_code,
                "name": s.name,
                "company_name": s.company_name,
                "phone": s.phone,
                "current_balance": round(float(s.current_balance or 0.0), 2),
                "status": s.status,
            }
            for s in items
        ],
    }


async def _h_get_supplier_ledger(db: AsyncSession, ctx: McpExecutionContext, args: GetSupplierLedgerArgs) -> Dict[str, Any]:
    sup = await resolve_supplier(db, args.supplier, require_active=False)
    ledger = await supplier_service.get_supplier_ledger(
        db, sup.id, start_date=args.start_date, end_date=args.end_date, page=args.page, page_size=args.page_size, order="desc"
    )
    return _dump(ledger)


async def _h_create_supplier(db: AsyncSession, ctx: McpExecutionContext, args: CreateSupplierArgs) -> Dict[str, Any]:
    sup = await supplier_service.create_supplier(db, SupplierCreate(**args.model_dump()))
    return {"supplier": {"id": sup.id, "supplier_code": sup.supplier_code, "name": sup.name, "current_balance": sup.current_balance}}


async def _h_update_supplier(db: AsyncSession, ctx: McpExecutionContext, args: UpdateSupplierArgs) -> Dict[str, Any]:
    sup = await resolve_supplier(db, args.supplier, require_active=False)
    upd = args.model_dump(exclude={"supplier"}, exclude_unset=True)
    updated = await supplier_service.update_supplier(db, sup.id, SupplierUpdate(**upd))
    return {"supplier": {"id": updated.id, "supplier_code": updated.supplier_code, "name": updated.name, "status": updated.status}}


async def _h_delete_supplier(db: AsyncSession, ctx: McpExecutionContext, args: DeleteSupplierArgs) -> Dict[str, Any]:
    await supplier_service.delete_supplier(db, args.supplier_id)
    return {"deleted": True, "id": args.supplier_id}


async def _h_list_supplier_payments(db: AsyncSession, ctx: McpExecutionContext, args: ListSupplierPaymentsArgs) -> Dict[str, Any]:
    skip = (args.page - 1) * args.size
    items, total = await supplier_payment_service.get_supplier_payments_paginated(
        db, skip=skip, limit=args.size, search=args.search, supplier_id=args.supplier_id,
        payment_method=args.payment_method, start_date=args.start_date, end_date=args.end_date,
    )
    return {
        "total": total,
        "page": args.page,
        "size": args.size,
        "items": [
            {
                "id": p.id,
                "payment_no": p.payment_no,
                "supplier_id": p.supplier_id,
                "supplier_name": p.supplier.name if p.supplier else None,
                "amount": p.amount,
                "payment_method": p.payment_method,
                "payment_date": p.payment_date.isoformat(),
            }
            for p in items
        ],
    }


async def _h_create_supplier_payment(db: AsyncSession, ctx: McpExecutionContext, args: CreateSupplierPaymentArgs) -> Dict[str, Any]:
    async def _do() -> Dict[str, Any]:
        sup = await resolve_supplier(db, args.supplier)
        pay_dt = args.payment_date
        if pay_dt is None:
            _, pay_dt = await resolve_business_datetime(db)
        p = await supplier_payment_service.create_supplier_payment(
            db,
            ctx.user_id,
            SupplierPaymentCreate(
                supplier_id=sup.id,
                purchase_id=args.purchase_id,
                amount=args.amount,
                payment_method=args.payment_method,
                reference_no=args.reference_no,
                payment_date=pay_dt,
                notes=args.notes,
            ),
        )
        return {"supplier_payment": {"id": p.id, "payment_no": p.payment_no, "supplier_id": p.supplier_id, "supplier_name": sup.name, "amount": p.amount, "payment_date": p.payment_date.isoformat()}}

    return await run_with_idempotency(
        db,
        api_key_id=ctx.api_key_id,
        operation="create_supplier_payment",
        idempotency_key=args.idempotency_key,
        payload_obj=args.model_dump(mode="json", exclude={"idempotency_key"}),
        fn=_do,
    )


async def _h_update_supplier_payment(db: AsyncSession, ctx: McpExecutionContext, args: UpdateSupplierPaymentArgs) -> Dict[str, Any]:
    upd = args.model_dump(exclude={"payment_id"}, exclude_unset=True)
    p = await supplier_payment_service.update_supplier_payment(db, ctx.user_id, args.payment_id, SupplierPaymentUpdate(**upd))
    return {"supplier_payment": {"id": p.id, "payment_no": p.payment_no, "amount": p.amount}}


async def _h_delete_supplier_payment(db: AsyncSession, ctx: McpExecutionContext, args: DeleteSupplierPaymentArgs) -> Dict[str, Any]:
    await supplier_payment_service.delete_supplier_payment(db, ctx.user_id, args.payment_id)
    return {"deleted": True, "id": args.payment_id}


# --- Purchases ---
async def _h_list_purchases(db: AsyncSession, ctx: McpExecutionContext, args: ListPurchasesArgs) -> Dict[str, Any]:
    skip = (args.page - 1) * args.size
    items, total = await purchase_service.get_purchases_paginated(
        db, skip=skip, limit=args.size, search=args.search, supplier_id=args.supplier_id,
        payment_status=args.payment_status, start_date=args.start_date, end_date=args.end_date,
    )
    return {
        "total": total,
        "page": args.page,
        "size": args.size,
        "items": [
            {
                "id": p.id,
                "purchase_no": p.purchase_no,
                "supplier_id": p.supplier_id,
                "supplier_name": p.supplier.name if p.supplier else None,
                "purchase_date": p.purchase_date.isoformat(),
                "grand_total": p.grand_total,
                "paid_amount": p.paid_amount,
                "due_amount": p.due_amount,
                "payment_status": p.payment_status,
            }
            for p in items
        ],
    }


async def _h_create_purchase(db: AsyncSession, ctx: McpExecutionContext, args: CreatePurchaseArgs) -> Dict[str, Any]:
    async def _do() -> Dict[str, Any]:
        sup = await resolve_supplier(db, args.supplier)
        po_items = []
        for it in args.items:
            prod = await resolve_product(db, it.product, allow_farm=False)
            po_items.append(
                PurchaseItemCreate(
                    product_id=prod.id,
                    quantity=it.quantity,
                    unit_price=it.unit_price,
                    discount=it.discount,
                    total_price=it.total_price,
                    pricing_mode=it.pricing_mode,
                )
            )
        po_dt = args.purchase_date
        if po_dt is None:
            _, po_dt = await resolve_business_datetime(db)
        po = await purchase_service.create_purchase(
            db,
            ctx.user_id,
            PurchaseCreate(
                supplier_id=sup.id,
                purchase_no=args.purchase_no,
                invoice_no=args.invoice_no,
                purchase_date=po_dt,
                discount_amount=args.discount_amount,
                tax_amount=args.tax_amount,
                paid_amount=args.paid_amount,
                notes=args.notes,
                items=po_items,
            ),
        )
        return {"purchase": {"id": po.id, "purchase_no": po.purchase_no, "supplier_name": sup.name, "grand_total": po.grand_total, "paid_amount": po.paid_amount, "due_amount": po.due_amount}}

    return await run_with_idempotency(
        db,
        api_key_id=ctx.api_key_id,
        operation="create_purchase",
        idempotency_key=args.idempotency_key,
        payload_obj=args.model_dump(mode="json", exclude={"idempotency_key"}),
        fn=_do,
    )


async def _h_update_purchase(db: AsyncSession, ctx: McpExecutionContext, args: UpdatePurchaseArgs) -> Dict[str, Any]:
    po_items = None
    if args.items is not None:
        po_items = []
        for it in args.items:
            prod = await resolve_product(db, it.product, allow_farm=False)
            po_items.append(
                PurchaseItemCreate(
                    product_id=prod.id,
                    quantity=it.quantity,
                    unit_price=it.unit_price,
                    discount=it.discount,
                    total_price=it.total_price,
                    pricing_mode=it.pricing_mode,
                )
            )
    po = await purchase_service.update_purchase(
        db,
        args.purchase_id,
        PurchaseUpdate(
            supplier_id=args.supplier_id,
            invoice_no=args.invoice_no,
            purchase_date=args.purchase_date,
            discount_amount=args.discount_amount,
            tax_amount=args.tax_amount,
            paid_amount=args.paid_amount,
            notes=args.notes,
            items=po_items,
        ),
    )
    return {"purchase": {"id": po.id, "purchase_no": po.purchase_no, "grand_total": po.grand_total, "due_amount": po.due_amount}}


async def _h_delete_purchase(db: AsyncSession, ctx: McpExecutionContext, args: DeletePurchaseArgs) -> Dict[str, Any]:
    await purchase_service.delete_purchase(db, args.purchase_id)
    return {"deleted": True, "id": args.purchase_id}


# --- Sale & Product Returns ---
async def _h_list_sale_returns(db: AsyncSession, ctx: McpExecutionContext, args: ListReturnsArgs) -> Dict[str, Any]:
    skip = (args.page - 1) * args.size
    items, total = await sale_return_service.get_sale_returns_paginated(
        db, skip=skip, limit=args.size, search=args.search, customer_id=args.party_id, start_date=args.start_date, end_date=args.end_date
    )
    return {"total": total, "page": args.page, "size": args.size, "items": [{"id": r.id, "return_no": r.return_no, "customer_id": r.customer_id, "grand_total": r.grand_total, "refund_amount": r.refund_amount, "return_date": r.return_date.isoformat()} for r in items]}


async def _h_create_sale_return(db: AsyncSession, ctx: McpExecutionContext, args: CreateSaleReturnArgs) -> Dict[str, Any]:
    cust = await resolve_customer(db, args.customer)
    ret_items = []
    for it in args.items:
        prod = await resolve_product(db, it.product, allow_farm=False)
        ret_items.append(SaleReturnItemCreate(product_id=prod.id, quantity=it.quantity, unit_price=it.unit_price, total_price=it.total_price))
    ret_dt = args.return_date
    if ret_dt is None:
        _, ret_dt = await resolve_business_datetime(db)
    sr = await sale_return_service.create_sale_return(
        db, ctx.user_id, SaleReturnCreate(customer_id=cust.id, sale_id=args.sale_id, return_date=ret_dt, refund_amount=args.refund_amount, reason=args.reason, items=ret_items)
    )
    return {"sale_return": {"id": sr.id, "return_no": sr.return_no, "grand_total": sr.grand_total, "refund_amount": sr.refund_amount}}


async def _h_update_sale_return(db: AsyncSession, ctx: McpExecutionContext, args: UpdateSaleReturnArgs) -> Dict[str, Any]:
    ret_items = None
    if args.items is not None:
        ret_items = []
        for it in args.items:
            prod = await resolve_product(db, it.product, allow_farm=False)
            ret_items.append(SaleReturnItemCreate(product_id=prod.id, quantity=it.quantity, unit_price=it.unit_price, total_price=it.total_price))
    sr = await sale_return_service.update_sale_return(db, ctx.user_id, args.return_id, SaleReturnUpdate(refund_amount=args.refund_amount, reason=args.reason, items=ret_items))
    return {"sale_return": {"id": sr.id, "return_no": sr.return_no, "grand_total": sr.grand_total, "refund_amount": sr.refund_amount}}


async def _h_delete_sale_return(db: AsyncSession, ctx: McpExecutionContext, args: DeleteReturnArgs) -> Dict[str, Any]:
    await sale_return_service.delete_sale_return(db, ctx.user_id, args.return_id)
    return {"deleted": True, "id": args.return_id}


async def _h_list_product_returns(db: AsyncSession, ctx: McpExecutionContext, args: ListReturnsArgs) -> Dict[str, Any]:
    skip = (args.page - 1) * args.size
    items, total = await product_return_service.get_product_returns_paginated(
        db, skip=skip, limit=args.size, search=args.search, supplier_id=args.party_id, start_date=args.start_date, end_date=args.end_date
    )
    return {"total": total, "page": args.page, "size": args.size, "items": [{"id": r.id, "return_no": r.return_no, "supplier_id": r.supplier_id, "grand_total": r.grand_total, "refund_received": r.refund_received, "return_date": r.return_date.isoformat()} for r in items]}


async def _h_create_product_return(db: AsyncSession, ctx: McpExecutionContext, args: CreateProductReturnArgs) -> Dict[str, Any]:
    sup = await resolve_supplier(db, args.supplier)
    ret_items = []
    for it in args.items:
        prod = await resolve_product(db, it.product, allow_farm=False)
        ret_items.append(ProductReturnItemCreate(product_id=prod.id, quantity=it.quantity, unit_price=it.unit_price, notes=it.notes))
    ret_dt = args.return_date
    if ret_dt is None:
        _, ret_dt = await resolve_business_datetime(db)
    pr = await product_return_service.create_product_return(
        db, ctx.user_id, ProductReturnCreate(supplier_id=sup.id, purchase_id=args.purchase_id, return_date=ret_dt, refund_received=args.refund_received, reason=args.reason, items=ret_items)
    )
    return {"product_return": {"id": pr.id, "return_no": pr.return_no, "grand_total": pr.grand_total, "refund_received": pr.refund_received}}


async def _h_update_product_return(db: AsyncSession, ctx: McpExecutionContext, args: UpdateProductReturnArgs) -> Dict[str, Any]:
    ret_items = None
    if args.items is not None:
        ret_items = []
        for it in args.items:
            prod = await resolve_product(db, it.product, allow_farm=False)
            ret_items.append(ProductReturnItemCreate(product_id=prod.id, quantity=it.quantity, unit_price=it.unit_price, notes=it.notes))
    pr = await product_return_service.update_product_return(db, ctx.user_id, args.return_id, ProductReturnUpdate(refund_received=args.refund_received, reason=args.reason, items=ret_items))
    return {"product_return": {"id": pr.id, "return_no": pr.return_no, "grand_total": pr.grand_total, "refund_received": pr.refund_received}}


async def _h_delete_product_return(db: AsyncSession, ctx: McpExecutionContext, args: DeleteReturnArgs) -> Dict[str, Any]:
    await product_return_service.delete_product_return(db, ctx.user_id, args.return_id)
    return {"deleted": True, "id": args.return_id}


# --- Farm ---
async def _h_list_farms(db: AsyncSession, ctx: McpExecutionContext, args: ListFarmsArgs) -> Dict[str, Any]:
    farms = await farm_service.get_all_farms_with_balances(db, status=args.status)
    return {"items": _dump(farms)}


async def _h_create_farm(db: AsyncSession, ctx: McpExecutionContext, args: CreateFarmArgs) -> Dict[str, Any]:
    f = await farm_service.create_farm(db, FarmCreate(**args.model_dump()))
    return {"farm": {"id": f.id, "name": f.name, "code": f.code, "previous_tray": f.previous_tray}}


async def _h_update_farm(db: AsyncSession, ctx: McpExecutionContext, args: UpdateFarmArgs) -> Dict[str, Any]:
    f = await resolve_farm(db, args.farm, require_active=False)
    upd = args.model_dump(exclude={"farm"}, exclude_unset=True)
    updated = await farm_service.update_farm(db, f.id, FarmUpdate(**upd))
    return {"farm": {"id": updated.id, "name": updated.name, "code": updated.code, "previous_tray": updated.previous_tray, "status": updated.status}}


async def _h_delete_farm(db: AsyncSession, ctx: McpExecutionContext, args: DeleteFarmArgs) -> Dict[str, Any]:
    await farm_service.delete_farm(db, args.farm_id)
    return {"deleted": True, "id": args.farm_id}


async def _h_list_farm_productions(db: AsyncSession, ctx: McpExecutionContext, args: ListFarmRecordsArgs) -> Dict[str, Any]:
    farm_id = (await resolve_farm(db, args.farm, require_active=False)).id if args.farm else None
    skip = (args.page - 1) * args.size
    items, total = await farm_service.get_productions(
        db, farm_id=farm_id, start_date=args.start_date, end_date=args.end_date, search=args.search, skip=skip, limit=args.size
    )
    return {"total": total, "page": args.page, "size": args.size, "items": _dump(items)}


async def _h_create_farm_production(db: AsyncSession, ctx: McpExecutionContext, args: CreateFarmProductionArgs) -> Dict[str, Any]:
    f = await resolve_farm(db, args.farm)
    p = await farm_service.create_production(
        db, FarmProductionCreate(farm_id=f.id, production_date=args.production_date, tray_quantity=args.tray_quantity, notes=args.notes)
    )
    return {"production": _dump(p)}


async def _h_update_farm_production(db: AsyncSession, ctx: McpExecutionContext, args: UpdateFarmProductionArgs) -> Dict[str, Any]:
    upd = args.model_dump(exclude={"production_id"}, exclude_unset=True)
    p = await farm_service.update_production(db, args.production_id, FarmProductionUpdate(**upd))
    return {"production": _dump(p)}


async def _h_delete_farm_production(db: AsyncSession, ctx: McpExecutionContext, args: DeleteFarmRecordArgs) -> Dict[str, Any]:
    await farm_service.delete_production(db, args.record_id)
    return {"deleted": True, "id": args.record_id}


async def _h_list_farm_deliveries(db: AsyncSession, ctx: McpExecutionContext, args: ListFarmRecordsArgs) -> Dict[str, Any]:
    farm_id = (await resolve_farm(db, args.farm, require_active=False)).id if args.farm else None
    skip = (args.page - 1) * args.size
    items, total = await farm_service.get_deliveries(
        db, farm_id=farm_id, start_date=args.start_date, end_date=args.end_date, search=args.search, skip=skip, limit=args.size
    )
    return {"total": total, "page": args.page, "size": args.size, "items": _dump(items)}


async def _h_create_farm_delivery(db: AsyncSession, ctx: McpExecutionContext, args: CreateFarmDeliveryArgs) -> Dict[str, Any]:
    f = await resolve_farm(db, args.farm)
    if args.entries:
        batch = FarmDeliveryBatchCreate(
            farm_id=f.id,
            delivery_date=args.delivery_date,
            entries=[DeliveryEntryItem(destination=e.destination, tray_quantity=e.tray_quantity, notes=e.notes) for e in args.entries],
        )
        res = await farm_service.create_deliveries_batch(db, batch)
        return {"deliveries": _dump(res)}
    if not args.destination or args.tray_quantity is None:
        raise EntityResolutionError(kind="invalid", entity_type="farm_delivery", query="", message="Provide either entries[] or both destination and tray_quantity.")
    d = await farm_service.create_delivery(
        db, FarmDeliveryCreate(farm_id=f.id, delivery_date=args.delivery_date, destination=args.destination, tray_quantity=args.tray_quantity, notes=args.notes)
    )
    return {"delivery": _dump(d)}


async def _h_update_farm_delivery(db: AsyncSession, ctx: McpExecutionContext, args: UpdateFarmDeliveryArgs) -> Dict[str, Any]:
    upd = args.model_dump(exclude={"delivery_id"}, exclude_unset=True)
    d = await farm_service.update_delivery(db, args.delivery_id, FarmDeliveryUpdate(**upd))
    return {"delivery": _dump(d)}


async def _h_delete_farm_delivery(db: AsyncSession, ctx: McpExecutionContext, args: DeleteFarmRecordArgs) -> Dict[str, Any]:
    await farm_service.delete_delivery(db, args.record_id)
    return {"deleted": True, "id": args.record_id}


async def _h_get_farm_report(db: AsyncSession, ctx: McpExecutionContext, args: GetFarmReportArgs) -> Dict[str, Any]:
    farm_id = (await resolve_farm(db, args.farm, require_active=False)).id if args.farm else None
    rep = await farm_service.get_farm_report(db, farm_id=farm_id, start_date=args.start_date, end_date=args.end_date)
    return _dump(rep)


# --- Reports & Dashboard ---
async def _h_get_dashboard_overview(db: AsyncSession, ctx: McpExecutionContext, args: DashboardOverviewArgs) -> Dict[str, Any]:
    is_filtered = args.start_date is not None or args.end_date is not None
    req = "dashboard.filtered.view" if is_filtered else "dashboard.view"
    if req not in ctx.permissions:
        raise HTTPException(status_code=403, detail=f"API key lacks {req} permission.")
    summary = await dashboard_service.get_dashboard_summary(db, start_date=args.start_date, end_date=args.end_date)
    return _dump(summary)


async def _h_get_daily_cash_report(db: AsyncSession, ctx: McpExecutionContext, args: DailyCashReportArgs) -> Dict[str, Any]:
    rep = await report_service.get_daily_cash_report(db=db, target_date_str=args.target_date, start_date_str=args.start_date, end_date_str=args.end_date)
    return _dump(rep)


async def _h_get_daily_stock_report(db: AsyncSession, ctx: McpExecutionContext, args: DailyStockReportArgs) -> Dict[str, Any]:
    prod = await resolve_product(db, args.product, require_active=False, allow_farm=False)
    rep = await report_service.get_daily_stock_report(db=db, product_id=prod.id, target_date_str=args.target_date)
    return _dump(rep)


async def _h_get_sales_report(db: AsyncSession, ctx: McpExecutionContext, args: DateRangeReportArgs) -> Dict[str, Any]:
    bs = await setting_service.get_business_settings(db)
    s_dt, e_dt = normalize_date_range(args.start_date, args.end_date, tz_str=bs.timezone or "UTC", default_to_today=False)
    return await sale_service.get_sale_reports(db, search=args.search, start_date=s_dt, end_date=e_dt)


async def _h_get_expense_report(db: AsyncSession, ctx: McpExecutionContext, args: DateRangeReportArgs) -> Dict[str, Any]:
    rep = await expense_service.get_report_summary(db, start_date=args.start_date, end_date=args.end_date)
    return _dump(rep)


async def _h_get_collection_report(db: AsyncSession, ctx: McpExecutionContext, args: DateRangeReportArgs) -> Dict[str, Any]:
    return await customer_collection_service.get_collection_reports(
        db, preset_range=args.preset_range, start_date=args.start_date, end_date=args.end_date, search=args.search
    )


async def _h_get_cash_out_report(db: AsyncSession, ctx: McpExecutionContext, args: CashOutReportArgs) -> Dict[str, Any]:
    rep = await report_service.get_cash_out_report(
        db=db, start_date_str=args.start_date, end_date_str=args.end_date, search=args.search,
        reason=args.reason, page=args.page, page_size=args.page_size,
    )
    return _dump(rep)


# ==============================================================================
# TOOL REGISTRY
# ==============================================================================

MCP_TOOLS: List[McpToolDefinition] = [
    # Daily Batch & Cash-in-Hand Reconciliation
    McpToolDefinition(
        name="reconcile_daily_cash",
        description="DRY-RUN (no database writes): Resolve customer/product/expense references, calculate product cash vs due units, simulate customer dues, and compare projected Cash in Hand against counted physical_cash_in_hand.",
        required_permissions=["accounts.cash_book.view", "cash_report.view"],
        args_model=ReconcileDailyCashArgs,
        handler=_h_reconcile_daily_cash,
        read_only=True,
        idempotent=True,
    ),
    McpToolDefinition(
        name="commit_daily_batch",
        description="ATOMIC 1-SHOT COMMIT: Commit validated Sales, Collections, Expenses, and Cash Outs together in one database transaction with mandatory idempotency_key. Always call reconcile_daily_cash first and confirm with the user.",
        required_permissions=["sales.create", "collection.create", "expense.create", "accounts.cash_out.create"],
        args_model=CommitDailyBatchArgs,
        handler=_h_commit_daily_batch,
        read_only=False,
        idempotent=True,
    ),

    # Customers
    McpToolDefinition("search_customers", "Search customers by name, phone, customer_code, or physical_page_number.", ["customer.view", "customer.due.view"], SearchCustomersArgs, _h_search_customers, read_only=True, idempotent=True),
    McpToolDefinition("get_customer_ledger", "Get customer ledger statement and transaction history (accepts name, physical_page_number, code, or ID).", ["customer.view"], GetCustomerLedgerArgs, _h_get_customer_ledger, read_only=True, idempotent=True),
    McpToolDefinition("get_customer_dues_summary", "Get count of customers with due and total due amount.", ["customer.due.view"], EmptyArgs, _h_get_customer_dues_summary, read_only=True, idempotent=True),
    McpToolDefinition("create_customer", "Create a new customer profile.", ["customer.create"], CreateCustomerArgs, _h_create_customer, read_only=False),
    McpToolDefinition("update_customer", "Update customer details or physical ledger page number.", ["customer.edit", "customer.physical_page.manage"], UpdateCustomerArgs, _h_update_customer, read_only=False),
    McpToolDefinition("delete_customer", "Soft-delete an unused customer profile.", ["customer.delete"], DeleteCustomerArgs, _h_delete_customer, read_only=False, destructive=True),

    # Products
    McpToolDefinition("search_products", "Search products by name, code, barcode, category, and check current stock & price.", ["product.view"], SearchProductsArgs, _h_search_products, read_only=True, idempotent=True),
    McpToolDefinition("create_product", "Create a new product catalog item.", ["product.create"], CreateProductArgs, _h_create_product, read_only=False),
    McpToolDefinition("update_product", "Update product details and selling price.", ["product.edit"], UpdateProductArgs, _h_update_product, read_only=False),
    McpToolDefinition("delete_product", "Soft-delete an unused product.", ["product.delete"], DeleteProductArgs, _h_delete_product, read_only=False, destructive=True),

    # Sales
    McpToolDefinition("list_sales", "List sales invoices with search, date range, payment status, and customer filters.", ["sales.view"], ListSalesArgs, _h_list_sales, read_only=True, idempotent=True),
    McpToolDefinition("create_sale", "Create a single sales invoice (resolves customer by name/page/code and products by name/code).", ["sales.create"], CreateSaleArgs, _h_create_sale, read_only=False, idempotent=True),
    McpToolDefinition("update_sale", "Update an existing sales invoice and recalculate stock/balance.", ["sales.edit"], UpdateSaleArgs, _h_update_sale, read_only=False),
    McpToolDefinition("delete_sale", "Delete a sales invoice and restore stock/balance.", ["sales.delete"], DeleteSaleArgs, _h_delete_sale, read_only=False, destructive=True),

    # Collections
    McpToolDefinition("list_collections", "List customer due collection vouchers.", ["collection.view"], ListCollectionsArgs, _h_list_collections, read_only=True, idempotent=True),
    McpToolDefinition("create_collection", "Record a customer due collection payment.", ["collection.create"], CreateCollectionArgs, _h_create_collection, read_only=False, idempotent=True),
    McpToolDefinition("update_collection", "Update an existing customer collection voucher.", ["collection.edit"], UpdateCollectionArgs, _h_update_collection, read_only=False),
    McpToolDefinition("delete_collection", "Delete a customer collection voucher and restore due.", ["collection.delete"], DeleteCollectionArgs, _h_delete_collection, read_only=False, destructive=True),

    # Expenses
    McpToolDefinition("list_expense_categories", "List expense categories.", ["expense.category.view", "expense.view", "expense.create"], ListExpenseCategoriesArgs, _h_list_expense_categories, read_only=True, idempotent=True),
    McpToolDefinition("create_expense_category", "Create a new expense category.", ["expense.category.create"], CreateExpenseCategoryArgs, _h_create_expense_category, read_only=False),
    McpToolDefinition("list_expenses", "List expense vouchers with filters.", ["expense.view"], ListExpensesArgs, _h_list_expenses, read_only=True, idempotent=True),
    McpToolDefinition("create_expense", "Record a new expense voucher.", ["expense.create"], CreateExpenseArgs, _h_create_expense, read_only=False, idempotent=True),
    McpToolDefinition("update_expense", "Update an existing expense voucher.", ["expense.edit"], UpdateExpenseArgs, _h_update_expense, read_only=False),
    McpToolDefinition("delete_expense", "Delete an expense voucher.", ["expense.delete"], DeleteExpenseArgs, _h_delete_expense, read_only=False, destructive=True),

    # Cash Book & Cash Out
    McpToolDefinition("get_cash_book", "Get authoritative daily Cash Book statement with cash_in_hand and stock_summary.", ["accounts.cash_book.view", "reports.view"], GetCashBookArgs, _h_get_cash_book, read_only=True, idempotent=True),
    McpToolDefinition("list_cash_outs", "List non-expense physical cash-out withdrawals.", ["cash_out.view"], ListCashOutsArgs, _h_list_cash_outs, read_only=True, idempotent=True),
    McpToolDefinition("create_cash_out", "Record a non-expense physical cash-out withdrawal.", ["accounts.cash_out.create"], CreateCashOutArgs, _h_create_cash_out, read_only=False, idempotent=True),
    McpToolDefinition("update_cash_out", "Update an existing cash-out voucher.", ["cash_out.edit"], UpdateCashOutArgs, _h_update_cash_out, read_only=False),
    McpToolDefinition("delete_cash_out", "Delete a cash-out voucher.", ["cash_out.delete"], DeleteCashOutArgs, _h_delete_cash_out, read_only=False, destructive=True),

    # Suppliers & Payments
    McpToolDefinition("search_suppliers", "Search suppliers by name, company, phone, or supplier_code.", ["supplier.view"], SearchSuppliersArgs, _h_search_suppliers, read_only=True, idempotent=True),
    McpToolDefinition("get_supplier_ledger", "Get supplier ledger statement and transactions.", ["supplier.view"], GetSupplierLedgerArgs, _h_get_supplier_ledger, read_only=True, idempotent=True),
    McpToolDefinition("create_supplier", "Create a new supplier profile.", ["supplier.create"], CreateSupplierArgs, _h_create_supplier, read_only=False),
    McpToolDefinition("update_supplier", "Update supplier profile.", ["supplier.edit"], UpdateSupplierArgs, _h_update_supplier, read_only=False),
    McpToolDefinition("delete_supplier", "Delete an unused supplier profile.", ["supplier.delete"], DeleteSupplierArgs, _h_delete_supplier, read_only=False, destructive=True),
    McpToolDefinition("list_supplier_payments", "List supplier payment vouchers.", ["supplier_payment.view"], ListSupplierPaymentsArgs, _h_list_supplier_payments, read_only=True, idempotent=True),
    McpToolDefinition("create_supplier_payment", "Record a supplier payment voucher.", ["supplier_payment.create"], CreateSupplierPaymentArgs, _h_create_supplier_payment, read_only=False, idempotent=True),
    McpToolDefinition("update_supplier_payment", "Update a supplier payment voucher.", ["supplier_payment.edit"], UpdateSupplierPaymentArgs, _h_update_supplier_payment, read_only=False),
    McpToolDefinition("delete_supplier_payment", "Delete a supplier payment voucher.", ["supplier_payment.delete"], DeleteSupplierPaymentArgs, _h_delete_supplier_payment, read_only=False, destructive=True),

    # Purchases
    McpToolDefinition("list_purchases", "List purchase orders.", ["purchase.view"], ListPurchasesArgs, _h_list_purchases, read_only=True, idempotent=True),
    McpToolDefinition("create_purchase", "Create a purchase order (increases stock and supplier due).", ["purchase.create"], CreatePurchaseArgs, _h_create_purchase, read_only=False, idempotent=True),
    McpToolDefinition("update_purchase", "Update an existing purchase order.", ["purchase.edit"], UpdatePurchaseArgs, _h_update_purchase, read_only=False),
    McpToolDefinition("delete_purchase", "Delete a purchase order.", ["purchase.delete"], DeletePurchaseArgs, _h_delete_purchase, read_only=False, destructive=True),

    # Sale & Product Returns
    McpToolDefinition("list_sale_returns", "List customer sale returns.", ["sale_return.view"], ListReturnsArgs, _h_list_sale_returns, read_only=True, idempotent=True),
    McpToolDefinition("create_sale_return", "Create a customer sale return voucher.", ["sale_return.create"], CreateSaleReturnArgs, _h_create_sale_return, read_only=False),
    McpToolDefinition("update_sale_return", "Update an existing sale return voucher.", ["sale_return.edit"], UpdateSaleReturnArgs, _h_update_sale_return, read_only=False),
    McpToolDefinition("delete_sale_return", "Delete a sale return voucher.", ["sale_return.delete"], DeleteReturnArgs, _h_delete_sale_return, read_only=False, destructive=True),
    McpToolDefinition("list_product_returns", "List supplier product returns.", ["product_return.view"], ListReturnsArgs, _h_list_product_returns, read_only=True, idempotent=True),
    McpToolDefinition("create_product_return", "Create a supplier product return voucher.", ["product_return.create"], CreateProductReturnArgs, _h_create_product_return, read_only=False),
    McpToolDefinition("update_product_return", "Update an existing supplier product return voucher.", ["product_return.edit"], UpdateProductReturnArgs, _h_update_product_return, read_only=False),
    McpToolDefinition("delete_product_return", "Delete a supplier product return voucher.", ["product_return.delete"], DeleteReturnArgs, _h_delete_product_return, read_only=False, destructive=True),

    # Farm Operations
    McpToolDefinition("list_farms", "List farms with current tray balances.", ["farm.view"], ListFarmsArgs, _h_list_farms, read_only=True, idempotent=True),
    McpToolDefinition("create_farm", "Create a new farm location.", ["farm.create"], CreateFarmArgs, _h_create_farm, read_only=False),
    McpToolDefinition("update_farm", "Update farm details or opening tray balance.", ["farm.edit"], UpdateFarmArgs, _h_update_farm, read_only=False),
    McpToolDefinition("delete_farm", "Delete a farm location.", ["farm.delete"], DeleteFarmArgs, _h_delete_farm, read_only=False, destructive=True),
    McpToolDefinition("list_farm_productions", "List farm production records.", ["farm.production.view"], ListFarmRecordsArgs, _h_list_farm_productions, read_only=True, idempotent=True),
    McpToolDefinition("create_farm_production", "Record daily farm egg production in trays.", ["farm.production.create"], CreateFarmProductionArgs, _h_create_farm_production, read_only=False),
    McpToolDefinition("update_farm_production", "Update a farm production record.", ["farm.production.edit"], UpdateFarmProductionArgs, _h_update_farm_production, read_only=False),
    McpToolDefinition("delete_farm_production", "Delete a farm production record.", ["farm.production.delete"], DeleteFarmRecordArgs, _h_delete_farm_production, read_only=False, destructive=True),
    McpToolDefinition("list_farm_deliveries", "List farm delivery dispatches.", ["farm.delivery.view"], ListFarmRecordsArgs, _h_list_farm_deliveries, read_only=True, idempotent=True),
    McpToolDefinition("create_farm_delivery", "Record single or multi-destination farm tray deliveries.", ["farm.delivery.create"], CreateFarmDeliveryArgs, _h_create_farm_delivery, read_only=False),
    McpToolDefinition("update_farm_delivery", "Update a farm delivery dispatch.", ["farm.delivery.edit"], UpdateFarmDeliveryArgs, _h_update_farm_delivery, read_only=False),
    McpToolDefinition("delete_farm_delivery", "Delete a farm delivery dispatch.", ["farm.delivery.delete"], DeleteFarmRecordArgs, _h_delete_farm_delivery, read_only=False, destructive=True),
    McpToolDefinition("get_farm_report", "Get farm production and delivery summary report.", ["farm.report"], GetFarmReportArgs, _h_get_farm_report, read_only=True, idempotent=True),

    # Reports & Dashboard
    McpToolDefinition("get_dashboard_overview", "Get overall business KPIs (filtered dates require dashboard.filtered.view).", ["dashboard.view", "dashboard.filtered.view"], DashboardOverviewArgs, _h_get_dashboard_overview, read_only=True, idempotent=True),
    McpToolDefinition("get_daily_cash_report", "Get daily cash inflow, outflow, and net remaining cash report.", ["cash_report.view"], DailyCashReportArgs, _h_get_daily_cash_report, read_only=True, idempotent=True),
    McpToolDefinition("get_daily_stock_report", "Get daily stock balance with cash vs due units breakdown for a product.", ["stock_report.view"], DailyStockReportArgs, _h_get_daily_stock_report, read_only=True, idempotent=True),
    McpToolDefinition("get_sales_report", "Get aggregated sales metrics report.", ["reports.view", "sales.report.view"], DateRangeReportArgs, _h_get_sales_report, read_only=True, idempotent=True),
    McpToolDefinition("get_expense_report", "Get expense summary report.", ["expense.report.view"], DateRangeReportArgs, _h_get_expense_report, read_only=True, idempotent=True),
    McpToolDefinition("get_collection_report", "Get collection summary report.", ["reports.view", "collection.report"], DateRangeReportArgs, _h_get_collection_report, read_only=True, idempotent=True),
    McpToolDefinition("get_cash_out_report", "Get standalone cash-out summary report.", ["cash_out_report.view"], CashOutReportArgs, _h_get_cash_out_report, read_only=True, idempotent=True),
]

MCP_TOOL_MAP: Dict[str, McpToolDefinition] = {t.name: t for t in MCP_TOOLS}


def get_visible_tools(key_permissions: Set[str]) -> List[McpToolDefinition]:
    return [t for t in MCP_TOOLS if t.is_allowed(key_permissions)]


async def _write_tool_audit(
    db: AsyncSession,
    ctx: McpExecutionContext,
    tool_name: str,
    status_val: str,
    summary: str,
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    try:
        payload = {
            "key_id": ctx.api_key_id,
            "key_name": ctx.api_key_name,
            "tool": tool_name,
            "status": status_val,
            "summary": summary[:400],
        }
        if extra:
            payload.update(extra)
        db.add(
            ActivityLog(
                user_id=ctx.user_id,
                action=f"mcp.{tool_name}",
                entity_type="mcp_tool",
                entity_id=ctx.api_key_id,
                ip_address=ctx.ip_address,
                payload=json.dumps(payload, default=str),
            )
        )
        await db.commit()
    except Exception:
        await db.rollback()


async def execute_tool(
    db: AsyncSession,
    ctx: McpExecutionContext,
    tool_name: str,
    arguments: Optional[Dict[str, Any]],
) -> Tuple[Dict[str, Any], bool]:
    """
    Execute an MCP tool with dynamic RBAC check, Pydantic input validation,
    structured error formatting, and audit logging.
    Returns (result_dict, is_error).
    """
    tool = MCP_TOOL_MAP.get(tool_name)
    if not tool:
        err = {"error": "unknown_tool", "message": f"Tool '{tool_name}' does not exist."}
        await _write_tool_audit(db, ctx, tool_name, "error", err["message"])
        return err, True

    if not tool.is_allowed(ctx.permissions):
        err = {
            "error": "permission_denied",
            "message": f"API key '{ctx.api_key_name}' lacks required permission(s) for '{tool_name}': {', '.join(tool.required_permissions)}",
        }
        await _write_tool_audit(db, ctx, tool_name, "error", err["message"])
        return err, True

    try:
        parsed_args = tool.args_model.model_validate(arguments or {})
    except ValidationError as exc:
        err = {"error": "validation_error", "message": "Invalid tool arguments.", "details": exc.errors()}
        await _write_tool_audit(db, ctx, tool_name, "error", "Invalid tool arguments")
        return err, True

    try:
        result = _dump(await tool.handler(db, ctx, parsed_args))
        # commit_daily_batch already logs its own activity atomically inside its transaction
        if tool_name != "commit_daily_batch":
            await _write_tool_audit(
                db,
                ctx,
                tool_name,
                "success",
                f"Executed {tool_name}",
            )
        return result, False
    except EntityResolutionError as exc:
        await db.rollback()
        err = _dump(exc.to_dict())
        await _write_tool_audit(db, ctx, tool_name, "error", exc.message, {"resolution": err})
        return err, True
    except BatchValidationError as exc:
        await db.rollback()
        err = _dump({"error": "batch_validation_failed", "message": exc.message, **exc.details})
        await _write_tool_audit(db, ctx, tool_name, "error", exc.message)
        return err, True
    except AppException as exc:
        await db.rollback()
        err = _dump({"error": exc.code, "message": exc.message, "details": exc.details})
        await _write_tool_audit(db, ctx, tool_name, "error", exc.message)
        return err, True
    except HTTPException as exc:
        await db.rollback()
        err = _dump({"error": f"http_{exc.status_code}", "message": str(exc.detail)})
        await _write_tool_audit(db, ctx, tool_name, "error", str(exc.detail))
        return err, True
    except Exception as exc:
        await db.rollback()
        err = _dump({"error": "internal_error", "message": str(exc)})
        await _write_tool_audit(db, ctx, tool_name, "error", str(exc))
        return err, True
