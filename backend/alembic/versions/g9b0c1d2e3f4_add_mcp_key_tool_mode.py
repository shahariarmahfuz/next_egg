"""add_mcp_key_tool_mode

Revision ID: g9b0c1d2e3f4
Revises: f8a9b0c1d2e3
Create Date: 2026-11-28 15:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision: str = "g9b0c1d2e3f4"
down_revision: Union[str, None] = "f8a9b0c1d2e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = inspect(conn)

    if "mcp_api_keys" not in set(inspector.get_table_names()):
        return

    cols = {c["name"] for c in inspector.get_columns("mcp_api_keys")}
    if "tool_mode" not in cols:
        op.add_column(
            "mcp_api_keys",
            sa.Column(
                "tool_mode",
                sa.String(length=30),
                nullable=False,
                server_default=sa.text("'full'"),
            ),
        )
    if "copied_from_user_id" not in cols:
        op.add_column(
            "mcp_api_keys",
            sa.Column("copied_from_user_id", sa.String(length=36), nullable=True),
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = inspect(conn)

    if "mcp_api_keys" not in set(inspector.get_table_names()):
        return

    cols = {c["name"] for c in inspector.get_columns("mcp_api_keys")}
    if "copied_from_user_id" in cols:
        op.drop_column("mcp_api_keys", "copied_from_user_id")
    if "tool_mode" in cols:
        op.drop_column("mcp_api_keys", "tool_mode")
