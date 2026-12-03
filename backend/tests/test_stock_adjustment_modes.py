import uuid
from datetime import datetime, timezone
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.security import create_access_token, get_password_hash
from app.db.session import AsyncSessionLocal
from app.models.customer import Customer
from app.models.product import Product
from app.models.role import Role
from app.models.user import User


@pytest.mark.asyncio
async def test_stock_adjustment_tracked_vs_direct_and_rbac(async_client: AsyncClient, auth_headers: dict):
    unique = uuid.uuid4().hex[:8]
    day0_str = "2029-04-09"
    day1_str = "2029-04-10"
    day2_str = "2029-04-11"
    day1_sale_dt = datetime(2029, 4, 10, 10, 0, 0, tzinfo=timezone.utc).isoformat()
    day1_adj_dt = datetime(2029, 4, 10, 16, 0, 0, tzinfo=timezone.utc).isoformat()

    async with AsyncSessionLocal() as db:
        admin_role = (await db.execute(select(Role).where(Role.code == "admin"))).scalar_one()
        emp_role = (await db.execute(select(Role).where(Role.code == "employee"))).scalar_one()

        admin_user = User(
            username=f"adj_admin_{unique}",
            email=f"adj_admin_{unique}@test.local",
            full_name="Test Admin",
            password_hash=get_password_hash("AdminPass@2026!"),
            role_id=admin_role.id,
            status="active",
        )
        emp_user = User(
            username=f"adj_emp_{unique}",
            email=f"adj_emp_{unique}@test.local",
            full_name="Test Employee",
            password_hash=get_password_hash("EmpPass@2026!"),
            role_id=emp_role.id,
            status="active",
        )
        customer = Customer(
            customer_code=f"ADJ-CUST-{unique}",
            name=f"Adj Customer {unique}",
            opening_balance=0.0,
            current_balance=0.0,
            status="active",
        )
        prod_tracked = Product(
            product_code=f"ADJ-TRK-{unique}",
            name=f"Tracked Egg {unique}",
            unit="pcs",
            opening_stock=15.0,
            current_stock=15.0,
            opening_stock_unit_cost=10.0,
            selling_price=12.0,
            status="active",
            product_type="NORMAL",
        )
        prod_direct = Product(
            product_code=f"ADJ-DIR-{unique}",
            name=f"Direct Egg {unique}",
            unit="pcs",
            opening_stock=15.0,
            current_stock=15.0,
            opening_stock_unit_cost=10.0,
            selling_price=12.0,
            status="active",
            product_type="NORMAL",
        )
        db.add_all([admin_user, emp_user, customer, prod_tracked, prod_direct])
        await db.commit()
        await db.refresh(admin_user)
        await db.refresh(emp_user)
        await db.refresh(customer)
        await db.refresh(prod_tracked)
        await db.refresh(prod_direct)

        admin_id = admin_user.id
        emp_id = emp_user.id
        admin_role_id = admin_role.id
        cust_id = customer.id
        trk_id = prod_tracked.id
        dir_id = prod_direct.id

    admin_headers = {"Authorization": f"Bearer {create_access_token(subject=admin_id)}"}
    emp_headers = {"Authorization": f"Bearer {create_access_token(subject=emp_id)}"}

    # Ensure business timezone is UTC for deterministic date boundaries in test
    await async_client.put(
        "/api/v1/settings",
        json={"timezone": "UTC"},
        headers=auth_headers,
    )

    # Record identical Day 1 sales for both products: Cash 5 + Due 2 => stock drops 15 -> 8
    for pid in (trk_id, dir_id):
        res_cash = await async_client.post(
            "/api/v1/sales",
            headers=auth_headers,
            json={
                "customer_id": cust_id,
                "items": [{"product_id": pid, "quantity": 5, "unit_price": 12.0, "pricing_mode": "unit_price"}],
                "paid_amount": 60.0,
                "sale_date": day1_sale_dt,
            },
        )
        assert res_cash.status_code == 201, res_cash.text

        res_due = await async_client.post(
            "/api/v1/sales",
            headers=auth_headers,
            json={
                "customer_id": cust_id,
                "items": [{"product_id": pid, "quantity": 2, "unit_price": 12.0, "pricing_mode": "unit_price"}],
                "paid_amount": 0.0,
                "sale_date": day1_sale_dt,
            },
        )
        assert res_due.status_code == 201, res_due.text

    # 1. RBAC checks before adjustment
    # Employee cannot do tracked or direct adjustment
    res_emp_trk = await async_client.patch(
        f"/api/v1/products/{trk_id}/correct-stock",
        headers=emp_headers,
        json={"actual_stock": 5, "adjustment_type": "tracked", "adjustment_date": day1_adj_dt},
    )
    assert res_emp_trk.status_code == 403

    # Admin cannot do direct adjustment by default
    res_adm_dir = await async_client.patch(
        f"/api/v1/products/{dir_id}/correct-stock",
        headers=admin_headers,
        json={"actual_stock": 5, "adjustment_type": "direct", "adjustment_date": day1_adj_dt},
    )
    assert res_adm_dir.status_code == 403

    # Admin cannot grant product.stock.direct_adjust to anyone
    perms_res = await async_client.get("/api/v1/permissions", headers=auth_headers)
    assert perms_res.status_code == 200
    all_perms = perms_res.json()["data"]
    direct_perm_id = next(p["id"] for p in all_perms if p["code"] == "product.stock.direct_adjust")

    admin_role_res = await async_client.get(f"/api/v1/roles/{admin_role_id}", headers=admin_headers)
    assert admin_role_res.status_code == 200
    admin_perm_ids = [p["id"] for p in admin_role_res.json()["data"]["permissions"]]
    assert direct_perm_id not in admin_perm_ids

    res_adm_esc = await async_client.put(
        f"/api/v1/roles/{admin_role_id}/permissions",
        headers=admin_headers,
        json={"permission_ids": admin_perm_ids + [direct_perm_id]},
    )
    assert res_adm_esc.status_code == 403

    # 2. Admin performs Tracked Adjustment (8 -> 5, diff = -3)
    res_trk = await async_client.patch(
        f"/api/v1/products/{trk_id}/correct-stock",
        headers=admin_headers,
        json={
            "actual_stock": 5,
            "adjustment_type": "tracked",
            "adjustment_date": day1_adj_dt,
            "reason": "Broken eggs",
        },
    )
    assert res_trk.status_code == 200, res_trk.text
    assert res_trk.json()["data"]["current_stock"] == 5.0

    # 3. Owner performs Direct Adjustment (8 -> 5, diff = -3)
    res_dir = await async_client.patch(
        f"/api/v1/products/{dir_id}/correct-stock",
        headers=auth_headers,
        json={
            "actual_stock": 5,
            "adjustment_type": "direct",
            "adjustment_date": day1_adj_dt,
            "reason": "Owner direct adjustment",
        },
    )
    assert res_dir.status_code == 200, res_dir.text
    assert res_dir.json()["data"]["current_stock"] == 5.0

    # 4. Verify Day 1 Cash Book Stock Summary (both products!)
    cb_day1 = (await async_client.get(f"/api/v1/accounts/cash-book?target_date={day1_str}", headers=auth_headers)).json()["data"]
    stock_by_id = {st["product_id"]: st for st in cb_day1["stock_summary"]}

    trk_cb = stock_by_id[trk_id]
    assert trk_cb["previous_stock"] == 15.0
    assert trk_cb["purchases"] == 0.0
    assert trk_cb["cash_sales"] == 5.0
    assert trk_cb["due_sales"] == 2.0
    assert trk_cb["stock_adjustment"] == -3.0
    assert trk_cb["closing_stock"] == 5.0

    dir_cb = stock_by_id[dir_id]
    assert dir_cb["previous_stock"] == 15.0
    assert dir_cb["purchases"] == 0.0
    assert dir_cb["cash_sales"] == 5.0
    assert dir_cb["due_sales"] == 2.0
    assert dir_cb["stock_adjustment"] == 0.0
    assert dir_cb["closing_stock"] == 5.0

    # 5. Verify Day 1 Daily Stock Report (both products!)
    rep_trk = (
        await async_client.get(
            f"/api/v1/reports/stock?product_id={trk_id}&target_date={day1_str}&timezone=UTC",
            headers=auth_headers,
        )
    ).json()["data"]
    assert rep_trk["previous_stock"] == 15.0
    assert rep_trk["cash_sales"] == 5.0
    assert rep_trk["due_sales"] == 2.0
    assert rep_trk["stock_adjustment"] == -3.0
    assert rep_trk["remaining_stock"] == 5.0
    assert rep_trk["final_remaining_stock"] == 5.0
    assert any(m["type"] == "stock_adjustment" for m in rep_trk["movements"])

    rep_dir = (
        await async_client.get(
            f"/api/v1/reports/stock?product_id={dir_id}&target_date={day1_str}&timezone=UTC",
            headers=auth_headers,
        )
    ).json()["data"]
    assert rep_dir["previous_stock"] == 15.0
    assert rep_dir["cash_sales"] == 5.0
    assert rep_dir["due_sales"] == 2.0
    assert rep_dir["stock_adjustment"] == 0.0
    assert rep_dir["remaining_stock"] == 5.0
    assert rep_dir["final_remaining_stock"] == 5.0
    assert not any(m["type"] == "stock_adjustment" for m in rep_dir["movements"])

    # 6. Verify Day 0 (yesterday) remains untouched at 15.0
    cb_day0 = (await async_client.get(f"/api/v1/accounts/cash-book?target_date={day0_str}", headers=auth_headers)).json()["data"]
    stock_day0 = {st["product_id"]: st for st in cb_day0["stock_summary"]}
    assert stock_day0[trk_id]["closing_stock"] == 15.0
    assert stock_day0[dir_id]["closing_stock"] == 15.0

    # 7. Verify Day 2 (tomorrow) starts from 5.0
    cb_day2 = (await async_client.get(f"/api/v1/accounts/cash-book?target_date={day2_str}", headers=auth_headers)).json()["data"]
    stock_day2 = {st["product_id"]: st for st in cb_day2["stock_summary"]}
    assert stock_day2[trk_id]["previous_stock"] == 5.0
    assert stock_day2[trk_id]["closing_stock"] == 5.0
    assert stock_day2[trk_id]["stock_adjustment"] == 0.0
    assert stock_day2[dir_id]["previous_stock"] == 5.0
    assert stock_day2[dir_id]["closing_stock"] == 5.0
    assert stock_day2[dir_id]["stock_adjustment"] == 0.0

    # 8. Verify direct adjustment history is hidden from admin but visible to owner
    hist_admin = (await async_client.get(f"/api/v1/products/{dir_id}/stock-adjustments", headers=admin_headers)).json()["data"]
    assert len(hist_admin) == 0
    hist_owner = (await async_client.get(f"/api/v1/products/{dir_id}/stock-adjustments", headers=auth_headers)).json()["data"]
    assert len(hist_owner) == 1
    assert hist_owner[0]["adjustment_type"] == "direct"

    # 9. Verify Owner can grant product.stock.direct_adjust to a custom role and it works
    custom_role_res = await async_client.post(
        "/api/v1/roles",
        headers=auth_headers,
        json={"name": f"Special {unique}", "code": f"special_{unique}", "permission_ids": [direct_perm_id]},
    )
    assert custom_role_res.status_code == 201, custom_role_res.text
    custom_role_id = custom_role_res.json()["data"]["id"]

    async with AsyncSessionLocal() as db:
        spec_user = User(
            username=f"adj_spec_{unique}",
            email=f"adj_spec_{unique}@test.local",
            full_name="Granted User",
            password_hash=get_password_hash("SpecPass@2026!"),
            role_id=custom_role_id,
            status="active",
        )
        db.add(spec_user)
        await db.commit()
        await db.refresh(spec_user)
        spec_id = spec_user.id

    spec_headers = {"Authorization": f"Bearer {create_access_token(subject=spec_id)}"}
    res_spec_exhaust = await async_client.patch(
        f"/api/v1/products/{dir_id}/correct-stock",
        headers=spec_headers,
        json={"actual_stock": 0, "adjustment_type": "direct", "adjustment_date": datetime(2029, 4, 11, 12, 0, 0, tzinfo=timezone.utc).isoformat()},
    )
    assert res_spec_exhaust.status_code == 200, res_spec_exhaust.text
    assert res_spec_exhaust.json()["data"]["current_stock"] == 0.0

    # Day 2 now shows previous_stock=5.0, stock_adjustment=0.0, closing_stock=0.0 for dir_id
    cb_day2_after = (await async_client.get(f"/api/v1/accounts/cash-book?target_date={day2_str}", headers=auth_headers)).json()["data"]
    stock_day2_after = {st["product_id"]: st for st in cb_day2_after["stock_summary"]}
    assert stock_day2_after[dir_id]["previous_stock"] == 5.0
    assert stock_day2_after[dir_id]["stock_adjustment"] == 0.0
    assert stock_day2_after[dir_id]["closing_stock"] == 0.0

    # 10. Positive tracked adjustment (+4) on Day 2 for trk_id (5 -> 9) + Direct (-2) on same Day 2 (9 -> 7)
    day2_adj1_dt = datetime(2029, 4, 11, 10, 0, 0, tzinfo=timezone.utc).isoformat()
    day2_adj2_dt = datetime(2029, 4, 11, 14, 0, 0, tzinfo=timezone.utc).isoformat()
    res_pos = await async_client.patch(
        f"/api/v1/products/{trk_id}/correct-stock",
        headers=admin_headers,
        json={"actual_stock": 9, "adjustment_type": "tracked", "adjustment_date": day2_adj1_dt, "reason": "Found extra"},
    )
    assert res_pos.status_code == 200
    res_dir2 = await async_client.patch(
        f"/api/v1/products/{trk_id}/correct-stock",
        headers=auth_headers,
        json={"actual_stock": 7, "adjustment_type": "direct", "adjustment_date": day2_adj2_dt},
    )
    assert res_dir2.status_code == 200

    cb_day2_mixed = (await async_client.get(f"/api/v1/accounts/cash-book?target_date={day2_str}", headers=auth_headers)).json()["data"]
    trk_day2_mixed = {st["product_id"]: st for st in cb_day2_mixed["stock_summary"]}[trk_id]
    assert trk_day2_mixed["previous_stock"] == 5.0
    assert trk_day2_mixed["stock_adjustment"] == 4.0  # Only tracked adjustment is shown!
    assert trk_day2_mixed["closing_stock"] == 7.0

    rep_day2_mixed = (
        await async_client.get(
            f"/api/v1/reports/stock?product_id={trk_id}&target_date={day2_str}&timezone=UTC",
            headers=auth_headers,
        )
    ).json()["data"]
    assert rep_day2_mixed["previous_stock"] == 5.0
    assert rep_day2_mixed["stock_adjustment"] == 4.0
    assert rep_day2_mixed["remaining_stock"] == 7.0
    assert rep_day2_mixed["final_remaining_stock"] == 7.0

    # Clean up test users so other tests selecting any active user are unaffected
    async with AsyncSessionLocal() as db:
        for uid in (admin_id, emp_id, spec_id):
            u = await db.get(User, uid)
            if u:
                await db.delete(u)
        await db.commit()
