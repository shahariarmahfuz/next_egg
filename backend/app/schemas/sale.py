from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.customer import CustomerResponse
from app.schemas.product import ProductResponse


class SaleItemCreate(BaseModel):
    product_id: str = Field(..., description="Target Product UUID")
    quantity: float = Field(..., gt=0.0, description="Quantity sold (> 0)")
    unit_price: float = Field(..., ge=0.0, description="Unit selling price ($)")
    discount: float = Field(0.0, ge=0.0, description="Per-item discount ($)")
    total_price: Optional[float] = Field(None, ge=0.0, description="Exact line total price ($)")
    pricing_mode: Optional[str] = Field("unit_price", description="Pricing mode: 'unit_price' or 'total_price'")

    @field_validator("quantity")
    def validate_quantity(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("Sale line item quantity must be greater than zero")
        return v


class SaleItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    sale_id: str
    product_id: str
    quantity: float
    unit_price: float
    discount: float
    total_price: float
    pricing_mode: str = "unit_price"
    created_at: datetime
    updated_at: datetime
    product: Optional[ProductResponse] = None


class SaleCreate(BaseModel):
    customer_id: str = Field(..., description="Target Customer UUID")
    invoice_no: Optional[str] = Field(None, max_length=50, description="Optional custom sale invoice number")
    sale_date: Optional[datetime] = Field(None, description="Sale Transaction Date (Defaults to now)")
    discount_amount: float = Field(0.0, ge=0.0, description="Overall order discount ($)")
    tax_amount: float = Field(0.0, ge=0.0, description="Overall order tax ($)")
    paid_amount: float = Field(0.0, ge=0.0, description="Amount paid by customer ($)")
    notes: Optional[str] = None
    note: Optional[str] = None
    items: List[SaleItemCreate] = Field(..., min_length=1, description="List of products sold")

    @model_validator(mode="after")
    def sync_note_fields(self) -> "SaleCreate":
        if self.note is not None and self.notes is None:
            self.notes = self.note
        elif self.notes is not None and self.note is None:
            self.note = self.notes
        return self

    @field_validator("items")
    def validate_items(cls, v: List[SaleItemCreate]) -> List[SaleItemCreate]:
        if not v or len(v) == 0:
            raise ValueError("Sale invoice must contain at least one line item")
        return v


class SaleUpdate(BaseModel):
    customer_id: Optional[str] = None
    sale_date: Optional[datetime] = None
    discount_amount: Optional[float] = Field(None, ge=0.0)
    tax_amount: Optional[float] = Field(None, ge=0.0)
    paid_amount: Optional[float] = Field(None, ge=0.0)
    notes: Optional[str] = None
    note: Optional[str] = None
    items: Optional[List[SaleItemCreate]] = Field(None, min_length=1)

    @model_validator(mode="after")
    def sync_note_fields(self) -> "SaleUpdate":
        if self.note is not None and self.notes is None:
            self.notes = self.note
        elif self.notes is not None and self.note is None:
            self.note = self.notes
        return self


class SaleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    invoice_no: str
    customer_id: str
    user_id: str
    sale_date: datetime
    subtotal: float
    discount_amount: float
    tax_amount: float
    grand_total: float
    paid_amount: float
    due_amount: float
    payment_status: str
    notes: Optional[str] = None
    note: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    customer: Optional[CustomerResponse] = None
    items: List[SaleItemResponse] = []

    @model_validator(mode="after")
    def sync_note_fields(self) -> "SaleResponse":
        if self.note is None and self.notes is not None:
            self.note = self.notes
        elif self.notes is None and self.note is not None:
            self.notes = self.note
        return self


class SaleReportSummary(BaseModel):
    total_sales: int = Field(..., description="Total Sales Invoice Count")
    total_invoices: Optional[int] = Field(None, description="Alias for total_sales")
    total_sale_amount: float = Field(..., description="Total Grand Total Revenue ($)")
    total_amount: Optional[float] = Field(None, description="Alias for total_sale_amount")
    total_revenue: Optional[float] = Field(None, description="Alias for total_sale_amount")
    total_discount: float = Field(..., description="Total Order Discount ($)")
    total_paid: float = Field(..., description="Total Amount Collected ($)")
    paid_amount: Optional[float] = Field(None, description="Alias for total_paid")
    total_due: float = Field(..., description="Total Outstanding Due ($)")
    due_amount: Optional[float] = Field(None, description="Alias for total_due")
    total_items_sold: float = Field(..., description="Total Line Items Sold Quantity")
    total_units: Optional[float] = Field(None, description="Alias for total_items_sold")
    total_return_amount: Optional[float] = Field(0.0, description="Total Sale Return Amount ($)")
    total_refund_amount: Optional[float] = Field(0.0, description="Total Cash Refunded on Sale Returns ($)")
    total_return_units: Optional[float] = Field(0.0, description="Total Returned Units")
    net_sale_amount: Optional[float] = Field(None, description="Net Sale Revenue after returns ($)")
    net_units_sold: Optional[float] = Field(None, description="Net Units Sold after returns")


class CashSaleKnownItemInput(BaseModel):
    product_id: str = Field(..., description="Known Product UUID (cannot match remainder_product_id)")
    quantity: float = Field(..., gt=0.0, description="Total day quantity for this known product")
    total_price: Optional[float] = Field(None, ge=0.0, description="Total amount for this product")
    unit_price: Optional[float] = Field(None, ge=0.0, description="Per-unit rate if total_price is omitted")


class CashSaleRemainderRequest(BaseModel):
    total_quantity: float = Field(..., gt=0.0, description="Total pieces sold in cash for the day")
    total_amount: Optional[float] = Field(
        None, ge=0.0, description="Total cash sales amount for the day (or omit when remainder_unit_price is set)"
    )
    known_items: List[CashSaleKnownItemInput] = Field(
        default_factory=list, description="Explicit known products subtracted from day totals"
    )
    remainder_product_id: str = Field(..., description="Product UUID receiving the remaining quantity and amount")
    remainder_unit_price: Optional[float] = Field(
        None, ge=0.0, description="Optional unit price for remainder product when total_amount is omitted"
    )
    customer_id: Optional[str] = Field(
        None, description="Target Customer UUID (auto-resolves 'নগদ বিক্রি' if omitted)"
    )
    date: Optional[str] = Field(None, description="Business date (YYYY-MM-DD or ISO timestamp; defaults to today)")
    subtract_existing_today: bool = Field(
        True, description="Subtract sales already entered on that date for this customer"
    )
    dry_run: bool = Field(False, description="When true, return computed preview without saving to DB")
    invoice_no: Optional[str] = Field(None, max_length=50, description="Optional custom invoice number")
    notes: Optional[str] = None


class CashSaleRemainderLineSummary(BaseModel):
    product_id: str
    product_name: str
    quantity: float
    total_price: float


class CashSaleRemainderDeltaItem(BaseModel):
    product_id: str
    product_name: str
    unit: str
    quantity: float
    total_price: float
    computed_unit_price: float


class CashSaleRemainderSaleSummary(BaseModel):
    id: str
    invoice_no: str
    grand_total: float
    paid_amount: float
    due_amount: float
    payment_status: str
    sale_date: str


class CashSaleRemainderContextResponse(BaseModel):
    date: str
    customer: Optional[CustomerResponse] = None
    already_entered_today: List[CashSaleRemainderLineSummary] = Field(default_factory=list)


class CashSaleRemainderResponse(BaseModel):
    needs_clarification: bool = False
    already_up_to_date: bool = False
    dry_run: bool = False
    committed: bool = False
    ready_to_commit: bool = False
    missing: Optional[str] = None
    date: str
    customer_id: str
    customer_name: str
    subtract_existing_today: bool = True
    computed_remainder_product: Optional[str] = None
    computed_remainder_quantity: Optional[float] = None
    known_items_summary: List[CashSaleRemainderLineSummary] = Field(default_factory=list)
    target_day_totals: List[CashSaleRemainderLineSummary] = Field(default_factory=list)
    already_entered_today: List[CashSaleRemainderLineSummary] = Field(default_factory=list)
    new_items_to_add: List[CashSaleRemainderDeltaItem] = Field(default_factory=list)
    new_items_added: List[CashSaleRemainderDeltaItem] = Field(default_factory=list)
    new_sale_grand_total: Optional[float] = None
    sale: Optional[CashSaleRemainderSaleSummary] = None
    message: Optional[str] = None

