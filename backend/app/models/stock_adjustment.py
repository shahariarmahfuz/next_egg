from datetime import datetime, timezone
from typing import Optional
from sqlalchemy import DateTime, Float, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.models.base import TimestampedBaseModel


class StockAdjustment(TimestampedBaseModel):
    """
    Date-stamped Product Stock Adjustment record supporting two visibility modes:
    - "tracked": Visible as an Adjust (+/-) line in Cash Book Print and Daily Stock Report.
    - "direct": Owner-controlled silent closing stock update (no Adjust line shown; Previous Stock unchanged).
    """

    __tablename__ = "stock_adjustments"

    product_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    adjustment_type: Mapped[str] = mapped_column(
        String(20), default="tracked", nullable=False, index=True
    )  # "tracked" | "direct"

    previous_stock: Mapped[float] = mapped_column(Float, nullable=False)
    new_stock: Mapped[float] = mapped_column(Float, nullable=False)
    quantity_change: Mapped[float] = mapped_column(Float, nullable=False)

    adjustment_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True
    )
    reason: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    created_by_user_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    created_by_user_name: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)

    product = relationship("Product", lazy="selectin")

    __table_args__ = (
        Index("idx_stock_adj_product_date", "product_id", "adjustment_date"),
        Index("idx_stock_adj_type_date", "adjustment_type", "adjustment_date"),
    )
