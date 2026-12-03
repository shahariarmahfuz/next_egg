from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field


class CashBookItem(BaseModel):
    """
    Individual Cash Ledger Transaction Item for Cash Book table.
    """
    model_config = ConfigDict(from_attributes=True)

    id: str
    date: datetime
    formatted_date: str
    formatted_time: str
    description: str
    code: str = "—"
    name: str = "—"
    invoice: str = "—"
    transaction_type: str = Field(
        ...,
        description="Type: opening_balance, cash_sale, collection, expense, cash_out, sale_return",
    )
    debit: float = Field(0.0, description="Cash OUT")
    credit: float = Field(0.0, description="Cash IN")
    balance: float = Field(..., description="Running Cash in Hand after transaction")


class SupplierDailyAccount(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    date: str
    previous_due: float
    purchase_amount: float
    return_amount: float
    payment_amount: float
    closing_due: float


class SupplierPrintSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    supplier_id: str
    supplier_name: str
    supplier_code: Optional[str] = None
    company_name: Optional[str] = None
    phone: Optional[str] = None
    previous_due: float = 0.0
    purchase_amount: float = 0.0
    return_amount: float = 0.0
    payment_amount: float = 0.0
    closing_due: float = 0.0
    daily_accounts: List[SupplierDailyAccount] = Field(default_factory=list)


class CashBookStockItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    product_id: str
    product_name: str
    unit: str = "pcs"
    previous_stock: float = 0.0
    purchases: float = 0.0
    sale_returns: float = 0.0
    cash_sales: float = 0.0
    due_sales: float = 0.0
    regular_sales: float = 0.0
    tracked_customer_sales: float = 0.0
    sales: float = 0.0
    stock_adjustment: float = 0.0
    closing_stock: float = 0.0


class CashBookSummary(BaseModel):
    """
    Complete Cash Book Response Payload for a selected business date or range.
    """
    model_config = ConfigDict(from_attributes=True)

    date: str
    start_date: datetime
    end_date: datetime
    timezone: str
    currency_symbol: str
    
    # Financial KPI summary cards
    previous_balance: float = Field(..., description="Opening cash before this date")
    today_cash_received: float = Field(..., description="Cash inflows during period")
    today_cash_expense: float = Field(..., description="Actual cash expenses during period (Expense module only)")
    total_expense: float = Field(0.0, description="Actual cash expenses during period (Expense module only)")
    today_cash_out: float = Field(0.0, description="Cash out withdrawals during period")
    total_cash_out: float = Field(0.0, description="Cash out withdrawals during period")
    total_purchase_paid: float = Field(0.0, description="Cash paid on purchases during period")
    total_supplier_paid: float = Field(0.0, description="Cash paid to suppliers during period")
    total_refund_paid: float = Field(0.0, description="Cash refunded on returns during period")
    cash_in_hand: float = Field(..., description="Closing cash in hand = previous + received - total_paid")
    
    total_cash_received: float = Field(..., description="Total cash received in period")
    total_cash_paid: float = Field(..., description="Total cash paid in period (all outflows: expense + cash out)")
    closing_cash_balance: float = Field(..., description="Closing cash balance")

    # Business profile info for print / branding
    company_name: Optional[str] = None
    company_address: Optional[str] = None
    company_phone: Optional[str] = None
    company_logo: Optional[str] = None

    items: List[CashBookItem] = Field(default_factory=list)
    supplier_summary: Optional[SupplierPrintSummary] = None
    tracked_customer_name: Optional[str] = None
    stock_summary: List[CashBookStockItem] = Field(default_factory=list)


CashBookSummary.model_rebuild()
