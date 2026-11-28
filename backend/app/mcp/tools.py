import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple, Type

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.datetime_utils import normalize_date_range
from app.exceptions.custom import AppException, BadRequestException
from app.mcp.batch_service import (
    BatchValidationError,
    commit_daily_batch,
    preview_and_reconcile_daily_batch,
    resolve_business_datetime,
    run_with_idempotency,
)
from app.mcp.helpers import (
    compact_json_schema,
    format_clean_amount,
    get_business_timezone,
    normalize_bengali_text,
    normalize_payment_method,
    parse_flexible_date,
    resolve_date_bounds_utc,
    resolve_tx_datetime,
    strip_bengali_diacritics_for_fuzzy,
)
from app.mcp.resolver import (
    EntityResolutionError,
    resolve_cash_sale_customer,
    resolve_customer,
    resolve_expense_category,
    resolve_farm,
    resolve_product,
    resolve_supplier,
)
from app.models.activity_log import ActivityLog
from app.models.cash_out import CashOut
from app.models.customer import Customer
from app.models.customer_collection import CustomerCollection
from app.models.expense import Expense, ExpenseCategory
from app.models.mcp_api_key import McpApiKey
from app.models.product import Product
from app.models.sale import Sale, SaleItem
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
    tool_mode: str = "full"

    def __post_init__(self) -> None:
        if not self.api_key_id and self.api_key is not None:
            self.api_key_id = self.api_key.id
        if not self.api_key_name and self.api_key is not None:
            self.api_key_name = self.api_key.name
        if not self.user_id and self.user is not None:
            self.user_id = self.user.id
        if not self.actor_name and self.user is not None:
            self.actor_name = self.user.full_name
        if self.api_key is not None and not self.tool_mode:
            self.tool_mode = getattr(self.api_key, "tool_mode", "full") or "full"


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
    slm_core: bool = False

    def is_allowed(self, key_perms: Set[str]) -> bool:
        if not self.required_permissions:
            return True
        if self.require_all:
            return all(p in key_perms for p in self.required_permissions)
        return any(p in key_perms for p in self.required_permissions)

    def to_mcp_schema(self, *, compact: bool = False) -> Dict[str, Any]:
        schema = self.args_model.model_json_schema()
        if compact:
            schema = compact_json_schema(schema)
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
    unit_price: Optional[float] = Field(None, ge=0, description="Per-unit rate. Omit when total_price is given so system auto-calculates rate.")
    discount: float = Field(0.0, ge=0)
    total_price: Optional[float] = Field(None, ge=0, description="Authoritative line total amount (used when customer spoke in total taka)")
    pricing_mode: Optional[str] = Field(None, description="'unit_price' or 'total_price' (auto-detected if omitted)")


class BatchSaleArgs(BaseModel):
    customer: str = Field(..., description="Customer ID, customer_code, physical_page_number (e.g. '12'), or name")
    invoice_no: Optional[str] = None
    sale_date: Optional[datetime] = None
    discount_amount: float = Field(0.0, ge=0)
    tax_amount: float = Field(0.0, ge=0)
    paid_amount: float = Field(0.0, ge=0)
    pay_full: bool = Field(False, description="If true, sets paid_amount = grand_total automatically (full cash payment)")
    notes: Optional[str] = None
    items: List[BatchSaleItemArgs] = Field(..., min_length=1)


class BatchCollectionArgs(BaseModel):
    customer: str = Field(..., description="Customer ID, customer_code, physical_page_number, or name")
    amount: float = Field(0.0, ge=0)
    discount_amount: float = Field(0.0, ge=0)
    pay_full_due: bool = Field(False, description="If true and amount is 0, automatically collects customer's full current due")
    payment_method: str = Field("cash", description="cash, bank_transfer, cheque, card, mobile_wallet (also accepts Bangla like 'নগদ', 'বিকাশ')")
    collection_date: Optional[datetime] = None
    reference_no: Optional[str] = None
    sale_id: Optional[str] = None
    notes: Optional[str] = None


class BatchExpenseArgs(BaseModel):
    category: str = Field(..., description="Expense category ID or name (e.g. 'দোকান খরচ', 'ভাড়া', 'ট্রে ভাড়া', 'Transport')")
    amount: float = Field(..., gt=0)
    expense_date: Optional[datetime] = None
    payment_method: str = Field("Cash")
    reference_no: Optional[str] = None
    description: Optional[str] = Field(None, description="Specific expense detail/reason (e.g. 'পলি কাগজ কেনা', 'খোকনের ট্রে ভাড়া')")


class BatchCashOutArgs(BaseModel):
    amount: float = Field(..., gt=0)
    reason: str = Field(..., min_length=1)
    cash_out_date: Optional[datetime] = None
    notes: Optional[str] = None


class ReconcileDailyCashArgs(BaseModel):
    target_date: Optional[str] = Field(None, description="Business date ('today', 'yesterday', or 'YYYY-MM-DD'; defaults to today)")
    physical_cash_in_hand: Optional[float] = Field(None, ge=0, description="Actual counted physical cash to verify against")
    sales: List[BatchSaleArgs] = Field(default_factory=list)
    collections: List[BatchCollectionArgs] = Field(default_factory=list)
    expenses: List[BatchExpenseArgs] = Field(default_factory=list)
    cash_outs: List[BatchCashOutArgs] = Field(default_factory=list)


class CommitDailyBatchArgs(ReconcileDailyCashArgs):
    idempotency_key: str = Field(..., min_length=4, max_length=128, description="Unique key for this batch so retries never duplicate entries")
    require_cash_match: bool = Field(False, description="If true and physical_cash_in_hand is provided, abort unless reconciliation_status == EXACT_MATCH")


# --- AI Context & Cash Sale Remainder ---
class GetBusinessContextArgs(BaseModel):
    include_stock: bool = Field(True, description="Include current stock & price on active products")


class CashSaleKnownItemArgs(BaseModel):
    product: str = Field(..., description="Product ID, code, or name (e.g. 'সাদা ডিম', 'হাঁসের ডিম')")
    quantity: float = Field(..., gt=0, description="Total day quantity for this known product")
    total_price: Optional[float] = Field(None, ge=0, description="Total amount for this product")
    unit_price: Optional[float] = Field(None, ge=0, description="Per-unit rate if total_price is omitted")


class AddCashSaleRemainderArgs(BaseModel):
    total_quantity: float = Field(..., gt=0, description="Total egg pieces sold in cash for the day")
    total_amount: Optional[float] = Field(None, ge=0, description="Total cash sales amount in currency for the day (or omit if remainder_unit_price is provided)")
    known_items: List[CashSaleKnownItemArgs] = Field(default_factory=list, description="Explicit known products (e.g. White Egg, Duck Egg) to subtract from totals")
    remainder_product: str = Field(..., description="Product receiving the remaining quantity/amount (e.g. 'লাল ডিম')")
    remainder_unit_price: Optional[float] = Field(None, ge=0, description="Optional unit price for remainder_product when total_amount is not specified")
    customer: Optional[str] = Field(None, description="Cash sale customer name/page/code (auto-resolves 'নগদ বিক্রি' if omitted)")
    date: Optional[str] = Field(None, description="Business date: 'today', 'yesterday', or 'YYYY-MM-DD' (defaults to today)")
    subtract_existing_today: bool = Field(True, description="Subtract cash sales already entered on that date for this customer so only the new delta is added")
    dry_run: bool = Field(False, description="If true, return breakdown without saving to DB")
    notes: Optional[str] = None
    idempotency_key: Optional[str] = Field(None, max_length=128)


class GetCustomerSnapshotArgs(BaseModel):
    customer: str = Field(..., description="Customer ID, customer_code, physical_page_number, or name")
    date: Optional[str] = Field(None, description="Target date ('today', 'yesterday', or 'YYYY-MM-DD'; defaults to today)")


class GetCollectionCashOutStatusArgs(BaseModel):
    date: Optional[str] = Field(None, description="Business date ('today', 'yesterday', or 'YYYY-MM-DD'; defaults to today)")


class GetDailySummaryArgs(BaseModel):
    date: Optional[str] = Field(None, description="Business date ('today', 'yesterday', or 'YYYY-MM-DD'; defaults to today)")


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
    customer: Optional[str] = Field(None, description="Customer ID, customer_code, physical_page_number, or name")
    customer_id: Optional[str] = None
    payment_status: Optional[str] = None
    date: Optional[str] = Field(None, description="Filter single day: 'today', 'yesterday', or 'YYYY-MM-DD'")
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    sort_by: str = Field("newest")
    page: int = Field(1, ge=1)
    size: int = Field(20, ge=1, le=100)


class CreateSaleArgs(BatchSaleArgs):
    date: Optional[str] = Field(None, description="Business date: 'today', 'yesterday', or 'YYYY-MM-DD' (defaults to today)")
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
    customer: Optional[str] = Field(None, description="Customer ID, customer_code, physical_page_number, or name")
    customer_id: Optional[str] = None
    payment_method: Optional[str] = None
    date: Optional[str] = Field(None, description="Filter single day: 'today', 'yesterday', or 'YYYY-MM-DD'")
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    page: int = Field(1, ge=1)
    size: int = Field(20, ge=1, le=100)


class CreateCollectionArgs(BatchCollectionArgs):
    date: Optional[str] = Field(None, description="Business date: 'today', 'yesterday', or 'YYYY-MM-DD' (defaults to today)")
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
    category: Optional[str] = Field(None, description="Expense category ID or name")
    category_id: Optional[str] = None
    payment_method: Optional[str] = None
    date: Optional[str] = Field(None, description="Filter single day: 'today', 'yesterday', or 'YYYY-MM-DD'")
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    page: int = Field(1, ge=1)
    size: int = Field(50, ge=1, le=100)


class CreateExpenseArgs(BatchExpenseArgs):
    date: Optional[str] = Field(None, description="Business date: 'today', 'yesterday', or 'YYYY-MM-DD' (defaults to today)")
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
    date: Optional[str] = Field(None, description="Alias for target_date: 'today', 'yesterday', or 'YYYY-MM-DD'")
    target_date: Optional[str] = Field(None, description="'today', 'yesterday', or 'YYYY-MM-DD' (defaults to today)")
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None


class ListCashOutsArgs(BaseModel):
    search: Optional[str] = None
    date: Optional[str] = Field(None, description="Filter single day: 'today', 'yesterday', or 'YYYY-MM-DD'")
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    page: int = Field(1, ge=1)
    size: int = Field(50, ge=1, le=100)


class CreateCashOutArgs(BaseModel):
    amount: Optional[float] = Field(None, gt=0, description="Cash out amount. Optional when customer is passed (auto-uses remaining collected cash on that date)")
    reason: Optional[str] = Field(None, description="Cash out reason. Auto-generated in Bengali when source_type/customer is provided.")
    source_type: Optional[str] = Field(None, description="'customer_collection', 'cash_sale', or 'other'")
    customer: Optional[str] = Field(None, description="Customer name/page/code when source_type is 'customer_collection'")
    date: Optional[str] = Field(None, description="Business date: 'today', 'yesterday', or 'YYYY-MM-DD' (defaults to today)")
    cash_out_date: Optional[datetime] = None
    notes: Optional[str] = None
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
    supplier: Optional[str] = Field(None, description="Supplier ID, supplier_code, or name")
    supplier_id: Optional[str] = None
    payment_method: Optional[str] = None
    date: Optional[str] = Field(None, description="Filter single day: 'today', 'yesterday', or 'YYYY-MM-DD'")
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
    supplier: Optional[str] = Field(None, description="Supplier ID, supplier_code, or name")
    supplier_id: Optional[str] = None
    payment_status: Optional[str] = None
    date: Optional[str] = Field(None, description="Filter single day: 'today', 'yesterday', or 'YYYY-MM-DD'")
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
    date: Optional[str] = Field(None, description="Alias for target_date: 'today', 'yesterday', or 'YYYY-MM-DD'")
    target_date: Optional[str] = Field(None, description="'today', 'yesterday', or 'YYYY-MM-DD' (defaults to today)")
    start_date: Optional[str] = None
    end_date: Optional[str] = None


class DailyStockReportArgs(BaseModel):
    product: str = Field(..., description="Product ID, product_code, barcode, or name")
    date: Optional[str] = Field(None, description="Alias for target_date: 'today', 'yesterday', or 'YYYY-MM-DD'")
    target_date: Optional[str] = Field(None, description="'today', 'yesterday', or 'YYYY-MM-DD' (defaults to today)")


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


async def _resolve_sale_line_items(
    db: AsyncSession,
    raw_items: List[BatchSaleItemArgs],
) -> Tuple[List[SaleItemCreate], Decimal, List[Dict[str, Any]]]:
    """
    Resolve products and pricing modes for sale line items.
    When total_price is given without unit_price, sets pricing_mode='total_price' and unit_price=0.0
    so SaleService computes the authoritative per-unit rate automatically.
    """
    resolved_items: List[SaleItemCreate] = []
    subtotal_dec = Decimal("0.00")
    item_summaries: List[Dict[str, Any]] = []

    for it in raw_items:
        prod = await resolve_product(db, it.product, allow_farm=False)
        qty_dec = Decimal(str(it.quantity))
        disc_dec = Decimal(str(it.discount or 0.0))

        if it.total_price is not None and it.unit_price is None:
            mode = "total_price"
            price = 0.0
            line_total_dec = max(Decimal("0.00"), Decimal(str(it.total_price)))
        elif it.unit_price is None:
            mode = it.pricing_mode or "unit_price"
            price = float(prod.selling_price or 0.0)
            line_total_dec = max(Decimal("0.00"), (qty_dec * Decimal(str(price))) - disc_dec)
        else:
            mode = it.pricing_mode or "unit_price"
            price = float(it.unit_price)
            if mode == "total_price" and it.total_price is not None:
                line_total_dec = max(Decimal("0.00"), Decimal(str(it.total_price)))
            else:
                line_total_dec = max(Decimal("0.00"), (qty_dec * Decimal(str(price))) - disc_dec)

        subtotal_dec += line_total_dec
        resolved_items.append(
            SaleItemCreate(
                product_id=prod.id,
                quantity=it.quantity,
                unit_price=price,
                discount=it.discount,
                total_price=it.total_price,
                pricing_mode=mode,
            )
        )
        item_summaries.append({
            "product_id": prod.id,
            "product_name": prod.name,
            "quantity": it.quantity,
            "pricing_mode": mode,
            "line_total": float(line_total_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        })

    return resolved_items, subtotal_dec, item_summaries


async def _h_get_business_context(
    db: AsyncSession, ctx: McpExecutionContext, args: GetBusinessContextArgs
) -> Dict[str, Any]:
    _, tz = await get_business_timezone(db)
    today_d = datetime.now(tz).date()
    yesterday_d = today_d - timedelta(days=1)

    currency_symbol = "৳"
    cb_summary = None
    if "accounts.cash_book.view" in ctx.permissions or "reports.view" in ctx.permissions:
        cb_summary = await cash_book_service.get_cash_book(db, target_date=today_d.strftime("%Y-%m-%d"))
        currency_symbol = cb_summary.currency_symbol or currency_symbol
    else:
        from app.models.currency import Currency
        settings = await setting_service.get_business_settings(db)
        if settings.default_currency_id:
            curr = (await db.execute(select(Currency).where(Currency.id == settings.default_currency_id))).scalar_one_or_none()
            if curr:
                currency_symbol = curr.symbol

    out: Dict[str, Any] = {
        "today_date": today_d.strftime("%Y-%m-%d"),
        "yesterday_date": yesterday_d.strftime("%Y-%m-%d"),
        "timezone": str(tz),
        "currency_symbol": currency_symbol,
    }

    if "product.view" in ctx.permissions:
        prods = (
            await db.execute(
                select(Product)
                .where(Product.status == "active", Product.product_type != "FARM")
                .order_by(Product.name.asc())
            )
        ).scalars().all()
        out["products"] = [
            {
                "id": p.id,
                "name": p.name,
                "product_code": p.product_code,
                "unit": p.unit,
                **({"selling_price": float(p.selling_price or 0.0), "current_stock": float(p.current_stock or 0.0)} if args.include_stock else {}),
            }
            for p in prods
        ]

    if any(p in ctx.permissions for p in ("expense.category.view", "expense.view", "expense.create")):
        await expense_service.ensure_default_categories(db)
        cats = (
            await db.execute(
                select(ExpenseCategory)
                .where(ExpenseCategory.status == "active")
                .order_by(ExpenseCategory.name.asc())
            )
        ).scalars().all()
        out["expense_categories"] = [
            {"id": c.id, "name": c.name, "description": c.description}
            for c in cats
        ]

    if "customer.view" in ctx.permissions or "customer.due.view" in ctx.permissions:
        try:
            cash_cust = await resolve_cash_sale_customer(db)
            out["cash_sale_customer"] = {
                "id": cash_cust.id,
                "name": cash_cust.name,
                "customer_code": cash_cust.customer_code,
                "physical_page_number": cash_cust.physical_page_number,
            }
        except EntityResolutionError:
            out["cash_sale_customer"] = None

    if cb_summary is not None:
        out["today_cash_in_hand"] = cb_summary.cash_in_hand

    return out


async def _h_add_cash_sale_remainder(
    db: AsyncSession, ctx: McpExecutionContext, args: AddCashSaleRemainderArgs
) -> Dict[str, Any]:
    cust = await resolve_cash_sale_customer(db, args.customer)
    target_date_str, tx_dt = await resolve_tx_datetime(db, date_str=args.date)
    _, day_start_utc, day_end_utc, _ = await resolve_date_bounds_utc(db, date_str=target_date_str)

    rem_prod = await resolve_product(db, args.remainder_product, allow_farm=False)

    # Resolve and aggregate known items using Decimal precision
    known_by_pid: Dict[str, Dict[str, Any]] = {}
    known_qty_sum = Decimal("0")
    known_amt_sum = Decimal("0.00")

    for ki in args.known_items:
        prod = await resolve_product(db, ki.product, allow_farm=False)
        if prod.id == rem_prod.id:
            raise BatchValidationError(
                f"Product '{prod.name}' cannot appear in both 'known_items' and 'remainder_product'."
            )
        q_dec = Decimal(str(ki.quantity))
        if ki.total_price is not None:
            amt_dec = Decimal(str(ki.total_price)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif ki.unit_price is not None:
            amt_dec = (q_dec * Decimal(str(ki.unit_price))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        else:
            raise BatchValidationError(
                f"Known item '{prod.name}' must provide either 'total_price' or 'unit_price'."
            )

        known_qty_sum += q_dec
        known_amt_sum += amt_dec
        if prod.id not in known_by_pid:
            known_by_pid[prod.id] = {
                "product": prod,
                "qty": Decimal("0"),
                "amt": Decimal("0.00"),
            }
        known_by_pid[prod.id]["qty"] += q_dec
        known_by_pid[prod.id]["amt"] += amt_dec

    total_qty_dec = Decimal(str(args.total_quantity))
    rem_qty_dec = total_qty_dec - known_qty_sum
    if rem_qty_dec < Decimal("-1e-6"):
        raise BatchValidationError(
            f"Known items quantity ({float(known_qty_sum):g}) exceeds total_quantity ({float(total_qty_dec):g})."
        )
    if rem_qty_dec < Decimal("0"):
        rem_qty_dec = Decimal("0")

    # Compute remainder amount or ask user cleanly if missing
    if args.total_amount is not None:
        total_amt_dec = Decimal(str(args.total_amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        rem_amt_dec = (total_amt_dec - known_amt_sum).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if rem_amt_dec < Decimal("-0.01"):
            raise BatchValidationError(
                f"Known items amount ({float(known_amt_sum):.2f}) exceeds total_amount ({float(total_amt_dec):.2f})."
            )
        if rem_amt_dec < Decimal("0.00"):
            rem_amt_dec = Decimal("0.00")
    elif args.remainder_unit_price is not None:
        rem_amt_dec = (rem_qty_dec * Decimal(str(args.remainder_unit_price))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    elif rem_qty_dec <= Decimal("1e-6"):
        rem_amt_dec = Decimal("0.00")
    else:
        return {
            "needs_clarification": True,
            "missing": "total_amount_or_remainder_rate",
            "date": target_date_str,
            "customer_name": cust.name,
            "computed_remainder_product": rem_prod.name,
            "computed_remainder_quantity": float(rem_qty_dec),
            "known_items_summary": [
                {
                    "product_name": info["product"].name,
                    "quantity": float(info["qty"]),
                    "total_price": float(info["amt"]),
                }
                for info in known_by_pid.values()
            ],
            "message": (
                f"{rem_prod.name} বাকি আছে {float(rem_qty_dec):g} পিস, কিন্তু এর মোট টাকা বা প্রতি পিস দর উল্লেখ করা হয়নি। "
                "অনুগ্রহ করে মোট বিক্রির টাকা অথবা বাকি ডিমের দর জানান।"
            ),
        }

    if rem_qty_dec <= Decimal("1e-6") and rem_amt_dec > Decimal("0.01"):
        raise BatchValidationError(
            f"Remaining quantity for '{rem_prod.name}' is 0, but remaining amount is {float(rem_amt_dec):.2f}."
        )

    # Assemble target day items (ordered: known items then remainder product)
    target_items: List[Dict[str, Any]] = []
    for pid, info in known_by_pid.items():
        target_items.append({
            "product_id": pid,
            "product_name": info["product"].name,
            "unit": info["product"].unit,
            "target_qty": info["qty"],
            "target_amt": info["amt"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        })
    if rem_qty_dec > Decimal("1e-6"):
        target_items.append({
            "product_id": rem_prod.id,
            "product_name": rem_prod.name,
            "unit": rem_prod.unit,
            "target_qty": rem_qty_dec,
            "target_amt": rem_amt_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        })

    # Wrap non-dry-run execution in idempotency BEFORE checking `not delta_items` so retries after
    # a committed call replay the original invoice instead of returning `already_up_to_date`.
    async def _compute_and_maybe_commit() -> Dict[str, Any]:
        # Inspect already entered sales for this cash-sale customer on target_date
        existing_by_pid: Dict[str, Dict[str, Any]] = {}
        existing_sales = (
            await db.execute(
                select(Sale)
                .options(selectinload(Sale.items).selectinload(SaleItem.product))
                .where(
                    Sale.customer_id == cust.id,
                    Sale.sale_date >= day_start_utc,
                    Sale.sale_date <= day_end_utc,
                )
            )
        ).scalars().all()
        for s in existing_sales:
            for si in s.items:
                p_name = si.product.name if si.product else si.product_id
                if si.product_id not in existing_by_pid:
                    existing_by_pid[si.product_id] = {
                        "product_id": si.product_id,
                        "product_name": p_name,
                        "qty": Decimal("0"),
                        "amt": Decimal("0.00"),
                    }
                existing_by_pid[si.product_id]["qty"] += Decimal(str(si.quantity or 0.0))
                existing_by_pid[si.product_id]["amt"] += Decimal(str(si.total_price or 0.0))

        delta_items: List[Dict[str, Any]] = []
        for ti in target_items:
            pid = ti["product_id"]
            prev_qty = existing_by_pid.get(pid, {}).get("qty", Decimal("0"))
            prev_amt = existing_by_pid.get(pid, {}).get("amt", Decimal("0.00")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )

            if args.subtract_existing_today:
                new_qty = ti["target_qty"] - prev_qty
                new_amt = (ti["target_amt"] - prev_amt).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            else:
                new_qty = ti["target_qty"]
                new_amt = ti["target_amt"]

            if new_qty < Decimal("-1e-6") or new_amt < Decimal("-0.01"):
                raise BatchValidationError(
                    f"Existing today's cash sale for '{ti['product_name']}' ({float(prev_qty):g} pcs, {float(prev_amt):.2f}) "
                    f"is already higher than requested day total ({float(ti['target_qty']):g} pcs, {float(ti['target_amt']):.2f}).",
                    details={
                        "product_name": ti["product_name"],
                        "already_entered_qty": float(prev_qty),
                        "already_entered_amount": float(prev_amt),
                        "requested_total_qty": float(ti["target_qty"]),
                        "requested_total_amount": float(ti["target_amt"]),
                    },
                )

            if new_qty > Decimal("1e-6"):
                safe_amt = max(Decimal("0.00"), new_amt)
                unit_rate = (safe_amt / new_qty).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                delta_items.append({
                    "product_id": pid,
                    "product_name": ti["product_name"],
                    "unit": ti["unit"],
                    "quantity": float(new_qty),
                    "total_price": float(safe_amt),
                    "computed_unit_price": float(unit_rate),
                })

        target_summary = [
            {
                "product_id": ti["product_id"],
                "product_name": ti["product_name"],
                "quantity": float(ti["target_qty"]),
                "total_price": float(ti["target_amt"]),
            }
            for ti in target_items
        ]
        existing_summary = [
            {
                "product_id": v["product_id"],
                "product_name": v["product_name"],
                "quantity": float(v["qty"]),
                "total_price": float(v["amt"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            }
            for v in existing_by_pid.values()
        ]

        if not delta_items:
            return {
                "already_up_to_date": True,
                "date": target_date_str,
                "customer_id": cust.id,
                "customer_name": cust.name,
                "target_day_totals": target_summary,
                "already_entered_today": existing_summary,
                "new_items_added": [],
                "message": "আজকের নগদ বিক্রি আগেই সম্পূর্ণ এন্ট্রি করা আছে, নতুন কোনো অবশিষ্ট পিস বাকি নেই।",
            }

        new_grand_total = sum(Decimal(str(it["total_price"])) for it in delta_items).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        if args.dry_run:
            return {
                "dry_run": True,
                "ready_to_commit": True,
                "date": target_date_str,
                "customer_id": cust.id,
                "customer_name": cust.name,
                "subtract_existing_today": args.subtract_existing_today,
                "target_day_totals": target_summary,
                "already_entered_today": existing_summary,
                "new_items_to_add": delta_items,
                "new_sale_grand_total": float(new_grand_total),
            }

        sale_items = [
            SaleItemCreate(
                product_id=it["product_id"],
                quantity=it["quantity"],
                unit_price=0.0,
                discount=0.0,
                total_price=it["total_price"],
                pricing_mode="total_price",
            )
            for it in delta_items
        ]
        note_text = args.notes
        if not note_text:
            note_text = (
                "দৈনিক নগদ বিক্রি (পূর্বের এন্ট্রি বাদ দিয়ে অবশিষ্ট অংশ)"
                if (args.subtract_existing_today and existing_summary)
                else "দৈনিক নগদ বিক্রি"
            )
        sale = await sale_service.create_sale(
            db,
            ctx.user_id,
            SaleCreate(
                customer_id=cust.id,
                sale_date=tx_dt,
                discount_amount=0.0,
                tax_amount=0.0,
                paid_amount=float(new_grand_total),
                notes=note_text,
                items=sale_items,
            ),
        )
        return {
            "committed": True,
            "date": target_date_str,
            "customer_id": cust.id,
            "customer_name": cust.name,
            "subtract_existing_today": args.subtract_existing_today,
            "target_day_totals": target_summary,
            "already_entered_today": existing_summary,
            "new_items_added": delta_items,
            "sale": {
                "id": sale.id,
                "invoice_no": sale.invoice_no,
                "grand_total": sale.grand_total,
                "paid_amount": sale.paid_amount,
                "due_amount": sale.due_amount,
                "payment_status": sale.payment_status,
                "sale_date": sale.sale_date.isoformat(),
            },
        }

    if args.dry_run:
        return await _compute_and_maybe_commit()

    return await run_with_idempotency(
        db,
        api_key_id=ctx.api_key_id,
        operation="add_cash_sale_remainder",
        idempotency_key=args.idempotency_key,
        payload_obj=args.model_dump(mode="json", exclude={"idempotency_key"}),
        fn=_compute_and_maybe_commit,
    )


async def _h_get_customer_snapshot(
    db: AsyncSession, ctx: McpExecutionContext, args: GetCustomerSnapshotArgs
) -> Dict[str, Any]:
    cust = await resolve_customer(db, args.customer, require_active=False)
    target_date_str, day_start_utc, day_end_utc, _ = await resolve_date_bounds_utc(
        db, date_str=args.date or "today"
    )

    out: Dict[str, Any] = {
        "date": target_date_str,
        "customer": {
            "id": cust.id,
            "customer_code": cust.customer_code,
            "name": cust.name,
            "phone": cust.phone,
            "physical_page_number": cust.physical_page_number,
            "current_balance": round(float(cust.current_balance or 0.0), 2),
            "status": cust.status,
        },
    }

    if "sales.view" in ctx.permissions:
        day_sales = (
            await db.execute(
                select(Sale)
                .options(selectinload(Sale.items).selectinload(SaleItem.product))
                .where(
                    Sale.customer_id == cust.id,
                    Sale.sale_date >= day_start_utc,
                    Sale.sale_date <= day_end_utc,
                )
                .order_by(Sale.sale_date.desc(), Sale.created_at.desc())
            )
        ).scalars().all()
        recent_sales = (
            await db.execute(
                select(Sale)
                .options(selectinload(Sale.items).selectinload(SaleItem.product))
                .where(Sale.customer_id == cust.id)
                .order_by(Sale.sale_date.desc(), Sale.created_at.desc())
                .limit(5)
            )
        ).scalars().all()

        def _fmt_sale(s: Sale) -> Dict[str, Any]:
            return {
                "id": s.id,
                "invoice_no": s.invoice_no,
                "sale_date": s.sale_date.isoformat(),
                "grand_total": s.grand_total,
                "paid_amount": s.paid_amount,
                "due_amount": s.due_amount,
                "payment_status": s.payment_status,
                "items": [
                    {
                        "product_name": si.product.name if si.product else si.product_id,
                        "quantity": si.quantity,
                        "unit_price": si.unit_price,
                        "total_price": si.total_price,
                    }
                    for si in s.items
                ],
            }

        out["date_sales"] = [_fmt_sale(s) for s in day_sales]
        out["recent_sales"] = [_fmt_sale(s) for s in recent_sales]

    if "collection.view" in ctx.permissions:
        day_cols = (
            await db.execute(
                select(CustomerCollection)
                .where(
                    CustomerCollection.customer_id == cust.id,
                    CustomerCollection.collection_date >= day_start_utc,
                    CustomerCollection.collection_date <= day_end_utc,
                )
                .order_by(CustomerCollection.collection_date.desc())
            )
        ).scalars().all()
        out["date_collections"] = [
            {
                "id": c.id,
                "collection_no": c.collection_no,
                "amount": c.amount,
                "discount_amount": c.discount_amount,
                "payment_method": c.payment_method,
                "collection_date": c.collection_date.isoformat(),
            }
            for c in day_cols
        ]

    return out


async def _h_get_collection_cash_out_status(
    db: AsyncSession, ctx: McpExecutionContext, args: GetCollectionCashOutStatusArgs
) -> Dict[str, Any]:
    target_date_str, day_start_utc, day_end_utc, _ = await resolve_date_bounds_utc(
        db, date_str=args.date or "today"
    )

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

    # Group collections by customer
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

    # Inspect MCP ActivityLog links for explicit cash_out_id -> customer_id attribution
    co_ids = {co.id for co in cash_outs}
    audit_links: Dict[str, Tuple[Optional[str], Optional[str]]] = {}
    if co_ids:
        log_rows = (
            await db.execute(
                select(ActivityLog)
                .where(ActivityLog.action == "mcp.create_cash_out")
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
            cid_co = pl.get("cash_out_id")
            if cid_co in co_ids and cid_co not in audit_links:
                audit_links[cid_co] = (pl.get("source_type"), pl.get("customer_id"))

    # Prepare normalized name matcher (longest name first) across collected customers
    collected_name_matchers = sorted(
        [
            (cid, strip_bengali_diacritics_for_fuzzy(info["customer_name"]))
            for cid, info in by_cust.items()
            if len(strip_bengali_diacritics_for_fuzzy(info["customer_name"])) >= 2
        ],
        key=lambda x: len(x[1]),
        reverse=True,
    )

    other_cash_outs: List[Dict[str, Any]] = []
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

        if matched_cid is None and match_method == "unmatched":
            haystack = strip_bengali_diacritics_for_fuzzy(f"{co.reason or ''} {co.notes or ''}")
            for cid, norm_name in collected_name_matchers:
                if norm_name in haystack:
                    matched_cid = cid
                    match_method = "reason_match"
                    break

        if matched_cid is not None:
            by_cust[matched_cid]["cashed_out_dec"] += co_amt
            by_cust[matched_cid]["cash_outs"].append({
                "cash_out_no": co.cash_out_no,
                "amount": float(co_amt),
                "reason": co.reason,
                "match_method": match_method,
            })
        else:
            other_cash_outs.append({
                "id": co.id,
                "cash_out_no": co.cash_out_no,
                "amount": float(co_amt),
                "reason": co.reason,
                "notes": co.notes,
                "source_type": "cash_sale" if match_method == "cash_sale" else "other",
            })

    cashed_out: List[Dict[str, Any]] = []
    partially_cashed_out: List[Dict[str, Any]] = []
    not_cashed_out: List[Dict[str, Any]] = []

    total_collected_dec = Decimal("0.00")
    total_cashed_from_col_dec = Decimal("0.00")
    total_pending_dec = Decimal("0.00")

    for info in by_cust.values():
        col_d = info["collected_dec"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        co_d = info["cashed_out_dec"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        pending_d = max(Decimal("0.00"), (col_d - co_d)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        total_collected_dec += col_d
        total_cashed_from_col_dec += co_d
        total_pending_dec += pending_d

        row = {
            "customer_id": info["customer_id"],
            "customer_name": info["customer_name"],
            "physical_page_number": info["physical_page_number"],
            "collected_amount": float(col_d),
            "cash_collected": float(info["cash_collected_dec"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "non_cash_collected": float(info["non_cash_collected_dec"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "cashed_out_amount": float(co_d),
            "pending_amount": float(pending_d),
            "collections": info["collections"],
            "cash_outs": info["cash_outs"],
        }

        if co_d <= Decimal("0.00"):
            not_cashed_out.append(row)
        elif pending_d <= Decimal("0.01"):
            cashed_out.append(row)
        else:
            partially_cashed_out.append(row)

    return {
        "date": target_date_str,
        "summary": {
            "customers_collected_count": len(by_cust),
            "cashed_out_count": len(cashed_out),
            "partially_cashed_out_count": len(partially_cashed_out),
            "not_cashed_out_count": len(not_cashed_out),
            "total_collected": float(total_collected_dec),
            "total_cashed_out_from_collections": float(total_cashed_from_col_dec),
            "total_pending_cash_out": float(total_pending_dec),
            "total_all_cash_outs": float(total_all_co_dec),
        },
        "cashed_out": cashed_out,
        "partially_cashed_out": partially_cashed_out,
        "not_cashed_out": not_cashed_out,
        "other_cash_outs": other_cash_outs,
    }


async def _h_get_daily_summary(
    db: AsyncSession, ctx: McpExecutionContext, args: GetDailySummaryArgs
) -> Dict[str, Any]:
    target_date_str, day_start_utc, day_end_utc, tz = await resolve_date_bounds_utc(
        db, date_str=args.date or "today"
    )
    assert target_date_str is not None

    out: Dict[str, Any] = {
        "date": target_date_str,
        "timezone": str(tz),
    }

    if "sales.view" in ctx.permissions or "reports.view" in ctx.permissions or "dashboard.view" in ctx.permissions:
        day_sales = (
            await db.execute(
                select(Sale)
                .options(selectinload(Sale.items).selectinload(SaleItem.product))
                .where(Sale.sale_date >= day_start_utc, Sale.sale_date <= day_end_utc)
            )
        ).scalars().all()
        s_grand = Decimal("0.00")
        s_paid = Decimal("0.00")
        s_due = Decimal("0.00")
        units_map: Dict[str, Dict[str, Any]] = {}
        for s in day_sales:
            s_grand += Decimal(str(s.grand_total or 0.0))
            s_paid += Decimal(str(s.paid_amount or 0.0))
            s_due += Decimal(str(s.due_amount or 0.0))
            for si in s.items:
                pid = si.product_id
                if pid not in units_map:
                    units_map[pid] = {
                        "product_id": pid,
                        "product_name": si.product.name if si.product else pid,
                        "unit": si.product.unit if si.product else "",
                        "quantity": 0.0,
                        "total_amount": 0.0,
                    }
                units_map[pid]["quantity"] = round(units_map[pid]["quantity"] + float(si.quantity or 0.0), 4)
                units_map[pid]["total_amount"] = round(units_map[pid]["total_amount"] + float(si.total_price or 0.0), 2)
        out["sales"] = {
            "count": len(day_sales),
            "grand_total": float(s_grand.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "cash_paid": float(s_paid.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "due_created": float(s_due.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "product_units_sold": list(units_map.values()),
        }

    if "collection.view" in ctx.permissions or "reports.view" in ctx.permissions or "dashboard.view" in ctx.permissions:
        day_cols = (
            await db.execute(
                select(CustomerCollection)
                .options(selectinload(CustomerCollection.customer))
                .where(
                    CustomerCollection.collection_date >= day_start_utc,
                    CustomerCollection.collection_date <= day_end_utc,
                )
            )
        ).scalars().all()
        c_total = Decimal("0.00")
        c_cash = Decimal("0.00")
        c_non_cash = Decimal("0.00")
        for c in day_cols:
            amt = Decimal(str(c.amount or 0.0))
            c_total += amt
            if (c.payment_method or "cash").strip().lower() == "cash":
                c_cash += amt
            else:
                c_non_cash += amt
        out["collections"] = {
            "count": len(day_cols),
            "total_amount": float(c_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "cash_total": float(c_cash.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "non_cash_total": float(c_non_cash.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "items": [
                {
                    "customer_name": c.customer.name if c.customer else c.customer_id,
                    "amount": c.amount,
                    "payment_method": c.payment_method,
                }
                for c in day_cols
            ],
        }

    if "expense.view" in ctx.permissions or "reports.view" in ctx.permissions or "dashboard.view" in ctx.permissions:
        day_exps = (
            await db.execute(
                select(Expense)
                .options(selectinload(Expense.category))
                .where(Expense.expense_date >= day_start_utc, Expense.expense_date <= day_end_utc)
            )
        ).scalars().all()
        e_total = Decimal("0.00")
        by_cat: Dict[str, Dict[str, Any]] = {}
        for e in day_exps:
            amt = Decimal(str(e.amount or 0.0))
            e_total += amt
            cname = e.category.name if e.category else "Uncategorized"
            if cname not in by_cat:
                by_cat[cname] = {"category_name": cname, "count": 0, "total_amount": 0.0}
            by_cat[cname]["count"] += 1
            by_cat[cname]["total_amount"] = round(by_cat[cname]["total_amount"] + float(amt), 2)
        out["expenses"] = {
            "count": len(day_exps),
            "total_amount": float(e_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "by_category": sorted(by_cat.values(), key=lambda x: x["total_amount"], reverse=True),
        }

    if "cash_out.view" in ctx.permissions or "reports.view" in ctx.permissions or "dashboard.view" in ctx.permissions:
        day_cos = (
            await db.execute(
                select(CashOut)
                .where(CashOut.cash_out_date >= day_start_utc, CashOut.cash_out_date <= day_end_utc)
            )
        ).scalars().all()
        co_total = sum(Decimal(str(co.amount or 0.0)) for co in day_cos)
        out["cash_outs"] = {
            "count": len(day_cos),
            "total_amount": float(co_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "items": [{"cash_out_no": co.cash_out_no, "amount": co.amount, "reason": co.reason} for co in day_cos],
        }

    if "accounts.cash_book.view" in ctx.permissions or "reports.view" in ctx.permissions:
        cb = await cash_book_service.get_cash_book(db, target_date=target_date_str)
        out["currency_symbol"] = cb.currency_symbol
        out["cash_book"] = {
            "previous_balance": cb.previous_balance,
            "today_cash_received": cb.today_cash_received,
            "today_cash_expense": cb.today_cash_expense,
            "today_cash_out": cb.today_cash_out,
            "total_refund_paid": cb.total_refund_paid,
            "cash_in_hand": cb.cash_in_hand,
        }

    if "cash_report.view" in ctx.permissions:
        rep = await report_service.get_daily_cash_report(db=db, target_date_str=target_date_str)
        out["daily_cash_report"] = {
            "cash_sales_amount": rep.cash_sales_amount,
            "customer_collections_amount": rep.customer_collections_amount,
            "total_cash_in": rep.total_cash_in,
            "expenses_amount": rep.expenses_amount,
            "cash_out_amount": rep.cash_out_amount,
            "total_cash_out": rep.total_cash_out,
            "remaining_cash": rep.remaining_cash,
        }

    return out


# --- Sales ---
async def _h_list_sales(db: AsyncSession, ctx: McpExecutionContext, args: ListSalesArgs) -> Dict[str, Any]:
    resolved_cust_id = args.customer_id
    cust_ref = args.customer or args.customer_id
    if cust_ref and cust_ref.strip():
        resolved_cust_id = (await resolve_customer(db, cust_ref, require_active=False)).id

    _, s_dt, e_dt, _ = await resolve_date_bounds_utc(
        db, date_str=args.date, start_date=args.start_date, end_date=args.end_date, default_to_today=False
    )
    skip = (args.page - 1) * args.size
    sales, total = await sale_service.get_sales_paginated(
        db, skip=skip, limit=args.size, search=args.search, customer_id=resolved_cust_id,
        payment_status=args.payment_status, start_date=s_dt, end_date=e_dt, sort_by=args.sort_by,
    )

    # Aggregate totals across all matching sales for zero-math AI summaries
    agg_q = select(
        func.coalesce(func.sum(Sale.grand_total), 0.0),
        func.coalesce(func.sum(Sale.paid_amount), 0.0),
        func.coalesce(func.sum(Sale.due_amount), 0.0),
    ).select_from(Sale).join(Customer, Sale.customer_id == Customer.id)
    if args.search:
        pat = f"%{args.search}%"
        agg_q = agg_q.where(
            (Sale.invoice_no.ilike(pat))
            | (Customer.name.ilike(pat))
            | (Customer.customer_code.ilike(pat))
            | (Customer.phone.ilike(pat))
        )
    if resolved_cust_id:
        agg_q = agg_q.where(Sale.customer_id == resolved_cust_id)
    if args.payment_status and args.payment_status.strip():
        clean_ps = args.payment_status.strip().lower()
        if clean_ps == "due":
            agg_q = agg_q.where(Sale.due_amount > 0)
        else:
            agg_q = agg_q.where(Sale.payment_status == args.payment_status.strip())
    if s_dt:
        agg_q = agg_q.where(Sale.sale_date >= s_dt)
    if e_dt:
        agg_q = agg_q.where(Sale.sale_date <= e_dt)
    tot_gt, tot_paid, tot_due = (await db.execute(agg_q)).first() or (0.0, 0.0, 0.0)

    return {
        "total": total,
        "page": args.page,
        "size": args.size,
        "total_grand_total": round(float(tot_gt or 0.0), 2),
        "total_paid": round(float(tot_paid or 0.0), 2),
        "total_due": round(float(tot_due or 0.0), 2),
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
                "items": [
                    {
                        "product_name": si.product.name if si.product else si.product_id,
                        "quantity": si.quantity,
                        "unit_price": si.unit_price,
                        "total_price": si.total_price,
                    }
                    for si in s.items
                ],
            }
            for s in sales
        ],
    }


async def _h_create_sale(db: AsyncSession, ctx: McpExecutionContext, args: CreateSaleArgs) -> Dict[str, Any]:
    async def _do() -> Dict[str, Any]:
        cust = await resolve_customer(db, args.customer)
        resolved_items, subtotal_dec, _ = await _resolve_sale_line_items(db, args.items)
        _, sale_dt = await resolve_tx_datetime(db, date_str=args.date, explicit_dt=args.sale_date)

        discount_dec = Decimal(str(args.discount_amount or 0.0))
        tax_dec = Decimal(str(args.tax_amount or 0.0))
        grand_total_dec = max(Decimal("0.00"), (subtotal_dec - discount_dec + tax_dec)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        paid_amt = float(grand_total_dec) if args.pay_full else args.paid_amount

        sale = await sale_service.create_sale(
            db,
            ctx.user_id,
            SaleCreate(
                customer_id=cust.id,
                invoice_no=args.invoice_no,
                sale_date=sale_dt,
                discount_amount=args.discount_amount,
                tax_amount=args.tax_amount,
                paid_amount=paid_amt,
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
                "items": [
                    {
                        "product_name": si.product.name if si.product else si.product_id,
                        "quantity": si.quantity,
                        "unit_price": si.unit_price,
                        "total_price": si.total_price,
                        "pricing_mode": si.pricing_mode,
                    }
                    for si in sale.items
                ],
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
        resolved_items, _, _ = await _resolve_sale_line_items(db, args.items)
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
    resolved_cust_id = args.customer_id
    cust_ref = args.customer or args.customer_id
    if cust_ref and cust_ref.strip():
        resolved_cust_id = (await resolve_customer(db, cust_ref, require_active=False)).id

    _, s_dt, e_dt, _ = await resolve_date_bounds_utc(
        db, date_str=args.date, start_date=args.start_date, end_date=args.end_date, default_to_today=False
    )
    pm = normalize_payment_method(args.payment_method) if args.payment_method else None

    skip = (args.page - 1) * args.size
    cols, total = await customer_collection_service.get_collections_paginated(
        db, skip=skip, limit=args.size, search=args.search, customer_id=resolved_cust_id,
        payment_method=pm, start_date=s_dt, end_date=e_dt,
    )

    agg_q = select(CustomerCollection).join(Customer, CustomerCollection.customer_id == Customer.id)
    if args.search:
        pat = f"%{args.search}%"
        agg_q = agg_q.where(
            (CustomerCollection.collection_no.ilike(pat))
            | (CustomerCollection.reference_no.ilike(pat))
            | (CustomerCollection.notes.ilike(pat))
            | (Customer.name.ilike(pat))
            | (Customer.customer_code.ilike(pat))
            | (Customer.phone.ilike(pat))
        )
    if resolved_cust_id:
        agg_q = agg_q.where(CustomerCollection.customer_id == resolved_cust_id)
    if pm:
        agg_q = agg_q.where(CustomerCollection.payment_method == pm)
    if s_dt:
        agg_q = agg_q.where(CustomerCollection.collection_date >= s_dt)
    if e_dt:
        agg_q = agg_q.where(CustomerCollection.collection_date <= e_dt)

    all_matching = (await db.execute(agg_q)).scalars().all()
    tot_amt = Decimal("0.00")
    tot_disc = Decimal("0.00")
    cash_tot = Decimal("0.00")
    non_cash_tot = Decimal("0.00")
    for c in all_matching:
        amt_d = Decimal(str(c.amount or 0.0))
        tot_amt += amt_d
        tot_disc += Decimal(str(c.discount_amount or 0.0))
        if (c.payment_method or "cash").strip().lower() == "cash":
            cash_tot += amt_d
        else:
            non_cash_tot += amt_d

    return {
        "total": total,
        "page": args.page,
        "size": args.size,
        "total_amount": float(tot_amt.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "total_discount": float(tot_disc.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "cash_total": float(cash_tot.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "non_cash_total": float(non_cash_tot.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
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
                "notes": c.notes,
            }
            for c in cols
        ],
    }


async def _h_create_collection(db: AsyncSession, ctx: McpExecutionContext, args: CreateCollectionArgs) -> Dict[str, Any]:
    async def _do() -> Dict[str, Any]:
        cust = await resolve_customer(db, args.customer)
        _, col_dt = await resolve_tx_datetime(db, date_str=args.date, explicit_dt=args.collection_date)
        pm = normalize_payment_method(args.payment_method, expense_style=False)

        amt = float(args.amount or 0.0)
        if args.pay_full_due and amt <= 0:
            avail_due = max(0.0, float(cust.current_balance or 0.0))
            amt = round(max(0.0, avail_due - float(args.discount_amount or 0.0)), 2)

        col = await customer_collection_service.create_collection(
            db,
            ctx.user_id,
            CustomerCollectionCreate(
                customer_id=cust.id,
                amount=amt,
                discount_amount=args.discount_amount,
                payment_method=pm,
                collection_date=col_dt,
                reference_no=args.reference_no,
                sale_id=args.sale_id,
                notes=args.notes,
            ),
        )
        new_due = round(float(col.customer.current_balance or 0.0), 2) if col.customer else None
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
                "new_due_balance": new_due,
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
    if "payment_method" in upd and upd["payment_method"]:
        upd["payment_method"] = normalize_payment_method(upd["payment_method"], expense_style=False)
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
    resolved_cat_id = args.category_id
    cat_ref = args.category or args.category_id
    if cat_ref and cat_ref.strip():
        resolved_cat_id = (await resolve_expense_category(db, cat_ref, require_active=False)).id

    _, s_dt, e_dt, _ = await resolve_date_bounds_utc(
        db, date_str=args.date, start_date=args.start_date, end_date=args.end_date, default_to_today=False
    )
    pm = normalize_payment_method(args.payment_method, expense_style=True) if args.payment_method else None

    items, total, agg = await expense_service.list_expenses(
        db, search=args.search, category_id=resolved_cat_id, payment_method=pm,
        start_date=s_dt, end_date=e_dt, page=args.page, page_size=args.size,
    )

    # Compute category breakdown across all matching rows
    cat_q = (
        select(
            Expense.category_id,
            ExpenseCategory.name,
            func.count(Expense.id),
            func.coalesce(func.sum(Expense.amount), 0.0),
        )
        .join(ExpenseCategory, Expense.category_id == ExpenseCategory.id)
    )
    if args.search:
        pat = f"%{args.search.strip()}%"
        cat_q = cat_q.where(
            (Expense.voucher_no.ilike(pat))
            | (Expense.reference_no.ilike(pat))
            | (Expense.description.ilike(pat))
        )
    if resolved_cat_id:
        cat_q = cat_q.where(Expense.category_id == resolved_cat_id)
    if pm:
        cat_q = cat_q.where(Expense.payment_method == pm)
    if s_dt:
        cat_q = cat_q.where(Expense.expense_date >= s_dt)
    if e_dt:
        cat_q = cat_q.where(Expense.expense_date <= e_dt)
    cat_q = cat_q.group_by(Expense.category_id, ExpenseCategory.name).order_by(func.sum(Expense.amount).desc())
    by_category = [
        {
            "category_id": cid,
            "category_name": cname,
            "count": cnt,
            "total_amount": round(float(tot or 0.0), 2),
        }
        for cid, cname, cnt, tot in (await db.execute(cat_q)).all()
    ]

    return {
        "total": total,
        "page": args.page,
        "size": args.size,
        "total_amount": round(float(agg.get("total_amount", 0.0) or 0.0), 2),
        "by_category": by_category,
        "aggregate": agg,
        "items": _dump(items),
    }


async def _h_create_expense(db: AsyncSession, ctx: McpExecutionContext, args: CreateExpenseArgs) -> Dict[str, Any]:
    async def _do() -> Dict[str, Any]:
        cat = await resolve_expense_category(db, args.category)
        _, exp_dt = await resolve_tx_datetime(db, date_str=args.date, explicit_dt=args.expense_date)
        pm = normalize_payment_method(args.payment_method, expense_style=True)
        exp = await expense_service.create_expense(
            db,
            ExpenseCreate(
                category_id=cat.id,
                amount=args.amount,
                expense_date=exp_dt,
                payment_method=pm,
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
    if "payment_method" in upd and upd["payment_method"]:
        upd["payment_method"] = normalize_payment_method(upd["payment_method"], expense_style=True)
    exp = await expense_service.update_expense(db, args.expense_id, ExpenseUpdate(**upd))
    return {"expense": _dump(exp)}


async def _h_delete_expense(db: AsyncSession, ctx: McpExecutionContext, args: DeleteExpenseArgs) -> Dict[str, Any]:
    await expense_service.delete_expense(db, args.expense_id)
    return {"deleted": True, "id": args.expense_id}


# --- Cash Book & Cash Out ---
async def _h_get_cash_book(db: AsyncSession, ctx: McpExecutionContext, args: GetCashBookArgs) -> Dict[str, Any]:
    _, tz = await get_business_timezone(db)
    raw_target = args.date or args.target_date
    parsed_d = parse_flexible_date(raw_target, tz)
    summary = await cash_book_service.get_cash_book(
        db,
        target_date=parsed_d.strftime("%Y-%m-%d") if parsed_d else None,
        start_date=args.start_date,
        end_date=args.end_date,
    )
    return _dump(summary)


async def _h_list_cash_outs(db: AsyncSession, ctx: McpExecutionContext, args: ListCashOutsArgs) -> Dict[str, Any]:
    _, s_dt, e_dt, _ = await resolve_date_bounds_utc(
        db, date_str=args.date, start_date=args.start_date, end_date=args.end_date, default_to_today=False
    )
    skip = (args.page - 1) * args.size
    items, total = await cash_out_service.get_cash_outs(
        db, skip=skip, limit=args.size, start_date=s_dt, end_date=e_dt, search=args.search
    )

    sum_q = select(func.coalesce(func.sum(CashOut.amount), 0.0))
    if s_dt:
        sum_q = sum_q.where(CashOut.cash_out_date >= s_dt)
    if e_dt:
        sum_q = sum_q.where(CashOut.cash_out_date <= e_dt)
    if args.search:
        pat = f"%{args.search.strip()}%"
        sum_q = sum_q.where(
            (CashOut.reason.ilike(pat))
            | (CashOut.cash_out_no.ilike(pat))
            | (CashOut.notes.ilike(pat))
        )
    tot_amt = float((await db.execute(sum_q)).scalar() or 0.0)

    return {
        "total": total,
        "page": args.page,
        "size": args.size,
        "total_amount": round(tot_amt, 2),
        "items": _dump(items),
    }


async def _h_create_cash_out(db: AsyncSession, ctx: McpExecutionContext, args: CreateCashOutArgs) -> Dict[str, Any]:
    audit_holder: Dict[str, Any] = {}

    async def _do() -> Dict[str, Any]:
        target_date_str, co_dt = await resolve_tx_datetime(
            db, date_str=args.date, explicit_dt=args.cash_out_date
        )
        _, day_start_utc, day_end_utc, _ = await resolve_date_bounds_utc(db, date_str=target_date_str)
        src_type = (args.source_type or "").strip().lower() or None
        warning_msg: Optional[str] = None
        audit_meta: Dict[str, Any] = {"target_date": target_date_str}

        if args.customer or src_type == "customer_collection":
            if not args.customer or not args.customer.strip():
                raise BadRequestException("Provide 'customer' when source_type is 'customer_collection'.")
            cust = await resolve_customer(db, args.customer)

            # Inspect existing cash-outs on that date for this customer (via audit log or reason match)
            day_cos = (
                await db.execute(
                    select(CashOut).where(
                        CashOut.cash_out_date >= day_start_utc,
                        CashOut.cash_out_date <= day_end_utc,
                    )
                )
            ).scalars().all()
            day_co_ids = {co.id for co in day_cos}
            linked_co_ids: Set[str] = set()
            if day_co_ids:
                log_rows = (
                    await db.execute(
                        select(ActivityLog)
                        .where(ActivityLog.action == "mcp.create_cash_out")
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
                    if pl.get("cash_out_id") in day_co_ids and pl.get("customer_id") == cust.id:
                        linked_co_ids.add(pl["cash_out_id"])

            cust_norm = strip_bengali_diacritics_for_fuzzy(cust.name)
            already_cashed_dec = Decimal("0.00")
            for existing_co in day_cos:
                hay = strip_bengali_diacritics_for_fuzzy(f"{existing_co.reason or ''} {existing_co.notes or ''}")
                if existing_co.id in linked_co_ids or (len(cust_norm) >= 2 and cust_norm in hay):
                    already_cashed_dec += Decimal(str(existing_co.amount or 0.0))

            if args.amount is None:
                col_sum_raw = (
                    await db.execute(
                        select(func.coalesce(func.sum(CustomerCollection.amount), 0.0)).where(
                            CustomerCollection.customer_id == cust.id,
                            CustomerCollection.collection_date >= day_start_utc,
                            CustomerCollection.collection_date <= day_end_utc,
                        )
                    )
                ).scalar() or 0.0
                remaining_dec = (
                    Decimal(str(col_sum_raw)) - already_cashed_dec
                ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                if remaining_dec <= Decimal("0.00"):
                    raise BadRequestException(
                        f"No pending un-cashed-out collection found for '{cust.name}' on {target_date_str}. Provide explicit 'amount' if needed."
                    )
                final_amount = float(remaining_dec)
            else:
                final_amount = round(float(args.amount), 2)

            if already_cashed_dec > Decimal("0.00"):
                warning_msg = (
                    f"Note: '{cust.name}' already has {format_clean_amount(float(already_cashed_dec))} "
                    f"cashed out on {target_date_str}."
                )

            amt_str = format_clean_amount(final_amount)
            final_reason = (args.reason or "").strip() or f"{cust.name} এর {amt_str} টাকা জমা"
            audit_meta.update({
                "source_type": "customer_collection",
                "customer_id": cust.id,
                "customer_name": cust.name,
            })

        elif src_type == "cash_sale":
            if args.amount is None or args.amount <= 0:
                raise BadRequestException("Positive 'amount' is required when source_type is 'cash_sale'.")
            final_amount = round(float(args.amount), 2)
            final_reason = (args.reason or "").strip() or "নগদ বিক্রি এর টাকা জমা"
            audit_meta["source_type"] = "cash_sale"

        else:
            if args.amount is None or args.amount <= 0:
                raise BadRequestException("Positive 'amount' is required for cash out.")
            final_reason = (args.reason or "").strip()
            if not final_reason:
                raise BadRequestException("Reason is required for cash out (or pass source_type/customer).")
            final_amount = round(float(args.amount), 2)
            audit_meta["source_type"] = src_type or "other"

        co = await cash_out_service.create_cash_out(
            db,
            ctx.user_id,
            CashOutCreate(
                amount=final_amount,
                cash_out_date=co_dt,
                reason=final_reason,
                notes=args.notes,
            ),
        )
        audit_meta["cash_out_id"] = co.id
        audit_holder.update(audit_meta)
        res_payload: Dict[str, Any] = {"cash_out": _dump(co)}
        if warning_msg:
            res_payload["warning"] = warning_msg
        return res_payload

    result = await run_with_idempotency(
        db,
        api_key_id=ctx.api_key_id,
        operation="create_cash_out",
        idempotency_key=args.idempotency_key,
        payload_obj=args.model_dump(mode="json", exclude={"idempotency_key"}),
        fn=_do,
    )
    if audit_holder and isinstance(result, dict):
        result["_audit_extra"] = audit_holder
    return result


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
    resolved_sup_id = args.supplier_id
    sup_ref = args.supplier or args.supplier_id
    if sup_ref and sup_ref.strip():
        resolved_sup_id = (await resolve_supplier(db, sup_ref, require_active=False)).id
    _, s_dt, e_dt, _ = await resolve_date_bounds_utc(
        db, date_str=args.date, start_date=args.start_date, end_date=args.end_date, default_to_today=False
    )
    skip = (args.page - 1) * args.size
    items, total = await supplier_payment_service.get_supplier_payments_paginated(
        db, skip=skip, limit=args.size, search=args.search, supplier_id=resolved_sup_id,
        payment_method=args.payment_method, start_date=s_dt, end_date=e_dt,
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
    resolved_sup_id = args.supplier_id
    sup_ref = args.supplier or args.supplier_id
    if sup_ref and sup_ref.strip():
        resolved_sup_id = (await resolve_supplier(db, sup_ref, require_active=False)).id
    _, s_dt, e_dt, _ = await resolve_date_bounds_utc(
        db, date_str=args.date, start_date=args.start_date, end_date=args.end_date, default_to_today=False
    )
    skip = (args.page - 1) * args.size
    items, total = await purchase_service.get_purchases_paginated(
        db, skip=skip, limit=args.size, search=args.search, supplier_id=resolved_sup_id,
        payment_status=args.payment_status, start_date=s_dt, end_date=e_dt,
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
    _, tz = await get_business_timezone(db)
    raw_target = args.date or args.target_date
    t_d = parse_flexible_date(raw_target, tz)
    s_d = parse_flexible_date(args.start_date, tz)
    e_d = parse_flexible_date(args.end_date, tz)
    rep = await report_service.get_daily_cash_report(
        db=db,
        target_date_str=t_d.strftime("%Y-%m-%d") if t_d else None,
        start_date_str=s_d.strftime("%Y-%m-%d") if s_d else None,
        end_date_str=e_d.strftime("%Y-%m-%d") if e_d else None,
    )
    return _dump(rep)


async def _h_get_daily_stock_report(db: AsyncSession, ctx: McpExecutionContext, args: DailyStockReportArgs) -> Dict[str, Any]:
    _, tz = await get_business_timezone(db)
    raw_target = args.date or args.target_date or "today"
    t_d = parse_flexible_date(raw_target, tz) or datetime.now(tz).date()
    prod = await resolve_product(db, args.product, require_active=False, allow_farm=False)
    rep = await report_service.get_daily_stock_report(
        db=db, product_id=prod.id, target_date_str=t_d.strftime("%Y-%m-%d")
    )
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
    # AI Context & Daily Cash-Sale Remainder
    McpToolDefinition(
        name="get_business_context",
        description="Bootstrap context: returns today/yesterday dates, currency, active trading products, expense categories, cash-sale customer ('নগদ বিক্রি'), and today's cash_in_hand.",
        required_permissions=["dashboard.view", "product.view", "customer.view", "expense.category.view", "accounts.cash_book.view"],
        args_model=GetBusinessContextArgs,
        handler=_h_get_business_context,
        read_only=True,
        idempotent=True,
        slm_core=True,
    ),
    McpToolDefinition(
        name="add_cash_sale_remainder",
        description="Compute and enter daily cash sales ('নগদ বিক্রি') automatically: subtracts known items (e.g. Duck Egg, White Egg) from total_quantity/total_amount to get remainder_product (e.g. Brown Egg), subtracts today's already-entered cash sales if subtract_existing_today=true, and saves 100% paid.",
        required_permissions=["sales.create"],
        args_model=AddCashSaleRemainderArgs,
        handler=_h_add_cash_sale_remainder,
        read_only=False,
        idempotent=True,
        slm_core=True,
    ),
    McpToolDefinition(
        name="get_customer_snapshot",
        description="Get a customer's current balance/due, sales (with items) on date, recent sales, and collections on date in one call.",
        required_permissions=["customer.view", "customer.due.view"],
        args_model=GetCustomerSnapshotArgs,
        handler=_h_get_customer_snapshot,
        read_only=True,
        idempotent=True,
        slm_core=True,
    ),
    McpToolDefinition(
        name="get_collection_cash_out_status",
        description="Cross-match today's (or date's) customer collections against cash-outs to show who is cashed_out, partially_cashed_out, or not_cashed_out yet.",
        required_permissions=["collection.view", "cash_out.view"],
        args_model=GetCollectionCashOutStatusArgs,
        handler=_h_get_collection_cash_out_status,
        read_only=True,
        idempotent=True,
        require_all=True,
        slm_core=True,
    ),
    McpToolDefinition(
        name="get_daily_summary",
        description="One-call daily business summary for a date ('today', 'yesterday', or YYYY-MM-DD): sales + product units, collections, expenses by category, cash-outs, cash book, and daily cash report.",
        required_permissions=["accounts.cash_book.view", "cash_report.view", "reports.view", "dashboard.view"],
        args_model=GetDailySummaryArgs,
        handler=_h_get_daily_summary,
        read_only=True,
        idempotent=True,
        slm_core=True,
    ),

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
    McpToolDefinition("search_customers", "Search customers by name, phone, customer_code, or physical_page_number.", ["customer.view", "customer.due.view"], SearchCustomersArgs, _h_search_customers, read_only=True, idempotent=True, slm_core=True),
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
    McpToolDefinition("list_sales", "List sales invoices with line items and aggregated totals (supports customer name/page, date='today'|'yesterday'|YYYY-MM-DD).", ["sales.view"], ListSalesArgs, _h_list_sales, read_only=True, idempotent=True, slm_core=True),
    McpToolDefinition("create_sale", "Create a single sales invoice (supports unit_price OR total_price auto-rate, pay_full=true for full cash, and date='today'|'yesterday'|YYYY-MM-DD).", ["sales.create"], CreateSaleArgs, _h_create_sale, read_only=False, idempotent=True, slm_core=True),
    McpToolDefinition("update_sale", "Update an existing sales invoice and recalculate stock/balance.", ["sales.edit"], UpdateSaleArgs, _h_update_sale, read_only=False),
    McpToolDefinition("delete_sale", "Delete a sales invoice and restore stock/balance.", ["sales.delete"], DeleteSaleArgs, _h_delete_sale, read_only=False, destructive=True),

    # Collections
    McpToolDefinition("list_collections", "List customer due collection vouchers with total_amount, cash_total, and customer filter (supports date='today'|'yesterday'|YYYY-MM-DD).", ["collection.view"], ListCollectionsArgs, _h_list_collections, read_only=True, idempotent=True, slm_core=True),
    McpToolDefinition("create_collection", "Record a customer due collection payment (supports pay_full_due=true, Bangla payment_method, and date='today'|'yesterday'|YYYY-MM-DD).", ["collection.create"], CreateCollectionArgs, _h_create_collection, read_only=False, idempotent=True, slm_core=True),
    McpToolDefinition("update_collection", "Update an existing customer collection voucher.", ["collection.edit"], UpdateCollectionArgs, _h_update_collection, read_only=False),
    McpToolDefinition("delete_collection", "Delete a customer collection voucher and restore due.", ["collection.delete"], DeleteCollectionArgs, _h_delete_collection, read_only=False, destructive=True),

    # Expenses
    McpToolDefinition("list_expense_categories", "List expense categories.", ["expense.category.view", "expense.view", "expense.create"], ListExpenseCategoriesArgs, _h_list_expense_categories, read_only=True, idempotent=True),
    McpToolDefinition("create_expense_category", "Create a new expense category.", ["expense.category.create"], CreateExpenseCategoryArgs, _h_create_expense_category, read_only=False),
    McpToolDefinition("list_expenses", "List expense vouchers with total_amount and by_category breakdown (supports category name and date='today'|'yesterday'|YYYY-MM-DD).", ["expense.view"], ListExpensesArgs, _h_list_expenses, read_only=True, idempotent=True, slm_core=True),
    McpToolDefinition("create_expense", "Record a new expense voucher with category and specific description/reason (supports date='today'|'yesterday'|YYYY-MM-DD).", ["expense.create"], CreateExpenseArgs, _h_create_expense, read_only=False, idempotent=True, slm_core=True),
    McpToolDefinition("update_expense", "Update an existing expense voucher.", ["expense.edit"], UpdateExpenseArgs, _h_update_expense, read_only=False),
    McpToolDefinition("delete_expense", "Delete an expense voucher.", ["expense.delete"], DeleteExpenseArgs, _h_delete_expense, read_only=False, destructive=True),

    # Cash Book & Cash Out
    McpToolDefinition("get_cash_book", "Get daily Cash Book statement (ক্যাশবুক — chronological debit/credit ledger + cash_in_hand). Note: for Cash Report summary use get_daily_cash_report.", ["accounts.cash_book.view", "reports.view"], GetCashBookArgs, _h_get_cash_book, read_only=True, idempotent=True, slm_core=True),
    McpToolDefinition("list_cash_outs", "List non-expense physical cash-out withdrawals.", ["cash_out.view"], ListCashOutsArgs, _h_list_cash_outs, read_only=True, idempotent=True),
    McpToolDefinition("create_cash_out", "Record cash handed over to owner/boss (ক্যাশ আউট). Pass source_type='customer_collection' + customer for '<Name> এর <amount> টাকা জমা', or source_type='cash_sale' for 'নগদ বিক্রি এর টাকা জমা'.", ["accounts.cash_out.create"], CreateCashOutArgs, _h_create_cash_out, read_only=False, idempotent=True, slm_core=True),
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
    McpToolDefinition("get_daily_cash_report", "Get Daily Cash Report (দৈনিক ক্যাশ রিপোর্ট — NOT Cash Book): total cash inflow, outflow, net remaining cash, and itemized breakdowns (supports date='today'|'yesterday'|YYYY-MM-DD).", ["cash_report.view"], DailyCashReportArgs, _h_get_daily_cash_report, read_only=True, idempotent=True, slm_core=True),
    McpToolDefinition("get_daily_stock_report", "Get daily stock balance with cash vs due units breakdown for a product (supports date='today'|'yesterday'|YYYY-MM-DD).", ["stock_report.view"], DailyStockReportArgs, _h_get_daily_stock_report, read_only=True, idempotent=True, slm_core=True),
    McpToolDefinition("get_sales_report", "Get aggregated sales metrics report.", ["reports.view", "sales.report.view"], DateRangeReportArgs, _h_get_sales_report, read_only=True, idempotent=True),
    McpToolDefinition("get_expense_report", "Get expense summary report.", ["expense.report.view"], DateRangeReportArgs, _h_get_expense_report, read_only=True, idempotent=True),
    McpToolDefinition("get_collection_report", "Get collection summary report.", ["reports.view", "collection.report"], DateRangeReportArgs, _h_get_collection_report, read_only=True, idempotent=True),
    McpToolDefinition("get_cash_out_report", "Get standalone cash-out summary report.", ["cash_out_report.view"], CashOutReportArgs, _h_get_cash_out_report, read_only=True, idempotent=True),
]

MCP_TOOL_MAP: Dict[str, McpToolDefinition] = {t.name: t for t in MCP_TOOLS}


def get_visible_tools(
    key_permissions: Set[str],
    *,
    tool_mode: str = "full",
) -> List[McpToolDefinition]:
    if tool_mode == "slm_compact":
        return [t for t in MCP_TOOLS if t.slm_core and t.is_allowed(key_permissions)]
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
        err_hints = [
            f"{'.'.join(str(x) for x in e.get('loc', ()))}: {e.get('msg')}"
            for e in exc.errors()[:5]
        ]
        err = {
            "error": "validation_error",
            "message": f"Invalid arguments for '{tool_name}': " + "; ".join(err_hints),
            "details": exc.errors(),
        }
        await _write_tool_audit(db, ctx, tool_name, "error", err["message"])
        return err, True

    try:
        raw_result = await tool.handler(db, ctx, parsed_args)
        audit_extra = None
        if isinstance(raw_result, dict) and "_audit_extra" in raw_result:
            audit_extra = raw_result.pop("_audit_extra")
        result = _dump(raw_result)
        # commit_daily_batch already logs its own activity atomically inside its transaction
        if tool_name != "commit_daily_batch":
            await _write_tool_audit(
                db,
                ctx,
                tool_name,
                "success",
                f"Executed {tool_name}",
                extra=audit_extra,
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
