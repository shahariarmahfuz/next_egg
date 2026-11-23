from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import TimestampedBaseModel


class McpIdempotencyRecord(TimestampedBaseModel):
    """
    Stores cached responses for idempotent MCP write operations (e.g. commit_daily_batch).
    Prevents duplicate ledger/voucher creation on network retries.
    """
    __tablename__ = "mcp_idempotency_records"

    mcp_api_key_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("mcp_api_keys.id", ondelete="CASCADE"), nullable=True, index=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    operation: Mapped[str] = mapped_column(String(80), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "mcp_api_key_id",
            "operation",
            "idempotency_key",
            name="uq_mcp_idempotency_key",
        ),
    )
