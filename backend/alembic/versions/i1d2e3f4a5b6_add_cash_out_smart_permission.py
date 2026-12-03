"""add_cash_out_smart_permission

Revision ID: i1d2e3f4a5b6
Revises: h0c1d2e3f4a5
Create Date: 2026-12-03 07:00:00.000000

"""
from datetime import datetime, timezone
from typing import Sequence, Union
import uuid

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "i1d2e3f4a5b6"
down_revision: Union[str, None] = "h0c1d2e3f4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


SMART_CASH_OUT_PERM = {
    "code": "cash_out.smart",
    "name": "Smart Cash Out",
    "module": "cash_out",
    "description": "Use Smart Cash Out checklist, 1-click auto-reason handover, and batch cash-out entries",
}


def upgrade() -> None:
    conn = op.get_bind()
    now = datetime.now(timezone.utc)

    existing = conn.execute(
        sa.text("SELECT id FROM permissions WHERE code = :code"),
        {"code": SMART_CASH_OUT_PERM["code"]},
    ).first()

    if existing:
        perm_id = existing[0]
    else:
        perm_id = str(uuid.uuid4())
        conn.execute(
            sa.text("""
                INSERT INTO permissions (id, code, name, module, description, created_at, updated_at)
                VALUES (:id, :code, :name, :module, :description, :created_at, :updated_at)
            """),
            {
                "id": perm_id,
                "code": SMART_CASH_OUT_PERM["code"],
                "name": SMART_CASH_OUT_PERM["name"],
                "module": SMART_CASH_OUT_PERM["module"],
                "description": SMART_CASH_OUT_PERM["description"],
                "created_at": now,
                "updated_at": now,
            },
        )

    owner_role = conn.execute(
        sa.text("SELECT id FROM roles WHERE code = 'owner'"),
    ).first()
    if owner_role:
        already = conn.execute(
            sa.text("""
                SELECT 1 FROM role_permissions
                WHERE role_id = :role_id AND permission_id = :perm_id
            """),
            {"role_id": owner_role[0], "perm_id": perm_id},
        ).first()
        if not already:
            conn.execute(
                sa.text("""
                    INSERT INTO role_permissions (role_id, permission_id)
                    VALUES (:role_id, :perm_id)
                """),
                {"role_id": owner_role[0], "perm_id": perm_id},
            )


def downgrade() -> None:
    conn = op.get_bind()
    perm = conn.execute(
        sa.text("SELECT id FROM permissions WHERE code = :code"),
        {"code": SMART_CASH_OUT_PERM["code"]},
    ).first()
    if perm:
        conn.execute(
            sa.text("DELETE FROM role_permissions WHERE permission_id = :perm_id"),
            {"perm_id": perm[0]},
        )
        conn.execute(
            sa.text("DELETE FROM permissions WHERE id = :perm_id"),
            {"perm_id": perm[0]},
        )
