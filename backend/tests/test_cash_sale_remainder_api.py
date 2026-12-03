import uuid
from datetime import date, datetime, timedelta, timezone
import random
import pytest
from httpx import AsyncClient

from app.core.security import create_access_token, get_password_hash
from app.db.session import AsyncSessionLocal
from app.models.customer import Customer
from app.models.permission import Permission
from app.models.product import Product
from app.models.role import Role
from app.models.sale import Sale
from app.models.user import User
from sqlalchemy import func, select


@pytest.mark.asyncio
async def test_cash_sale_remainder_rest_endpoints_flow_and_rbac(
    async_client: AsyncClient, auth_headers: dict
):
    unique = uuid.uuid4().hex[:8]
    random_days = random.randint(2500, 18000)
    target_d = date(2028, 1, 1) + timedelta(days=random_days)
    target_str = target_d.strftime("%Y-%m-%d")
    target_dt = datetime(target_d.year, target_d.month, target_d.day, 10, 0, 0, tzinfo=timezone.utc)

    async with AsyncSessionLocal() as db:
        # Reuse existing 'নগদ বিক্রি' if already present from prior tests/seed, else create one
        existing_cash = (
            await db.execute(select(Customer).where(Customer.name == "নগদ বিক্রি"))
        ).scalar_one_or_none()
        if existing_cash:
            cash_cust = existing_cash
        else:
            cash_cust = Customer(
                customer_code=f"CASH-{unique}",
                name="নগদ বিক্রি",
                opening_balance=0.0,
                current_balance=0.0,
                status="active",
            )
            db.add(cash_cust)

        other_cust = Customer(
            customer_code=f"CRED-{unique}",
            name=f"Credit Customer {unique}",
            opening_balance=0.0,
            current_balance=0.0,
            status="active",
        )
        p_red = Product(
            product_code=f"REM-RED-{unique}",
            name=f"লাল ডিম {unique}",
            category="Eggs",
            unit="Pcs",
            opening_stock=20000.0,
            current_stock=20000.0,
            opening_stock_unit_cost=9.0,
            selling_price=11.0,
            minimum_stock=10.0,
            product_type="NORMAL",
            status="active",
        )
        p_white = Product(
            product_code=f"REM-WHT-{unique}",
            name=f"সাদা ডিম {unique}",
            category="Eggs",
            unit="Pcs",
            opening_stock=10000.0,
            current_stock=10000.0,
            opening_stock_unit_cost=8.5,
            selling_price=10.5,
            minimum_stock=10.0,
            product_type="NORMAL",
            status="active",
        )
        p_duck = Product(
            product_code=f"REM-DCK-{unique}",
            name=f"হাঁসের ডিম {unique}",
            category="Eggs",
            unit="Pcs",
            opening_stock=5000.0,
            current_stock=5000.0,
            opening_stock_unit_cost=11.0,
            selling_price=14.0,
            minimum_stock=10.0,
            product_type="NORMAL",
            status="active",
        )

        sales_view_perm = (
            await db.execute(select(Permission).where(Permission.code == "sales.view"))
        ).scalar_one()
        view_only_role = Role(
            code=f"sales_viewer_{unique}",
            name=f"sales-viewer-{unique}",
            description="No sales.create",
            permissions=[sales_view_perm],
        )
        db.add_all([other_cust, p_red, p_white, p_duck, view_only_role])
        await db.flush()

        view_only_user = User(
            full_name="View Only",
            username=f"viewer_{unique}",
            email=f"viewer_{unique}@example.com",
            password_hash=get_password_hash("TestPass123!"),
            role_id=view_only_role.id,
            roles=[view_only_role],
            status="active",
        )
        db.add(view_only_user)
        await db.commit()

        cash_cust_id = cash_cust.id
        other_cust_id = other_cust.id
        red_id = p_red.id
        white_id = p_white.id
        duck_id = p_duck.id
        viewer_headers = {"Authorization": f"Bearer {create_access_token(subject=view_only_user.id)}"}

    # 1. RBAC guard: user without sales.create gets 403
    denied_ctx = await async_client.get(
        f"/api/v1/sales/cash-remainder/context?date={target_str}",
        headers=viewer_headers,
    )
    assert denied_ctx.status_code == 403
    denied_post = await async_client.post(
        "/api/v1/sales/cash-remainder",
        headers=viewer_headers,
        json={
            "total_quantity": 100,
            "total_amount": 1000,
            "known_items": [],
            "remainder_product_id": red_id,
            "date": target_str,
            "dry_run": True,
        },
    )
    assert denied_post.status_code == 403

    # 2. Seed an earlier partial cash sale to 'নগদ বিক্রি' AND a credit sale to another customer on target_d
    early_cash = await async_client.post(
        "/api/v1/sales",
        headers=auth_headers,
        json={
            "customer_id": cash_cust_id,
            "sale_date": target_dt.isoformat(),
            "paid_amount": 6260.0,
            "items": [
                {"product_id": duck_id, "quantity": 20, "unit_price": 0, "total_price": 260.0, "pricing_mode": "total_price"},
                {"product_id": white_id, "quantity": 100, "unit_price": 0, "total_price": 1000.0, "pricing_mode": "total_price"},
                {"product_id": red_id, "quantity": 500, "unit_price": 0, "total_price": 5000.0, "pricing_mode": "total_price"},
            ],
        },
    )
    assert early_cash.status_code == 201, early_cash.text

    other_sale = await async_client.post(
        "/api/v1/sales",
        headers=auth_headers,
        json={
            "customer_id": other_cust_id,
            "sale_date": target_dt.isoformat(),
            "paid_amount": 0.0,
            "items": [
                {"product_id": red_id, "quantity": 1000, "unit_price": 11.0, "total_price": 11000.0, "pricing_mode": "unit_price"},
            ],
        },
    )
    assert other_sale.status_code == 201, other_sale.text

    # 3. Context endpoint resolves default 'নগদ বিক্রি' and returns ONLY cash_cust entries (ignores credit customer's 1000 pcs)
    ctx_res = await async_client.get(
        f"/api/v1/sales/cash-remainder/context?date={target_str}",
        headers=auth_headers,
    )
    assert ctx_res.status_code == 200, ctx_res.text
    ctx_data = ctx_res.json()["data"]
    assert ctx_data["date"] == target_str
    assert ctx_data["customer"]["id"] == cash_cust_id
    entered_by_pid = {row["product_id"]: row for row in ctx_data["already_entered_today"]}
    assert entered_by_pid[duck_id]["quantity"] == 20.0
    assert entered_by_pid[white_id]["quantity"] == 100.0
    assert entered_by_pid[red_id]["quantity"] == 500.0

    # 4. Clarification response when neither total_amount nor remainder_unit_price is provided
    clarify_res = await async_client.post(
        "/api/v1/sales/cash-remainder",
        headers=auth_headers,
        json={
            "total_quantity": 6827,
            "known_items": [
                {"product_id": duck_id, "quantity": 76, "total_price": 987},
                {"product_id": white_id, "quantity": 698, "total_price": 6926},
            ],
            "remainder_product_id": red_id,
            "customer_id": cash_cust_id,
            "date": target_str,
            "dry_run": True,
        },
    )
    assert clarify_res.status_code == 200, clarify_res.text
    clarify_data = clarify_res.json()["data"]
    assert clarify_data["needs_clarification"] is True
    assert clarify_data["computed_remainder_quantity"] == 6053.0

    # 5. Dry-run preview subtracts already-entered (20+100+500 = 620 pcs, 6260 tk) -> leaves 62183 tk
    base_payload = {
        "total_quantity": 6827,
        "total_amount": 68443.0,
        "known_items": [
            {"product_id": duck_id, "quantity": 76, "total_price": 987},
            {"product_id": white_id, "quantity": 698, "total_price": 6926},
        ],
        "remainder_product_id": red_id,
        "customer_id": cash_cust_id,
        "date": target_str,
        "subtract_existing_today": True,
    }
    dry_res = await async_client.post(
        "/api/v1/sales/cash-remainder",
        headers=auth_headers,
        json={**base_payload, "dry_run": True},
    )
    assert dry_res.status_code == 200, dry_res.text
    dry_data = dry_res.json()["data"]
    assert dry_data["dry_run"] is True
    assert dry_data["ready_to_commit"] is True
    assert dry_data["new_sale_grand_total"] == 62183.0
    delta_preview = {x["product_id"]: x for x in dry_data["new_items_to_add"]}
    assert delta_preview[duck_id]["quantity"] == 56.0
    assert delta_preview[white_id]["quantity"] == 598.0
    assert delta_preview[red_id]["quantity"] == 5553.0

    # Verify dry_run wrote no extra sales
    async with AsyncSessionLocal() as db:
        day_start = datetime(target_d.year, target_d.month, target_d.day, 0, 0, 0, tzinfo=timezone.utc)
        day_end = datetime(target_d.year, target_d.month, target_d.day, 23, 59, 59, tzinfo=timezone.utc)
        cash_sale_count = (
            await db.execute(
                select(func.count(Sale.id)).where(
                    Sale.customer_id == cash_cust_id,
                    Sale.sale_date >= day_start,
                    Sale.sale_date <= day_end,
                )
            )
        ).scalar()
        assert cash_sale_count == 1

    # 6. Commit remainder sale (dry_run=False)
    commit_res = await async_client.post(
        "/api/v1/sales/cash-remainder",
        headers=auth_headers,
        json={**base_payload, "dry_run": False},
    )
    assert commit_res.status_code == 200, commit_res.text
    com_data = commit_res.json()["data"]
    assert com_data["committed"] is True
    assert com_data["sale"]["grand_total"] == 62183.0
    assert com_data["sale"]["paid_amount"] == 62183.0
    assert com_data["sale"]["due_amount"] == 0.0
    assert com_data["sale"]["payment_status"] == "paid"

    # 7. Calling again with identical day totals returns already_up_to_date without creating a 3rd cash sale
    again_res = await async_client.post(
        "/api/v1/sales/cash-remainder",
        headers=auth_headers,
        json={**base_payload, "dry_run": False},
    )
    assert again_res.status_code == 200, again_res.text
    assert again_res.json()["data"]["already_up_to_date"] is True

    # 8. Duplicate product in known_items & remainder_product -> 400
    dup_res = await async_client.post(
        "/api/v1/sales/cash-remainder",
        headers=auth_headers,
        json={
            "total_quantity": 100,
            "remainder_unit_price": 10.0,
            "known_items": [{"product_id": red_id, "quantity": 10, "total_price": 100}],
            "remainder_product_id": red_id,
            "customer_id": cash_cust_id,
            "date": target_str,
            "dry_run": True,
        },
    )
    assert dup_res.status_code == 400

    # 9. Remainder unit price mode without subtracting earlier entries (use next day)
    next_day_str = (target_d + timedelta(days=1)).strftime("%Y-%m-%d")
    rate_res = await async_client.post(
        "/api/v1/sales/cash-remainder",
        headers=auth_headers,
        json={
            "total_quantity": 300,
            "remainder_unit_price": 10.5,
            "known_items": [{"product_id": duck_id, "quantity": 50, "unit_price": 14.0}],
            "remainder_product_id": red_id,
            "customer_id": cash_cust_id,
            "date": next_day_str,
            "subtract_existing_today": True,
            "dry_run": False,
        },
    )
    assert rate_res.status_code == 200, rate_res.text
    rate_data = rate_res.json()["data"]
    assert rate_data["committed"] is True
    # 50*14 = 700 + (300-50=250)*10.5 = 2625 -> 3325.00
    assert rate_data["sale"]["grand_total"] == 3325.0
