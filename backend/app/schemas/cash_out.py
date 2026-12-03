from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator


class CashOutBase(BaseModel):
    amount: float = Field(..., gt=0, description="Amount taken out in cash (must be > 0)")
    cash_out_date: datetime = Field(..., description="Date and time when cash was withdrawn")
    reason: str = Field(..., min_length=1, max_length=255, description="Reason for cash out (e.g. Owner Withdrawal)")
    notes: Optional[str] = Field(None, description="Additional notes")
    note: Optional[str] = Field(None, description="Alias for notes")

    @model_validator(mode="after")
    def sync_note_fields(self):
        val = self.notes if self.notes is not None else self.note
        if val is not None:
            self.notes = val
            self.note = val
        return self


class CashOutCreate(CashOutBase):
    pass


class CashOutUpdate(BaseModel):
    amount: Optional[float] = Field(None, gt=0, description="Amount taken out in cash (must be > 0)")
    cash_out_date: Optional[datetime] = Field(None, description="Date and time when cash was withdrawn")
    reason: Optional[str] = Field(None, min_length=1, max_length=255, description="Reason for cash out")
    notes: Optional[str] = Field(None, description="Additional notes")
    note: Optional[str] = Field(None, description="Alias for notes")

    @model_validator(mode="after")
    def sync_note_fields(self):
        val = self.notes if self.notes is not None else self.note
        if val is not None:
            self.notes = val
            self.note = val
        return self


class CashOutResponse(CashOutBase):
    model_config = ConfigDict(from_attributes=True)

    id: str
    cash_out_no: str
    created_by_id: str
    created_at: datetime
    updated_at: datetime
    created_by_name: Optional[str] = None


class SmartCashOutItemRequest(BaseModel):
    source_type: Literal["customer_collection", "cash_sale", "other"] = Field(
        ..., description="Handover source: customer_collection, cash_sale, or other"
    )
    customer_id: Optional[str] = Field(
        None, description="Customer UUID when source_type is customer_collection"
    )
    amount: Optional[float] = Field(
        None, gt=0, description="Cash out amount (optional for customer_collection/cash_sale; auto-fills pending amount)"
    )
    reason: Optional[str] = Field(
        None, max_length=255, description="Custom reason; auto-generated in Bengali if omitted"
    )
    notes: Optional[str] = None


class SmartCashOutBatchRequest(BaseModel):
    date: Optional[str] = Field(
        None, description="Business date (YYYY-MM-DD or today/yesterday; defaults to today)"
    )
    cash_out_date: Optional[datetime] = None
    reason_style: Literal["with_amount", "short"] = Field(
        "with_amount",
        description="with_amount -> '<Name> এর <amount> টাকা জমা', short -> '<Name> এর টাকা জমা'",
    )
    items: List[SmartCashOutItemRequest] = Field(
        ..., min_length=1, max_length=100, description="One or more smart cash-out items to record"
    )


class SmartCashOutCreatedItem(BaseModel):
    cash_out: CashOutResponse
    source_type: str
    customer_id: Optional[str] = None
    customer_name: Optional[str] = None
    warning: Optional[str] = None


class SmartCashOutBatchResponse(BaseModel):
    date: str
    created_count: int
    total_amount: float
    items: List[SmartCashOutCreatedItem]


class SmartCashOutCashSaleSummary(BaseModel):
    total_cash_sales: float
    cashed_out_amount: float
    pending_amount: float
    cash_outs: List[Dict[str, Any]] = Field(default_factory=list)


class SmartCashOutCustomerRow(BaseModel):
    customer_id: str
    customer_name: str
    physical_page_number: Optional[str] = None
    collected_amount: float
    cash_collected: float
    non_cash_collected: float
    cashed_out_amount: float
    pending_amount: float
    cash_pending_amount: float
    collections: List[Dict[str, Any]] = Field(default_factory=list)
    cash_outs: List[Dict[str, Any]] = Field(default_factory=list)


class SmartCashOutStatusSummary(BaseModel):
    customers_collected_count: int
    cashed_out_count: int
    partially_cashed_out_count: int
    not_cashed_out_count: int
    total_collected: float
    total_cash_collected: float
    total_cashed_out_from_collections: float
    total_pending_cash_out: float
    total_all_cash_outs: float


class SmartCashOutStatusResponse(BaseModel):
    date: str
    summary: SmartCashOutStatusSummary
    cash_sale_summary: SmartCashOutCashSaleSummary
    cashed_out: List[SmartCashOutCustomerRow] = Field(default_factory=list)
    partially_cashed_out: List[SmartCashOutCustomerRow] = Field(default_factory=list)
    not_cashed_out: List[SmartCashOutCustomerRow] = Field(default_factory=list)
    other_cash_outs: List[Dict[str, Any]] = Field(default_factory=list)
