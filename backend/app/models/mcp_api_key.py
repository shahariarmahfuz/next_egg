from datetime import datetime
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import TimestampedBaseModel


class McpApiKey(TimestampedBaseModel):
    """
    Scoped API Key for Remote MCP Server and REST API bot access.
    Linked 1:1 with a hidden non-login service account User for clean audit attribution.
    """
    __tablename__ = "mcp_api_keys"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    key_prefix: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    permissions_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    preset_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    tool_mode: Mapped[str] = mapped_column(
        String(30), default="full", nullable=False, server_default=sa.text("'full'")
    )
    copied_from_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False, server_default=sa.text("true"), index=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    usage_count: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False, server_default=sa.text("0")
    )
    service_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, unique=True, index=True
    )
    created_by_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationships
    service_user: Mapped["User"] = relationship(
        "User", foreign_keys=[service_user_id], lazy="selectin"
    )
    created_by: Mapped["User | None"] = relationship(
        "User", foreign_keys=[created_by_id], lazy="selectin"
    )
