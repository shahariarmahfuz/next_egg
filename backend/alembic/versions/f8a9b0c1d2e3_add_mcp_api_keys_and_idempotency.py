"""add_mcp_api_keys_and_idempotency

Revision ID: f8a9b0c1d2e3
Revises: e1f2a3b4c5d6
Create Date: 2026-11-23 17:10:00.000000

"""
from typing import Sequence, Union
import uuid
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision: str = "f8a9b0c1d2e3"
down_revision: Union[str, None] = "e1f2a3b4c5d6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


MCP_MANAGE_PERMISSION = {
    "code": "mcp_key.manage",
    "name": "Manage MCP & API Keys",
    "module": "mcp",
    "description": "Create, configure, disable, revoke, and monitor MCP & API keys",
}


def upgrade() -> None:
    conn = op.get_bind()
    inspector = inspect(conn)

    # 1. Add users.is_service_account safely if missing
    user_cols = {c["name"] for c in inspector.get_columns("users")}
    if "is_service_account" not in user_cols:
        op.add_column(
            "users",
            sa.Column(
                "is_service_account",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
        )
        op.create_index(
            "ix_users_is_service_account",
            "users",
            ["is_service_account"],
            unique=False,
        )

    # 2. Create mcp_api_keys table safely if missing
    existing_tables = set(inspector.get_table_names())
    if "mcp_api_keys" not in existing_tables:
        op.create_table(
            "mcp_api_keys",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("key_prefix", sa.String(length=24), nullable=False),
            sa.Column("key_hash", sa.String(length=64), nullable=False),
            sa.Column("permissions_json", sa.Text(), nullable=False),
            sa.Column("preset_code", sa.String(length=50), nullable=True),
            sa.Column(
                "is_active",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("true"),
            ),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "usage_count",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("0"),
            ),
            sa.Column("service_user_id", sa.String(length=36), nullable=False),
            sa.Column("created_by_id", sa.String(length=36), nullable=True),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["service_user_id"], ["users.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("key_hash"),
            sa.UniqueConstraint("service_user_id"),
        )
        op.create_index("ix_mcp_api_keys_key_prefix", "mcp_api_keys", ["key_prefix"], unique=False)
        op.create_index("ix_mcp_api_keys_key_hash", "mcp_api_keys", ["key_hash"], unique=True)
        op.create_index("ix_mcp_api_keys_is_active", "mcp_api_keys", ["is_active"], unique=False)
        op.create_index("ix_mcp_api_keys_service_user_id", "mcp_api_keys", ["service_user_id"], unique=True)
        op.create_index("ix_mcp_api_keys_created_by_id", "mcp_api_keys", ["created_by_id"], unique=False)

    # 3. Create mcp_idempotency_records table safely if missing
    if "mcp_idempotency_records" not in existing_tables:
        op.create_table(
            "mcp_idempotency_records",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("mcp_api_key_id", sa.String(length=36), nullable=True),
            sa.Column("idempotency_key", sa.String(length=128), nullable=False),
            sa.Column("operation", sa.String(length=80), nullable=False),
            sa.Column("request_hash", sa.String(length=64), nullable=False),
            sa.Column("response_json", sa.Text(), nullable=False),
            sa.ForeignKeyConstraint(["mcp_api_key_id"], ["mcp_api_keys.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "mcp_api_key_id",
                "operation",
                "idempotency_key",
                name="uq_mcp_idempotency_key",
            ),
        )
        op.create_index(
            "ix_mcp_idempotency_records_mcp_api_key_id",
            "mcp_idempotency_records",
            ["mcp_api_key_id"],
            unique=False,
        )

    # 4. Seed mcp_key.manage permission (Owner-only by default)
    now = datetime.now(timezone.utc)
    existing = conn.execute(
        sa.text("SELECT id FROM permissions WHERE code = :code"),
        {"code": MCP_MANAGE_PERMISSION["code"]},
    ).first()

    if not existing:
        perm_id = str(uuid.uuid4())
        conn.execute(
            sa.text("""
                INSERT INTO permissions (id, code, name, module, description, created_at, updated_at)
                VALUES (:id, :code, :name, :module, :description, :created_at, :updated_at)
            """),
            {
                "id": perm_id,
                "code": MCP_MANAGE_PERMISSION["code"],
                "name": MCP_MANAGE_PERMISSION["name"],
                "module": MCP_MANAGE_PERMISSION["module"],
                "description": MCP_MANAGE_PERMISSION["description"],
                "created_at": now,
                "updated_at": now,
            },
        )
        owner_row = conn.execute(
            sa.text("SELECT id FROM roles WHERE code = 'owner'")
        ).first()
        if owner_row:
            already_assigned = conn.execute(
                sa.text("""
                    SELECT 1 FROM role_permissions
                    WHERE role_id = :role_id AND permission_id = :perm_id
                """),
                {"role_id": owner_row[0], "perm_id": perm_id},
            ).first()
            if not already_assigned:
                conn.execute(
                    sa.text("""
                        INSERT INTO role_permissions (role_id, permission_id)
                        VALUES (:role_id, :perm_id)
                    """),
                    {"role_id": owner_row[0], "perm_id": perm_id},
                )
    else:
        conn.execute(
            sa.text("""
                UPDATE permissions
                SET name = :name, module = :module, description = :description, updated_at = :updated_at
                WHERE code = :code
            """),
            {
                "code": MCP_MANAGE_PERMISSION["code"],
                "name": MCP_MANAGE_PERMISSION["name"],
                "module": MCP_MANAGE_PERMISSION["module"],
                "description": MCP_MANAGE_PERMISSION["description"],
                "updated_at": now,
            },
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = inspect(conn)

    perm_row = conn.execute(
        sa.text("SELECT id FROM permissions WHERE code = :code"),
        {"code": MCP_MANAGE_PERMISSION["code"]},
    ).first()
    if perm_row:
        perm_id = perm_row[0]
        conn.execute(
            sa.text("DELETE FROM role_permissions WHERE permission_id = :perm_id"),
            {"perm_id": perm_id},
        )
        conn.execute(
            sa.text("DELETE FROM permissions WHERE id = :perm_id"),
            {"perm_id": perm_id},
        )

    existing_tables = set(inspector.get_table_names())
    if "mcp_idempotency_records" in existing_tables:
        op.drop_index("ix_mcp_idempotency_records_mcp_api_key_id", table_name="mcp_idempotency_records")
        op.drop_table("mcp_idempotency_records")

    if "mcp_api_keys" in existing_tables:
        op.drop_index("ix_mcp_api_keys_created_by_id", table_name="mcp_api_keys")
        op.drop_index("ix_mcp_api_keys_service_user_id", table_name="mcp_api_keys")
        op.drop_index("ix_mcp_api_keys_is_active", table_name="mcp_api_keys")
        op.drop_index("ix_mcp_api_keys_key_hash", table_name="mcp_api_keys")
        op.drop_index("ix_mcp_api_keys_key_prefix", table_name="mcp_api_keys")
        op.drop_table("mcp_api_keys")

    user_cols = {c["name"] for c in inspector.get_columns("users")}
    if "is_service_account" in user_cols:
        op.drop_index("ix_users_is_service_account", table_name="users")
        op.drop_column("users", "is_service_account")
