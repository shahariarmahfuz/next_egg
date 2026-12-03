"""add_stock_adjustments_and_permissions

Revision ID: h0c1d2e3f4a5
Revises: g9b0c1d2e3f4
Create Date: 2026-12-03 03:00:00.000000

"""
from typing import Sequence, Union
import uuid
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision: str = "h0c1d2e3f4a5"
down_revision: Union[str, None] = "g9b0c1d2e3f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


STOCK_PERMISSIONS = [
    {
        "code": "product.stock.adjust",
        "name": "Adjust Product Stock",
        "module": "product",
        "description": "Adjust product stock with tracked adjustment row in Cash Book Print and Stock Report",
        "grant_roles": ["owner", "admin"],
    },
    {
        "code": "product.stock.direct_adjust",
        "name": "Direct Stock Adjustment (Silent)",
        "module": "product",
        "description": "Directly update closing stock without altering previous stock or showing an adjustment row",
        "grant_roles": ["owner"],
    },
]


def upgrade() -> None:
    conn = op.get_bind()
    inspector = inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "stock_adjustments" not in existing_tables:
        op.create_table(
            "stock_adjustments",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("product_id", sa.String(length=36), nullable=False),
            sa.Column("adjustment_type", sa.String(length=20), nullable=False, server_default=sa.text("'tracked'")),
            sa.Column("previous_stock", sa.Float(), nullable=False),
            sa.Column("new_stock", sa.Float(), nullable=False),
            sa.Column("quantity_change", sa.Float(), nullable=False),
            sa.Column("adjustment_date", sa.DateTime(timezone=True), nullable=False),
            sa.Column("reason", sa.String(length=200), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("created_by_user_id", sa.String(length=36), nullable=True),
            sa.Column("created_by_user_name", sa.String(length=150), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("idx_stock_adj_product_date", "stock_adjustments", ["product_id", "adjustment_date"], unique=False)
        op.create_index("idx_stock_adj_type_date", "stock_adjustments", ["adjustment_type", "adjustment_date"], unique=False)
        op.create_index(op.f("ix_stock_adjustments_product_id"), "stock_adjustments", ["product_id"], unique=False)
        op.create_index(op.f("ix_stock_adjustments_adjustment_type"), "stock_adjustments", ["adjustment_type"], unique=False)
        op.create_index(op.f("ix_stock_adjustments_adjustment_date"), "stock_adjustments", ["adjustment_date"], unique=False)

    now = datetime.now(timezone.utc)
    for perm in STOCK_PERMISSIONS:
        existing = conn.execute(
            sa.text("SELECT id FROM permissions WHERE code = :code"),
            {"code": perm["code"]},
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
                    "code": perm["code"],
                    "name": perm["name"],
                    "module": perm["module"],
                    "description": perm["description"],
                    "created_at": now,
                    "updated_at": now,
                },
            )
            for role_code in perm["grant_roles"]:
                role_row = conn.execute(
                    sa.text("SELECT id FROM roles WHERE code = :rc"),
                    {"rc": role_code},
                ).first()
                if role_row:
                    already = conn.execute(
                        sa.text("""
                            SELECT 1 FROM role_permissions
                            WHERE role_id = :role_id AND permission_id = :perm_id
                        """),
                        {"role_id": role_row[0], "perm_id": perm_id},
                    ).first()
                    if not already:
                        conn.execute(
                            sa.text("""
                                INSERT INTO role_permissions (role_id, permission_id)
                                VALUES (:role_id, :perm_id)
                            """),
                            {"role_id": role_row[0], "perm_id": perm_id},
                        )

            # Backwards compatibility: any existing role that previously had product.edit
            # keeps Normal Stock Adjustment access (never Direct Adjustment).
            if perm["code"] == "product.stock.adjust":
                edit_perm_row = conn.execute(
                    sa.text("SELECT id FROM permissions WHERE code = 'product.edit'")
                ).first()
                if edit_perm_row:
                    editor_roles = conn.execute(
                        sa.text("SELECT role_id FROM role_permissions WHERE permission_id = :eid"),
                        {"eid": edit_perm_row[0]},
                    ).all()
                    for (er_id,) in editor_roles:
                        already = conn.execute(
                            sa.text("""
                                SELECT 1 FROM role_permissions
                                WHERE role_id = :role_id AND permission_id = :perm_id
                            """),
                            {"role_id": er_id, "perm_id": perm_id},
                        ).first()
                        if not already:
                            conn.execute(
                                sa.text("""
                                    INSERT INTO role_permissions (role_id, permission_id)
                                    VALUES (:role_id, :perm_id)
                                """),
                                {"role_id": er_id, "perm_id": perm_id},
                            )


def downgrade() -> None:
    conn = op.get_bind()
    for perm in STOCK_PERMISSIONS:
        perm_row = conn.execute(
            sa.text("SELECT id FROM permissions WHERE code = :code"),
            {"code": perm["code"]},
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

    inspector = inspect(conn)
    if "stock_adjustments" in set(inspector.get_table_names()):
        op.drop_index(op.f("ix_stock_adjustments_adjustment_date"), table_name="stock_adjustments")
        op.drop_index(op.f("ix_stock_adjustments_adjustment_type"), table_name="stock_adjustments")
        op.drop_index(op.f("ix_stock_adjustments_product_id"), table_name="stock_adjustments")
        op.drop_index("idx_stock_adj_type_date", table_name="stock_adjustments")
        op.drop_index("idx_stock_adj_product_date", table_name="stock_adjustments")
        op.drop_table("stock_adjustments")
