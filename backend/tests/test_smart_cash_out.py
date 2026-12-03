import random
import uuid
from datetime import date, datetime, timedelta, timezone
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.security import create_access_token, get_password_hash
from app.db.session import AsyncSessionLocal
from app.models.customer import Customer
from app.models.customer_collection import CustomerCollection
from app.models.permission import Permission
from app.models.product import Product
from app.models.role import Role
from app.models.user import User


@pytest.mark.asyncio
async def test_smart_cash_out_rbac_isolation_batch_and_status(
    async_client: AsyncClient, auth_headers: dict
):
    unique = uuid.uuid4().hex[:8]
    random_days = random.randint(2500, 18000)
    target_d = date(2028, 2, 1) + timedelta(days=random_days)
    target_str = target_d.strftime("%Y-%m-%d")
    target_dt = datetime(target_d.year, target_d.month, target_d.day, 10, 0, 0, tzinfo=timezone.utc)

    async with AsyncSessionLocal() as db:
        admin_role = (await db.execute(select(Role).where(Role.code == "admin"))).scalar_one()
        cash_book_perm = (
            await db.execute(select(Permission).where(Permission.code == "accounts.cash_book.view"))
        ).scalar_one()
        col_create_perm = (
            await db.execute(select(Permission).where(Permission.code == "collection.create"))
        ).scalar_one()
        sales_create_perm = (
            await db.execute(select(Permission).where(Permission.code == "sales.create"))
        ).scalar_one()
        smart_perm = (
            await db.execute(select(Permission).where(Permission.code == "cash_out.smart"))
        ).scalar_one()

        assert smart_perm.code not in {p.code for p in admin_role.permissions}

        cash_only_role = Role(
            code=f"cash_only_{unique}",
            name=f"Cash Only {unique}",
            description="Only manual Cash Out",
            permissions=[cash_book_perm, col_create_perm, sales_create_perm],
        )
        smart_role = Role(
            code=f"smart_role_{unique}",
            name=f"Smart Operator {unique}",
            description="Custom role later granted cash_out.smart by owner",
            permissions=[cash_book_perm],
        )
        db.add_all([cash_only_role, smart_role])
        await db.flush()

        admin_user = User(
            username=f"sc_admin_{unique}",
            email=f"sc_admin_{unique}@test.local",
            full_name="SC Admin",
            password_hash=get_password_hash("AdminPass@2026!"),
            role_id=admin_role.id,
            status="active",
        )
        cash_only_user = User(
            username=f"sc_cashonly_{unique}",
            email=f"sc_cashonly_{unique}@test.local",
            full_name="SC Manual User",
            password_hash=get_password_hash("ManualPass@2026!"),
            role_id=cash_only_role.id,
            status="active",
        )
        op_user = User(
            username=f"sc_op_{unique}",
            email=f"sc_op_{unique}@test.local",
            full_name="SC Operator",
            password_hash=get_password_hash("OpPass@2026!"),
            role_id=smart_role.id,
            status="active",
        )

        c_baten = Customer(
            customer_code=f"SC-BATEN-{unique}",
            name=f"বাতেন {unique}",
            physical_page_number="12",
            opening_balance=30000.0,
            current_balance=30000.0,
            status="active",
        )
        c_karim = Customer(
            customer_code=f"SC-KARIM-{unique}",
            name=f"করিম {unique}",
            opening_balance=15000.0,
            current_balance=15000.0,
            status="active",
        )
        c_bkash = Customer(
            customer_code=f"SC-BK-{unique}",
            name=f"ননক্যাশ {unique}",
            opening_balance=5000.0,
            current_balance=5000.0,
            status="active",
        )
        prod = Product(
            product_code=f"SC-PROD-{unique}",
            name=f"লাল ডিম {unique}",
            unit="Pcs",
            opening_stock=500.0,
            current_stock=500.0,
            opening_stock_unit_cost=9.0,
            selling_price=11.0,
            product_type="NORMAL",
            status="active",
        )
        db.add_all([admin_user, cash_only_user, op_user, c_baten, c_karim, c_bkash, prod])
        await db.commit()

        admin_headers = {"Authorization": f"Bearer {create_access_token(subject=admin_user.id)}"}
        cash_only_headers = {"Authorization": f"Bearer {create_access_token(subject=cash_only_user.id)}"}
        op_headers = {"Authorization": f"Bearer {create_access_token(subject=op_user.id)}"}
        smart_perm_id = smart_perm.id
        cash_only_role_id = cash_only_role.id
        smart_role_id = smart_role.id
        cash_book_perm_id = cash_book_perm.id
        baten_id, karim_id, bkash_id = c_baten.id, c_karim.id, c_bkash.id
        baten_name, karim_name = c_baten.name, c_karim.name
        prod_id = prod.id

    # 1. Admin & manual-only user are blocked from Smart Cash Out endpoints (403)
    for hdrs in (admin_headers, cash_only_headers, op_headers):
        r_st = await async_client.get(
            f"/api/v1/accounts/cash-out/smart-status?date={target_str}",
            headers=hdrs,
        )
        assert r_st.status_code == 403
        r_post = await async_client.post(
            "/api/v1/accounts/cash-out/smart",
            headers=hdrs,
            json={
                "date": target_str,
                "items": [{"source_type": "customer_collection", "customer_id": baten_id, "amount": 100}],
            },
        )
        assert r_post.status_code == 403

    # Manual user STILL creates normal manual cash out without issue
    manual_co = await async_client.post(
        "/api/v1/accounts/cash-out",
        headers=cash_only_headers,
        json={
            "amount": 500.0,
            "cash_out_date": target_dt.isoformat(),
            "reason": "Office Petty Withdrawal",
        },
    )
    assert manual_co.status_code == 201, manual_co.text

    # 2. Admin CANNOT grant cash_out.smart via roles API (OWNER_ONLY_PERMISSION_CODES)
    admin_grant = await async_client.put(
        f"/api/v1/roles/{cash_only_role_id}/permissions",
        headers=admin_headers,
        json={"permission_ids": [cash_book_perm_id, smart_perm_id]},
    )
    assert admin_grant.status_code == 403

    # 3. Owner grants cash_out.smart to custom op_user role
    owner_grant = await async_client.put(
        f"/api/v1/roles/{smart_role_id}/permissions",
        headers=auth_headers,
        json={"permission_ids": [cash_book_perm_id, smart_perm_id]},
    )
    assert owner_grant.status_code == 200, owner_grant.text

    # 4. Seed day collections + cash sale
    async with AsyncSessionLocal() as db:
        db.add_all([
            CustomerCollection(
                collection_no=f"COL-1-{unique}",
                customer_id=baten_id,
                user_id=cash_only_user.id,
                amount=20000.0,
                collection_date=target_dt,
                payment_method="cash",
            ),
            CustomerCollection(
                collection_no=f"COL-2-{unique}",
                customer_id=karim_id,
                user_id=cash_only_user.id,
                amount=15000.0,
                collection_date=target_dt,
                payment_method="cash",
            ),
            CustomerCollection(
                collection_no=f"COL-3-{unique}",
                customer_id=bkash_id,
                user_id=cash_only_user.id,
                amount=4000.0,
                collection_date=target_dt,
                payment_method="mobile_wallet",
            ),
        ])
        await db.commit()

    sale_res = await async_client.post(
        "/api/v1/sales",
        headers=auth_headers,
        json={
            "customer_id": karim_id,
            "sale_date": target_dt.isoformat(),
            "paid_amount": 3300.0,
            "items": [
                {"product_id": prod_id, "quantity": 300, "unit_price": 11.0, "total_price": 3300.0, "pricing_mode": "unit_price"},
            ],
        },
    )
    assert sale_res.status_code == 201, sale_res.text

    # 5. Granted op_user queries smart-status -> sees 3 pending + cash_sale_summary
    st_res = await async_client.get(
        f"/api/v1/accounts/cash-out/smart-status?date={target_str}",
        headers=op_headers,
    )
    assert st_res.status_code == 200, st_res.text
    st_data = st_res.json()["data"]
    assert st_data["summary"]["not_cashed_out_count"] == 3
    assert st_data["cash_sale_summary"]["total_cash_sales"] == 3300.0
    assert st_data["cash_sale_summary"]["pending_amount"] == 3300.0

    bkash_row = next(r for r in st_data["not_cashed_out"] if r["customer_id"] == bkash_id)
    assert bkash_row["non_cash_collected"] == 4000.0
    assert bkash_row["cash_pending_amount"] == 0.0
    assert bkash_row["pending_amount"] == 4000.0

    # 6. Partial single smart cash out with short reason style ('<Name> এর টাকা জমা')
    partial_res = await async_client.post(
        "/api/v1/accounts/cash-out/smart",
        headers=op_headers,
        json={
            "date": target_str,
            "reason_style": "short",
            "items": [
                {"source_type": "customer_collection", "customer_id": karim_id, "amount": 5000.0},
            ],
        },
    )
    assert partial_res.status_code == 201, partial_res.text
    p_item = partial_res.json()["data"]["items"][0]
    assert p_item["cash_out"]["reason"] == f"{karim_name} এর টাকা জমা"

    # Check partial status
    st2 = (
        await async_client.get(f"/api/v1/accounts/cash-out/smart-status?date={target_str}", headers=op_headers)
    ).json()["data"]
    assert len(st2["partially_cashed_out"]) == 1
    assert st2["partially_cashed_out"][0]["customer_id"] == karim_id
    assert st2["partially_cashed_out"][0]["pending_amount"] == 10000.0

    # 7. Batch handover: Baten full auto-amount + Karim remaining + Cash Sale -> with_amount format
    batch_res = await async_client.post(
        "/api/v1/accounts/cash-out/smart",
        headers=op_headers,
        json={
            "date": target_str,
            "reason_style": "with_amount",
            "items": [
                {"source_type": "customer_collection", "customer_id": baten_id},
                {"source_type": "customer_collection", "customer_id": karim_id},
                {"source_type": "cash_sale", "amount": 3300.0},
            ],
        },
    )
    assert batch_res.status_code == 201, batch_res.text
    b_data = batch_res.json()["data"]
    assert b_data["created_count"] == 3
    assert b_data["total_amount"] == 33300.0
    assert b_data["items"][0]["cash_out"]["amount"] == 20000.0
    assert b_data["items"][0]["cash_out"]["reason"] == f"{baten_name} এর 20000 টাকা জমা"
    assert b_data["items"][1]["cash_out"]["amount"] == 10000.0
    assert b_data["items"][1]["warning"] is not None  # Karim already had 5000 cashed out
    assert b_data["items"][2]["cash_out"]["reason"] == "নগদ বিক্রি এর টাকা জমা"
    baten_co_id = b_data["items"][0]["cash_out"]["id"]

    # 8. Status now shows Baten & Karim cashed_out, Cash Sales pending == 0
    st3 = (
        await async_client.get(f"/api/v1/accounts/cash-out/smart-status?date={target_str}", headers=op_headers)
    ).json()["data"]
    assert {r["customer_id"] for r in st3["cashed_out"]} == {baten_id, karim_id}
    assert st3["cash_sale_summary"]["pending_amount"] == 0.0

    # 9. Deleting Baten's cash out reverts Baten cleanly back to not_cashed_out
    del_res = await async_client.delete(f"/api/v1/accounts/cash-out/{baten_co_id}", headers=auth_headers)
    assert del_res.status_code == 200
    st4 = (
        await async_client.get(f"/api/v1/accounts/cash-out/smart-status?date={target_str}", headers=op_headers)
    ).json()["data"]
    assert any(r["customer_id"] == baten_id for r in st4["not_cashed_out"])

    # 10. Revoking cash_out.smart removes operator access immediately
    revoke_res = await async_client.put(
        f"/api/v1/roles/{smart_role_id}/permissions",
        headers=auth_headers,
        json={"permission_ids": [cash_book_perm_id]},
    )
    assert revoke_res.status_code == 200
    denied_again = await async_client.get(
        f"/api/v1/accounts/cash-out/smart-status?date={target_str}",
        headers=op_headers,
    )
    assert denied_again.status_code == 403
