import importlib.util
import json
import uuid
import zoneinfo
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, func, inspect as sa_inspect, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token
from app.db.seed import seed_initial_data
from app.dependencies.db import get_db
from app.main import create_app
from app.mcp.permissions import FORBIDDEN_MCP_PERMISSION_CODES
from app.models.base import Base
from app.models.customer import Customer
from app.models.expense import ExpenseCategory
from app.models.mcp_api_key import McpApiKey
from app.models.product import Product
from app.models.role import Role
from app.models.sale import Sale
from app.models.user import User
from app.services.role_service import OWNER_ONLY_PERMISSION_CODES


@pytest_asyncio.fixture
async def mcp_env():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )

    async with session_factory() as db:
        await seed_initial_data(db)

        owner = (await db.execute(select(User).where(User.username == "owner"))).scalar_one()
        admin = (await db.execute(select(User).where(User.username == "admin"))).scalar_one()
        emp_role = (await db.execute(select(Role).where(Role.code == "employee"))).scalar_one()
        admin_role = (await db.execute(select(Role).where(Role.code == "admin"))).scalar_one()

        from app.core.security import get_password_hash

        emp_user = User(
            id=str(uuid.uuid4()),
            full_name="Staff User",
            username="staff_test",
            email="staff@test.com",
            password_hash=get_password_hash("Staff@2026!"),
            role_id=emp_role.id,
            status="active",
            is_service_account=False,
        )
        db.add(emp_user)

        # Seed Customers (including physical page number and ambiguous pair)
        c1 = Customer(
            id=str(uuid.uuid4()),
            customer_code="CUST-00001",
            name="Karim Store",
            phone="01711111111",
            physical_page_number="12",
            opening_balance=1000.0,
            current_balance=1000.0,
            status="active",
        )
        c2 = Customer(
            id=str(uuid.uuid4()),
            customer_code="CUST-00002",
            name="Rahim Traders",
            phone="01722222222",
            physical_page_number="25",
            opening_balance=500.0,
            current_balance=500.0,
            status="active",
        )
        c3 = Customer(
            id=str(uuid.uuid4()),
            customer_code="CUST-00003",
            name="Rahim Enterprise",
            phone="01733333333",
            physical_page_number="26",
            opening_balance=0.0,
            current_balance=0.0,
            status="active",
        )
        p1 = Product(
            id=str(uuid.uuid4()),
            product_code="PROD-00001",
            name="Red Egg Crate",
            category="Eggs",
            unit="tray",
            opening_stock=500.0,
            current_stock=500.0,
            opening_stock_unit_cost=300.0,
            selling_price=350.0,
            minimum_stock=20.0,
            product_type="NORMAL",
            status="active",
        )
        db.add_all([c1, c2, c3, p1])
        await db.commit()

    app = create_app()

    async def override_get_db():
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = override_get_db

    owner_headers = {"Authorization": f"Bearer {create_access_token(owner.id)}"}
    admin_headers = {"Authorization": f"Bearer {create_access_token(admin.id)}"}
    emp_headers = {"Authorization": f"Bearer {create_access_token(emp_user.id)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield {
            "client": client,
            "session_factory": session_factory,
            "owner": owner,
            "admin": admin,
            "employee": emp_user,
            "admin_role": admin_role,
            "owner_headers": owner_headers,
            "admin_headers": admin_headers,
            "emp_headers": emp_headers,
            "c1": c1,
            "c2": c2,
            "c3": c3,
            "p1": p1,
        }

    await engine.dispose()


async def _mcp_call(
    client: AsyncClient,
    api_key: str,
    method: str,
    params: dict | None = None,
    req_id: int = 1,
    query_params: str = "",
    extra_headers: dict | None = None,
):
    body = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        body["params"] = params
    headers = {"Authorization": f"Bearer {api_key}"}
    if extra_headers:
        headers.update(extra_headers)
    return await client.post(
        f"/api/v1/mcp{query_params}",
        headers=headers,
        json=body,
    )


@pytest.mark.asyncio
async def test_mcp_key_governance_lifecycle_and_actor_isolation(mcp_env):
    client = mcp_env["client"]
    owner_headers = mcp_env["owner_headers"]
    admin_headers = mcp_env["admin_headers"]
    emp_headers = mcp_env["emp_headers"]
    admin_role = mcp_env["admin_role"]
    session_factory = mcp_env["session_factory"]

    # 1. Admin and Employee cannot access /mcp-keys by default
    assert (await client.get("/api/v1/mcp-keys", headers=admin_headers)).status_code == 403
    assert (await client.get("/api/v1/mcp-keys", headers=emp_headers)).status_code == 403

    # 2. Admin cannot self-grant mcp_key.manage via /roles/{id}/permissions
    perms_res = await client.get("/api/v1/permissions", headers=owner_headers)
    assert perms_res.status_code == 200
    all_perms = perms_res.json()["data"]
    mcp_manage_perm = next(p for p in all_perms if p["code"] == "mcp_key.manage")
    ledger_summary_perm = next(p for p in all_perms if p["code"] == "customer.ledger.summary.view")

    existing_admin_perm_ids = [
        p["id"]
        for p in (await client.get(f"/api/v1/roles/{admin_role.id}", headers=owner_headers)).json()["data"]["permissions"]
    ]
    self_grant = await client.put(
        f"/api/v1/roles/{admin_role.id}/permissions",
        headers=admin_headers,
        json={"permission_ids": existing_admin_perm_ids + [mcp_manage_perm["id"]]},
    )
    assert self_grant.status_code == 403

    # 3. Forbidden permissions rejected on key creation
    bad_create = await client.post(
        "/api/v1/mcp-keys",
        headers=owner_headers,
        json={"name": "Bad Key", "permissions": ["user.view", "customer.balance.adjust", "mcp_key.manage"]},
    )
    assert bad_create.status_code == 400

    # 4. Owner delegates mcp_key.manage to Admin -> Admin can create keys, but cannot grant Owner-only perms
    grant_res = await client.put(
        f"/api/v1/roles/{admin_role.id}/permissions",
        headers=owner_headers,
        json={"permission_ids": existing_admin_perm_ids + [mcp_manage_perm["id"]]},
    )
    assert grant_res.status_code == 200

    admin_escalate = await client.post(
        "/api/v1/mcp-keys",
        headers=admin_headers,
        json={"name": "Sneaky Key", "permissions": ["customer.view", "customer.ledger.summary.view"]},
    )
    assert admin_escalate.status_code == 403

    admin_ok = await client.post(
        "/api/v1/mcp-keys",
        headers=admin_headers,
        json={"name": "Admin Delegated Key", "preset_code": "read_only"},
    )
    assert admin_ok.status_code == 201
    admin_key_data = admin_ok.json()["data"]
    raw_secret = admin_key_data["raw_api_key"]
    key_id = admin_key_data["key"]["id"]
    service_user_id = admin_key_data["key"]["service_user_id"]
    assert raw_secret.startswith("egg_mcp_")
    assert admin_key_data["key"]["service_user_name"] == "MCP: Admin Delegated Key"

    # 5. Hidden service account is excluded from /users and cannot log in
    users_res = await client.get("/api/v1/users", headers=owner_headers)
    assert users_res.status_code == 200
    usernames = {u["id"] for u in users_res.json()["data"]["items"]}
    assert service_user_id not in usernames

    async with session_factory() as db:
        bot_user = (await db.execute(select(User).where(User.id == service_user_id))).scalar_one()
        assert bot_user.is_service_account is True
        bot_username = bot_user.username

    bot_login = await client.post(
        "/api/v1/auth/login",
        json={"username": bot_username, "password": "anything"},
    )
    assert bot_login.status_code == 401

    # 6. Disable -> 401, Enable -> 200
    dis_res = await client.put(
        f"/api/v1/mcp-keys/{key_id}",
        headers=owner_headers,
        json={"is_active": False},
    )
    assert dis_res.status_code == 200
    assert (await _mcp_call(client, raw_secret, "ping")).status_code == 401

    en_res = await client.put(
        f"/api/v1/mcp-keys/{key_id}",
        headers=owner_headers,
        json={"is_active": True},
    )
    assert en_res.status_code == 200
    assert (await _mcp_call(client, raw_secret, "ping")).status_code == 200

    # 7. Rotate -> old fails (401), new works (200)
    rot_res = await client.post(f"/api/v1/mcp-keys/{key_id}/rotate", headers=owner_headers)
    assert rot_res.status_code == 200
    new_secret = rot_res.json()["data"]["raw_api_key"]
    assert new_secret != raw_secret
    assert (await _mcp_call(client, raw_secret, "ping")).status_code == 401
    assert (await _mcp_call(client, new_secret, "ping")).status_code == 200

    # 8. Expiry check -> expired key fails (401)
    async with session_factory() as db:
        key_row = (await db.execute(select(McpApiKey).where(McpApiKey.id == key_id))).scalar_one()
        key_row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.add(key_row)
        await db.commit()
    assert (await _mcp_call(client, new_secret, "ping")).status_code == 401

    # Clear expiry -> works again
    await client.put(
        f"/api/v1/mcp-keys/{key_id}",
        headers=owner_headers,
        json={"clear_expires_at": True},
    )
    assert (await _mcp_call(client, new_secret, "ping")).status_code == 200

    # 9. Revoke -> permanently 401 and cannot re-enable
    rev_res = await client.delete(f"/api/v1/mcp-keys/{key_id}", headers=owner_headers)
    assert rev_res.status_code == 200
    assert (await _mcp_call(client, new_secret, "ping")).status_code == 401
    reenable_revoked = await client.put(
        f"/api/v1/mcp-keys/{key_id}",
        headers=owner_headers,
        json={"is_active": True},
    )
    assert reenable_revoked.status_code == 400


@pytest.mark.asyncio
async def test_dual_scope_rest_api_and_guardrails(mcp_env):
    client = mcp_env["client"]
    owner_headers = mcp_env["owner_headers"]
    c1 = mcp_env["c1"]
    p1 = mcp_env["p1"]

    # Create Daily Entry (Add-Only) Key
    add_res = await client.post(
        "/api/v1/mcp-keys",
        headers=owner_headers,
        json={"name": "REST Bot", "preset_code": "daily_entry_add_only"},
    )
    assert add_res.status_code == 201
    add_key = add_res.json()["data"]["raw_api_key"]

    # Create Read-Only Key
    ro_res = await client.post(
        "/api/v1/mcp-keys",
        headers=owner_headers,
        json={"name": "ReadOnly Bot", "preset_code": "read_only"},
    )
    assert ro_res.status_code == 201
    ro_key = ro_res.json()["data"]["raw_api_key"]

    # 1. Read-Only key can GET cash-book via Bearer or X-API-Key, but CANNOT POST cash-out
    cb_get = await client.get("/api/v1/accounts/cash-book", headers={"X-API-Key": ro_key})
    assert cb_get.status_code == 200
    co_blocked = await client.post(
        "/api/v1/accounts/cash-out",
        headers={"Authorization": f"Bearer {ro_key}"},
        json={"amount": 100.0, "cash_out_date": datetime.now(timezone.utc).isoformat(), "reason": "Test"},
    )
    assert co_blocked.status_code == 403

    # 2. Add-Only key can POST sale & cash-out via REST
    sale_post = await client.post(
        "/api/v1/sales",
        headers={"Authorization": f"Bearer {add_key}"},
        json={
            "customer_id": c1.id,
            "paid_amount": 350.0,
            "items": [{"product_id": p1.id, "quantity": 1, "unit_price": 350.0}],
        },
    )
    assert sale_post.status_code == 201, sale_post.text
    sale_id = sale_post.json()["data"]["id"]

    co_post = await client.post(
        "/api/v1/accounts/cash-out",
        headers={"X-API-Key": add_key},
        json={"amount": 50.0, "cash_out_date": datetime.now(timezone.utc).isoformat(), "reason": "Owner draw"},
    )
    assert co_post.status_code == 201, co_post.text
    assert co_post.json()["data"]["created_by_name"] == "MCP: REST Bot"

    # 3. Hard-blocked routes return 403 even if key holds customer.edit or anything else
    assert (await client.put(f"/api/v1/sales/{sale_id}", headers={"X-API-Key": add_key}, json={"notes": "edit"})).status_code == 403
    assert (await client.delete(f"/api/v1/sales/{sale_id}", headers={"X-API-Key": add_key})).status_code == 403
    assert (await client.delete(f"/api/v1/sales/{sale_id}/hard-delete", headers={"X-API-Key": add_key})).status_code == 403
    assert (await client.get("/api/v1/users", headers={"X-API-Key": add_key})).status_code == 403
    assert (await client.get("/api/v1/roles", headers={"X-API-Key": add_key})).status_code == 403
    assert (await client.get("/api/v1/mcp-keys", headers={"X-API-Key": add_key})).status_code == 403
    assert (await client.put("/api/v1/settings/business", headers={"X-API-Key": add_key}, json={"business_name": "Hack"})).status_code == 403
    assert (await client.get("/api/v1/settings/supplier-print", headers={"X-API-Key": add_key})).status_code == 403
    assert (
        await client.post(
            f"/api/v1/customers/{c1.id}/adjust-balance",
            headers={"X-API-Key": add_key},
            json={"new_balance": 0.0, "reason": "hack"},
        )
    ).status_code == 403
    assert (await client.get("/api/v1/auth/me", headers={"X-API-Key": add_key})).status_code == 200


@pytest.mark.asyncio
async def test_mcp_protocol_dynamic_tools_and_smart_resolver(mcp_env):
    client = mcp_env["client"]
    owner_headers = mcp_env["owner_headers"]

    ro_key = (
        await client.post("/api/v1/mcp-keys", headers=owner_headers, json={"name": "RO", "preset_code": "read_only"})
    ).json()["data"]["raw_api_key"]
    add_key = (
        await client.post("/api/v1/mcp-keys", headers=owner_headers, json={"name": "Daily", "preset_code": "daily_entry_add_only"})
    ).json()["data"]["raw_api_key"]

    # 1. Streamable HTTP handshake & protocol endpoints
    assert (await client.get("/api/v1/mcp")).status_code == 405
    assert (await client.delete("/api/v1/mcp")).status_code == 200
    assert (await client.post("/api/v1/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})).status_code == 401

    init_res = await _mcp_call(
        client,
        add_key,
        "initialize",
        {"protocolVersion": "2025-03-26", "clientInfo": {"name": "test-client", "version": "1.0"}},
    )
    assert init_res.status_code == 200
    assert "Mcp-Session-Id" in init_res.headers
    init_body = init_res.json()["result"]
    assert init_body["protocolVersion"] == "2025-03-26"
    assert init_body["serverInfo"]["name"] == "next-egg-mcp"

    notif_res = await client.post(
        "/api/v1/mcp",
        headers={"Authorization": f"Bearer {add_key}"},
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert notif_res.status_code == 202

    # Resources & Prompts
    res_list = (await _mcp_call(client, add_key, "resources/list")).json()["result"]["resources"]
    assert any(r["uri"] == "egg://guide/daily-workflow" for r in res_list)
    res_read = (await _mcp_call(client, add_key, "resources/read", {"uri": "egg://key/permissions"})).json()["result"]
    assert "Daily" in res_read["contents"][0]["text"]

    prompts = (await _mcp_call(client, add_key, "prompts/list")).json()["result"]["prompts"]
    assert any(p["name"] == "daily_entry_and_reconcile" for p in prompts)
    prompt_get = (await _mcp_call(client, add_key, "prompts/get", {"name": "daily_entry_and_reconcile", "arguments": {"raw_notes": "sold 2 trays"}})).json()["result"]
    assert len(prompt_get["messages"]) == 1

    # 2. Dynamic tools/list filtering
    ro_tools = {t["name"] for t in (await _mcp_call(client, ro_key, "tools/list")).json()["result"]["tools"]}
    assert "get_cash_book" in ro_tools
    assert "create_sale" not in ro_tools
    assert "commit_daily_batch" not in ro_tools
    assert "delete_sale" not in ro_tools

    add_tools = {t["name"] for t in (await _mcp_call(client, add_key, "tools/list")).json()["result"]["tools"]}
    assert {"reconcile_daily_cash", "commit_daily_batch", "create_sale", "create_collection", "create_expense", "create_cash_out"}.issubset(add_tools)
    assert "delete_sale" not in add_tools
    assert "update_sale" not in add_tools

    # Direct call to unpermitted tool is denied
    denied = (await _mcp_call(client, add_key, "tools/call", {"name": "delete_sale", "arguments": {"sale_id": "x"}})).json()["result"]
    assert denied["isError"] is True
    assert denied["structuredContent"]["error"] == "permission_denied"

    # 3. Smart Entity Resolver: physical page number, ambiguous, missing
    page_res = (
        await _mcp_call(
            client,
            add_key,
            "tools/call",
            {"name": "get_customer_ledger", "arguments": {"customer": "page 12"}},
        )
    ).json()["result"]
    assert page_res["isError"] is False
    assert page_res["structuredContent"]["customer"]["name"] == "Karim Store"
    assert page_res["structuredContent"]["summary"] is None  # no customer.ledger.summary.view on preset

    amb_res = (
        await _mcp_call(
            client,
            add_key,
            "tools/call",
            {"name": "get_customer_ledger", "arguments": {"customer": "Rahim"}},
        )
    ).json()["result"]
    assert amb_res["isError"] is True
    assert amb_res["structuredContent"]["error_type"] == "ambiguous"
    assert len(amb_res["structuredContent"]["candidates"]) == 2

    miss_res = (
        await _mcp_call(
            client,
            add_key,
            "tools/call",
            {"name": "get_customer_ledger", "arguments": {"customer": "Nonexistent Shop"}},
        )
    ).json()["result"]
    assert miss_res["isError"] is True
    assert miss_res["structuredContent"]["error_type"] == "not_found"


@pytest.mark.asyncio
async def test_reconcile_and_atomic_idempotent_daily_batch(mcp_env):
    client = mcp_env["client"]
    owner_headers = mcp_env["owner_headers"]
    session_factory = mcp_env["session_factory"]

    bot_key_res = (
        await client.post(
            "/api/v1/mcp-keys",
            headers=owner_headers,
            json={"name": "Daily Bot", "preset_code": "daily_entry_add_only"},
        )
    ).json()["data"]
    bot_key = bot_key_res["raw_api_key"]
    key_id = bot_key_res["key"]["id"]

    # Scenario:
    # - Sale 1 (page 12 = Karim Store): 2 trays @ 350 = 700, paid 700 (cash)
    # - Sale 2 (Rahim Traders): 3 trays @ 350 = 1050, paid 0 (due)
    # - Collection (page 12 = Karim Store): 500 cash (Karim started with 1000 due)
    # - Expense (Transport): 150 Cash
    # - Cash Out (Owner draw): 100
    # Expected net cash = +700 + 500 - 150 - 100 = 950.0
    batch_payload = {
        "target_date": "2026-11-23",
        "sales": [
            {"customer": "page 12", "paid_amount": 700.0, "items": [{"product": "Red Egg Crate", "quantity": 2, "unit_price": 350.0}]},
            {"customer": "Rahim Traders", "paid_amount": 0.0, "items": [{"product": "Red Egg Crate", "quantity": 3, "unit_price": 350.0}]},
        ],
        "collections": [
            {"customer": "12", "amount": 500.0, "payment_method": "cash"},
        ],
        "expenses": [
            {"category": "Transport", "amount": 150.0, "payment_method": "Cash", "description": "Van rent"},
        ],
        "cash_outs": [
            {"amount": 100.0, "reason": "Owner draw"},
        ],
    }

    # 1. Reconcile with wrong physical cash (900 instead of 950 -> CASH_SHORTAGE)
    rec_short = (
        await _mcp_call(
            client,
            bot_key,
            "tools/call",
            {"name": "reconcile_daily_cash", "arguments": {**batch_payload, "physical_cash_in_hand": 900.0}},
        )
    ).json()["result"]
    assert rec_short["isError"] is False
    sc = rec_short["structuredContent"]
    assert sc["ready_to_commit"] is True
    assert sc["projected_cash_in_hand"] == 950.0
    assert sc["reconciliation_status"] == "CASH_SHORTAGE"
    assert sc["difference"] == -50.0
    tally = sc["pending_summary"]["product_units_breakdown"][0]
    assert tally["total_units"] == 5.0
    assert tally["cash_sale_units"] == 2.0
    assert tally["due_sale_units"] == 3.0

    # 2. Commit with require_cash_match=True and wrong cash -> blocked, zero DB writes
    blocked_commit = (
        await _mcp_call(
            client,
            bot_key,
            "tools/call",
            {
                "name": "commit_daily_batch",
                "arguments": {
                    **batch_payload,
                    "physical_cash_in_hand": 900.0,
                    "require_cash_match": True,
                    "idempotency_key": "batch-2026-11-23-blocked",
                },
            },
        )
    ).json()["result"]
    assert blocked_commit["isError"] is True
    async with session_factory() as db:
        assert (await db.execute(select(func.count(Sale.id)))).scalar() == 0

    # 3. Mid-batch validation rollback test (collection exceeds Karim's 1000 due) -> ZERO writes committed!
    bad_batch = {
        **batch_payload,
        "collections": [{"customer": "12", "amount": 9999.0, "payment_method": "cash"}],
        "idempotency_key": "batch-2026-11-23-bad",
    }
    bad_commit = (
        await _mcp_call(client, bot_key, "tools/call", {"name": "commit_daily_batch", "arguments": bad_batch})
    ).json()["result"]
    assert bad_commit["isError"] is True
    async with session_factory() as db:
        assert (await db.execute(select(func.count(Sale.id)))).scalar() == 0

    # 4. Exact match commit
    ok_commit = (
        await _mcp_call(
            client,
            bot_key,
            "tools/call",
            {
                "name": "commit_daily_batch",
                "arguments": {
                    **batch_payload,
                    "physical_cash_in_hand": 950.0,
                    "require_cash_match": True,
                    "idempotency_key": "batch-2026-11-23-ok",
                },
            },
        )
    ).json()["result"]
    assert ok_commit["isError"] is False, ok_commit
    ok_data = ok_commit["structuredContent"]
    assert ok_data["committed"] is True
    assert ok_data["idempotent_replay"] is False
    assert ok_data["created_counts"] == {"sales": 2, "collections": 1, "expenses": 1, "cash_outs": 1}
    assert ok_data["final_cash_book"]["cash_in_hand"] == 950.0

    # 5. Idempotency replay with same key & same payload -> no duplicates
    replay = (
        await _mcp_call(
            client,
            bot_key,
            "tools/call",
            {
                "name": "commit_daily_batch",
                "arguments": {
                    **batch_payload,
                    "physical_cash_in_hand": 950.0,
                    "require_cash_match": True,
                    "idempotency_key": "batch-2026-11-23-ok",
                },
            },
        )
    ).json()["result"]
    assert replay["isError"] is False
    assert replay["structuredContent"]["idempotent_replay"] is True
    async with session_factory() as db:
        assert (await db.execute(select(func.count(Sale.id)))).scalar() == 2

    # 6. Same idempotency_key with different payload -> error
    conflict = (
        await _mcp_call(
            client,
            bot_key,
            "tools/call",
            {
                "name": "commit_daily_batch",
                "arguments": {
                    **batch_payload,
                    "cash_outs": [{"amount": 200.0, "reason": "Changed"}],
                    "idempotency_key": "batch-2026-11-23-ok",
                },
            },
        )
    ).json()["result"]
    assert conflict["isError"] is True
    assert conflict["structuredContent"]["error"] == "CONFLICT"

    # 7. Verify Bot Actor Attribution on Expenses & Cash Outs + Activity Log
    co_list = (await client.get("/api/v1/accounts/cash-out", headers=owner_headers)).json()["data"]["items"]
    assert co_list[0]["created_by_name"] == "MCP: Daily Bot"
    exp_list = (await client.get("/api/v1/expenses", headers=owner_headers)).json()["data"]["items"]
    assert exp_list[0]["created_by_name"] == "MCP: Daily Bot"

    act_res = await client.get(
        f"/api/v1/mcp-keys/activity?key_id={key_id}&tool_name=commit_daily_batch",
        headers=owner_headers,
    )
    assert act_res.status_code == 200
    assert act_res.json()["data"]["total"] >= 1


@pytest.mark.asyncio
async def test_mcp_extended_modules_farm_purchase_returns_reports(mcp_env):
    client = mcp_env["client"]
    owner_headers = mcp_env["owner_headers"]

    full_key = (
        await client.post(
            "/api/v1/mcp-keys",
            headers=owner_headers,
            json={"name": "Full Ops Bot", "preset_code": "full_ops_add_only"},
        )
    ).json()["data"]["raw_api_key"]

    # 1. Supplier + Purchase + Supplier Payment + Product Return
    sup_res = (
        await _mcp_call(client, full_key, "tools/call", {"name": "create_supplier", "arguments": {"name": "Dhaka Poultry", "opening_balance": 0.0}})
    ).json()["result"]
    assert sup_res["isError"] is False

    po_res = (
        await _mcp_call(
            client,
            full_key,
            "tools/call",
            {
                "name": "create_purchase",
                "arguments": {
                    "supplier": "Dhaka Poultry",
                    "paid_amount": 500.0,
                    "items": [{"product": "Red Egg Crate", "quantity": 10, "unit_price": 290.0}],
                },
            },
        )
    ).json()["result"]
    assert po_res["isError"] is False
    po_id = po_res["structuredContent"]["purchase"]["id"]

    sp_res = (
        await _mcp_call(
            client,
            full_key,
            "tools/call",
            {"name": "create_supplier_payment", "arguments": {"supplier": "Dhaka Poultry", "amount": 400.0, "payment_method": "cash"}},
        )
    ).json()["result"]
    assert sp_res["isError"] is False

    pret_res = (
        await _mcp_call(
            client,
            full_key,
            "tools/call",
            {
                "name": "create_product_return",
                "arguments": {
                    "supplier": "Dhaka Poultry",
                    "purchase_id": po_id,
                    "refund_received": 0.0,
                    "items": [{"product": "Red Egg Crate", "quantity": 1, "unit_price": 290.0}],
                },
            },
        )
    ).json()["result"]
    assert pret_res["isError"] is False

    # 2. Sale + Sale Return
    sale_res = (
        await _mcp_call(
            client,
            full_key,
            "tools/call",
            {
                "name": "create_sale",
                "arguments": {
                    "customer": "page 12",
                    "paid_amount": 350.0,
                    "items": [{"product": "Red Egg Crate", "quantity": 2, "unit_price": 350.0}],
                },
            },
        )
    ).json()["result"]
    assert sale_res["isError"] is False
    sale_id = sale_res["structuredContent"]["sale"]["id"]

    sret_res = (
        await _mcp_call(
            client,
            full_key,
            "tools/call",
            {
                "name": "create_sale_return",
                "arguments": {
                    "customer": "page 12",
                    "sale_id": sale_id,
                    "refund_amount": 0.0,
                    "items": [{"product": "Red Egg Crate", "quantity": 1, "unit_price": 350.0}],
                },
            },
        )
    ).json()["result"]
    assert sret_res["isError"] is False

    # 3. Farm Production + Delivery + Report
    farm_res = (
        await _mcp_call(client, full_key, "tools/call", {"name": "create_farm", "arguments": {"name": "North Shed", "previous_tray": 10.0}})
    ).json()["result"]
    assert farm_res["isError"] is False

    prod_res = (
        await _mcp_call(
            client,
            full_key,
            "tools/call",
            {"name": "create_farm_production", "arguments": {"farm": "North Shed", "production_date": "2026-11-23", "tray_quantity": 25.0}},
        )
    ).json()["result"]
    assert prod_res["isError"] is False

    deliv_res = (
        await _mcp_call(
            client,
            full_key,
            "tools/call",
            {
                "name": "create_farm_delivery",
                "arguments": {
                    "farm": "North Shed",
                    "delivery_date": "2026-11-23",
                    "entries": [{"destination": "Shop", "tray_quantity": 15.0}],
                },
            },
        )
    ).json()["result"]
    assert deliv_res["isError"] is False

    farm_rep = (
        await _mcp_call(client, full_key, "tools/call", {"name": "get_farm_report", "arguments": {"farm": "North Shed"}})
    ).json()["result"]
    assert farm_rep["isError"] is False

    # 4. Daily Stock & Daily Cash Reports
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    stock_rep = (
        await _mcp_call(
            client,
            full_key,
            "tools/call",
            {"name": "get_daily_stock_report", "arguments": {"product": "Red Egg Crate", "target_date": today_str}},
        )
    ).json()["result"]
    assert stock_rep["isError"] is False

    cash_rep = (
        await _mcp_call(
            client,
            full_key,
            "tools/call",
            {"name": "get_daily_cash_report", "arguments": {"target_date": today_str}},
        )
    ).json()["result"]
    assert cash_rep["isError"] is False


def _has_key_recursive(obj, key_name: str) -> bool:
    if isinstance(obj, dict):
        if key_name in obj:
            return True
        return any(_has_key_recursive(v, key_name) for v in obj.values())
    if isinstance(obj, list):
        return any(_has_key_recursive(item, key_name) for item in obj)
    return False


def _local_date_str(iso_ts: str, tz_name: str) -> str:
    dt = datetime.fromisoformat(iso_ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(zoneinfo.ZoneInfo(tz_name)).strftime("%Y-%m-%d")


@pytest.mark.asyncio
async def test_add_cash_sale_remainder_and_bengali_resolver(mcp_env):
    client = mcp_env["client"]
    session_factory = mcp_env["session_factory"]
    owner_headers = mcp_env["owner_headers"]

    async with session_factory() as db:
        cash_cust = Customer(
            id=str(uuid.uuid4()),
            customer_code="CUST-CASH-1",
            name="নগদ বিক্রি",
            phone="01700000000",
            physical_page_number="1",
            opening_balance=0.0,
            current_balance=0.0,
            status="active",
        )
        p_red = Product(
            id=str(uuid.uuid4()),
            product_code="PROD-RED",
            name="লাল ডিম",
            category="Eggs",
            unit="Pcs",
            opening_stock=20000.0,
            current_stock=20000.0,
            opening_stock_unit_cost=9.0,
            selling_price=11.0,
            minimum_stock=100.0,
            product_type="NORMAL",
            status="active",
        )
        p_white = Product(
            id=str(uuid.uuid4()),
            product_code="PROD-WHITE",
            name="সাদা ডিম",
            category="Eggs",
            unit="Pcs",
            opening_stock=20000.0,
            current_stock=20000.0,
            opening_stock_unit_cost=8.5,
            selling_price=10.5,
            minimum_stock=100.0,
            product_type="NORMAL",
            status="active",
        )
        p_duck = Product(
            id=str(uuid.uuid4()),
            product_code="PROD-DUCK",
            name="হাঁসের ডিম",
            category="Eggs",
            unit="Pcs",
            opening_stock=5000.0,
            current_stock=5000.0,
            opening_stock_unit_cost=11.0,
            selling_price=14.0,
            minimum_stock=50.0,
            product_type="NORMAL",
            status="active",
        )
        db.add_all([cash_cust, p_red, p_white, p_duck])
        await db.commit()

    key_res = await client.post(
        "/api/v1/mcp-keys",
        headers=owner_headers,
        json={"name": "Bangla Cash Sale Bot", "preset_code": "daily_entry_add_only"},
    )
    assert key_res.status_code == 201
    api_key = key_res.json()["data"]["raw_api_key"]

    # 1. Bengali page prefixes & digits ('পৃষ্ঠা ১২', 'পেজ ১২', '১২') -> Karim Store
    for ref in ("পৃষ্ঠা ১২", "পেজ ১২", "১২"):
        snap = (
            await _mcp_call(
                client,
                api_key,
                "tools/call",
                {"name": "get_customer_snapshot", "arguments": {"customer": ref}},
            )
        ).json()["result"]
        assert snap["isError"] is False, snap
        assert snap["structuredContent"]["customer"]["name"] == "Karim Store"
        assert snap["structuredContent"]["customer"]["physical_page_number"] == "12"

    # 2. Earlier partial cash sale today (also testing 'হাসের ডিম' -> 'হাঁসের ডিম' chandrabindu fuzzy match)
    early_sale = (
        await _mcp_call(
            client,
            api_key,
            "tools/call",
            {
                "name": "create_sale",
                "arguments": {
                    "customer": "নগদ বিক্রি",
                    "pay_full": True,
                    "items": [
                        {"product": "হাসের ডিম", "quantity": 20, "total_price": 260.0},
                        {"product": "সাদা ডিম", "quantity": 100, "total_price": 1000.0},
                        {"product": "লাল ডিম", "quantity": 500, "total_price": 5000.0},
                    ],
                },
            },
        )
    ).json()["result"]
    assert early_sale["isError"] is False, early_sale
    es_data = early_sale["structuredContent"]["sale"]
    assert es_data["paid_amount"] == 6260.0
    assert es_data["due_amount"] == 0.0
    assert es_data["items"][0]["product_name"] == "হাঁসের ডিম"

    # 3. Missing total_amount & remainder_unit_price -> structured clarification prompt
    clarify = (
        await _mcp_call(
            client,
            api_key,
            "tools/call",
            {
                "name": "add_cash_sale_remainder",
                "arguments": {
                    "total_quantity": 6827,
                    "known_items": [
                        {"product": "হাসের ডিম", "quantity": 76, "total_price": 987},
                        {"product": "সাদা ডিম", "quantity": 698, "total_price": 6926},
                    ],
                    "remainder_product": "লাল ডিম",
                },
            },
        )
    ).json()["result"]
    assert clarify["isError"] is False, clarify
    cl_sc = clarify["structuredContent"]
    assert cl_sc["needs_clarification"] is True
    assert cl_sc["computed_remainder_product"] == "লাল ডিম"
    assert cl_sc["computed_remainder_quantity"] == 6053.0

    # 4. Dry run with total_amount=68443 -> subtracts already-entered (20+100+500 = 620 pcs, 6260 tk)
    rem_args = {
        "total_quantity": 6827,
        "total_amount": 68443.0,
        "known_items": [
            {"product": "হাসের ডিম", "quantity": 76, "total_price": 987},
            {"product": "সাদা ডিম", "quantity": 698, "total_price": 6926},
        ],
        "remainder_product": "লাল ডিম",
        "subtract_existing_today": True,
        "dry_run": True,
    }
    dry_res = (
        await _mcp_call(
            client,
            api_key,
            "tools/call",
            {"name": "add_cash_sale_remainder", "arguments": rem_args},
        )
    ).json()["result"]
    assert dry_res["isError"] is False, dry_res
    dry_sc = dry_res["structuredContent"]
    assert dry_sc["dry_run"] is True
    assert dry_sc["ready_to_commit"] is True
    assert dry_sc["new_sale_grand_total"] == 62183.0
    async with session_factory() as db:
        assert (await db.execute(select(func.count(Sale.id)))).scalar() == 1

    # 5. Commit with idempotency_key
    commit_args = {**rem_args, "dry_run": False, "idempotency_key": "cash-sale-rem-1"}
    com_res = (
        await _mcp_call(
            client,
            api_key,
            "tools/call",
            {"name": "add_cash_sale_remainder", "arguments": commit_args},
        )
    ).json()["result"]
    assert com_res["isError"] is False, com_res
    com_sc = com_res["structuredContent"]
    assert com_sc["committed"] is True
    assert com_sc["sale"]["due_amount"] == 0.0
    assert com_sc["sale"]["paid_amount"] == 62183.0
    assert com_sc["sale"]["payment_status"] == "paid"
    by_prod = {x["product_name"]: x for x in com_sc["new_items_added"]}
    assert by_prod["হাঁসের ডিম"]["quantity"] == 56.0
    assert by_prod["সাদা ডিম"]["quantity"] == 598.0
    assert by_prod["লাল ডিম"]["quantity"] == 5553.0

    # 6. Idempotent replay
    replay_res = (
        await _mcp_call(
            client,
            api_key,
            "tools/call",
            {"name": "add_cash_sale_remainder", "arguments": commit_args},
        )
    ).json()["result"]
    assert replay_res["isError"] is False
    assert replay_res["structuredContent"]["idempotent_replay"] is True
    async with session_factory() as db:
        assert (await db.execute(select(func.count(Sale.id)))).scalar() == 2

    # 7. Calling again -> already_up_to_date
    up_to_date = (
        await _mcp_call(
            client,
            api_key,
            "tools/call",
            {"name": "add_cash_sale_remainder", "arguments": {**rem_args, "dry_run": False}},
        )
    ).json()["result"]
    assert up_to_date["isError"] is False
    assert up_to_date["structuredContent"]["already_up_to_date"] is True

    # 8. Requested day total smaller than already entered -> batch_validation_failed
    neg_res = (
        await _mcp_call(
            client,
            api_key,
            "tools/call",
            {
                "name": "add_cash_sale_remainder",
                "arguments": {
                    "total_quantity": 600,
                    "total_amount": 5000,
                    "known_items": [{"product": "হাঁসের ডিম", "quantity": 10, "total_price": 130}],
                    "remainder_product": "লাল ডিম",
                    "subtract_existing_today": True,
                },
            },
        )
    ).json()["result"]
    assert neg_res["isError"] is True
    assert neg_res["structuredContent"]["error"] == "batch_validation_failed"


@pytest.mark.asyncio
async def test_sale_total_price_auto_rate_collections_and_flexible_dates(mcp_env):
    client = mcp_env["client"]
    session_factory = mcp_env["session_factory"]
    owner_headers = mcp_env["owner_headers"]

    async with session_factory() as db:
        aslam = Customer(
            id=str(uuid.uuid4()),
            customer_code="CUST-ASLAM",
            name="আসলাম",
            phone="01755555555",
            physical_page_number="7",
            opening_balance=6000.0,
            current_balance=6000.0,
            status="active",
        )
        db.add(aslam)
        await db.commit()

    key_res = await client.post(
        "/api/v1/mcp-keys",
        headers=owner_headers,
        json={"name": "Date & Pricing Bot", "preset_code": "daily_entry_add_only"},
    )
    api_key = key_res.json()["data"]["raw_api_key"]

    ctx_res = (
        await _mcp_call(client, api_key, "tools/call", {"name": "get_business_context", "arguments": {}})
    ).json()["result"]
    assert ctx_res["isError"] is False, ctx_res
    biz_ctx = ctx_res["structuredContent"]
    yesterday_str = biz_ctx["yesterday_date"]
    tz_name = biz_ctx["timezone"]

    # 1. total_price without unit_price or pricing_mode -> must compute unit_price = 1000/100 = 10.0 (NOT p1.selling_price 350.0!)
    sale_tot = (
        await _mcp_call(
            client,
            api_key,
            "tools/call",
            {
                "name": "create_sale",
                "arguments": {
                    "customer": "আসলাম",
                    "paid_amount": 0.0,
                    "items": [{"product": "Red Egg Crate", "quantity": 100, "total_price": 1000.0}],
                },
            },
        )
    ).json()["result"]
    assert sale_tot["isError"] is False, sale_tot
    s_obj = sale_tot["structuredContent"]["sale"]
    assert s_obj["grand_total"] == 1000.0
    assert s_obj["items"][0]["pricing_mode"] == "total_price"
    assert s_obj["items"][0]["unit_price"] == 10.0

    # 2. pay_full=True + date="yesterday"
    sale_yest = (
        await _mcp_call(
            client,
            api_key,
            "tools/call",
            {
                "name": "create_sale",
                "arguments": {
                    "customer": "Karim Store",
                    "date": "yesterday",
                    "pay_full": True,
                    "items": [{"product": "Red Egg Crate", "quantity": 10, "unit_price": 12.0}],
                },
            },
        )
    ).json()["result"]
    assert sale_yest["isError"] is False, sale_yest
    sy = sale_yest["structuredContent"]["sale"]
    assert sy["paid_amount"] == 120.0
    assert sy["due_amount"] == 0.0
    assert sy["payment_status"] == "paid"
    assert _local_date_str(sy["sale_date"], tz_name) == yesterday_str

    # 3. Bengali digits date (e.g. '২০২৬-১১-২৭')
    bn_yesterday = yesterday_str.translate(str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯"))
    sale_bn_date = (
        await _mcp_call(
            client,
            api_key,
            "tools/call",
            {
                "name": "create_sale",
                "arguments": {
                    "customer": "Karim Store",
                    "date": bn_yesterday,
                    "pay_full": True,
                    "items": [{"product": "Red Egg Crate", "quantity": 5, "unit_price": 12.0}],
                },
            },
        )
    ).json()["result"]
    assert sale_bn_date["isError"] is False, sale_bn_date
    assert _local_date_str(sale_bn_date["structuredContent"]["sale"]["sale_date"], tz_name) == yesterday_str

    # 4. create_collection with date="গতকাল" & payment_method="নগদ"
    col_yest = (
        await _mcp_call(
            client,
            api_key,
            "tools/call",
            {
                "name": "create_collection",
                "arguments": {
                    "customer": "আসলাম",
                    "amount": 500.0,
                    "date": "গতকাল",
                    "payment_method": "নগদ",
                },
            },
        )
    ).json()["result"]
    assert col_yest["isError"] is False, col_yest
    cy = col_yest["structuredContent"]["collection"]
    assert cy["payment_method"] == "cash"
    assert cy["new_due_balance"] == 6500.0  # 6000 + 1000 sale - 500 col
    assert _local_date_str(cy["collection_date"], tz_name) == yesterday_str

    # 5. create_collection with pay_full_due=True & Bangla 'বিকাশ' today for c2 (Rahim Traders due=500.0)
    col_full = (
        await _mcp_call(
            client,
            api_key,
            "tools/call",
            {
                "name": "create_collection",
                "arguments": {
                    "customer": "Rahim Traders",
                    "pay_full_due": True,
                    "date": "today",
                    "payment_method": "বিকাশ",
                },
            },
        )
    ).json()["result"]
    assert col_full["isError"] is False, col_full
    cf = col_full["structuredContent"]["collection"]
    assert cf["amount"] == 500.0
    assert cf["payment_method"] == "mobile_wallet"
    assert cf["new_due_balance"] == 0.0

    # 6. list_collections(date="today") and list_sales(date="today") return accurate totals
    lc = (
        await _mcp_call(client, api_key, "tools/call", {"name": "list_collections", "arguments": {"date": "today"}})
    ).json()["result"]["structuredContent"]
    assert lc["total"] == 1
    assert lc["total_amount"] == 500.0
    assert lc["cash_total"] == 0.0
    assert lc["non_cash_total"] == 500.0

    ls = (
        await _mcp_call(client, api_key, "tools/call", {"name": "list_sales", "arguments": {"date": "today"}})
    ).json()["result"]["structuredContent"]
    assert ls["total"] == 1
    assert ls["total_grand_total"] == 1000.0
    assert ls["total_paid"] == 0.0
    assert ls["total_due"] == 1000.0


@pytest.mark.asyncio
async def test_smart_cash_out_collection_status_expenses_and_reports(mcp_env):
    client = mcp_env["client"]
    session_factory = mcp_env["session_factory"]
    owner_headers = mcp_env["owner_headers"]
    c1, c2, c3 = mcp_env["c1"], mcp_env["c2"], mcp_env["c3"]

    async with session_factory() as db:
        for cid, bal in [(c1.id, 5000.0), (c2.id, 3000.0), (c3.id, 2000.0)]:
            row = (await db.execute(select(Customer).where(Customer.id == cid))).scalar_one()
            row.current_balance = bal
            row.opening_balance = bal
            db.add(row)
        db.add(
            ExpenseCategory(
                id=str(uuid.uuid4()),
                name="ট্রে ভাড়া",
                description="Tray rent",
                status="active",
            )
        )
        await db.commit()

    full_ops_res = await client.post(
        "/api/v1/mcp-keys",
        headers=owner_headers,
        json={"name": "CashOut & Audit Bot", "preset_code": "full_ops_add_only"},
    )
    bot_key = full_ops_res.json()["data"]["raw_api_key"]

    partial_perm_res = await client.post(
        "/api/v1/mcp-keys",
        headers=owner_headers,
        json={"name": "No CashOutView Bot", "permissions": ["collection.view", "expense.view"]},
    )
    limited_key = partial_perm_res.json()["data"]["raw_api_key"]

    # Seed today's collections for all 3 customers
    for cust_name, amt in [("Karim Store", 5000.0), ("Rahim Traders", 3000.0), ("Rahim Enterprise", 2000.0)]:
        r = (
            await _mcp_call(
                client,
                bot_key,
                "tools/call",
                {"name": "create_collection", "arguments": {"customer": cust_name, "amount": amt, "date": "today"}},
            )
        ).json()["result"]
        assert r["isError"] is False, r

    # 1. Auto-amount + auto-reason customer cash out (c1 = 5000)
    co1 = (
        await _mcp_call(
            client,
            bot_key,
            "tools/call",
            {
                "name": "create_cash_out",
                "arguments": {"source_type": "customer_collection", "customer": "Karim Store"},
            },
        )
    ).json()["result"]
    assert co1["isError"] is False, co1
    co1_data = co1["structuredContent"]["cash_out"]
    assert co1_data["amount"] == 5000.0
    assert co1_data["reason"] == "Karim Store এর 5000 টাকা জমা"

    # 2. Second cash-out for same customer emits duplicate warning
    co1_dup = (
        await _mcp_call(
            client,
            bot_key,
            "tools/call",
            {
                "name": "create_cash_out",
                "arguments": {"source_type": "customer_collection", "customer": "Karim Store", "amount": 500.0},
            },
        )
    ).json()["result"]
    assert co1_dup["isError"] is False
    assert "warning" in co1_dup["structuredContent"]
    assert "5000" in co1_dup["structuredContent"]["warning"]

    # 3. cash_sale source_type auto reason
    co_sale = (
        await _mcp_call(
            client,
            bot_key,
            "tools/call",
            {"name": "create_cash_out", "arguments": {"source_type": "cash_sale", "amount": 6000.0}},
        )
    ).json()["result"]
    assert co_sale["isError"] is False
    assert co_sale["structuredContent"]["cash_out"]["reason"] == "নগদ বিক্রি এর টাকা জমা"

    # 4. Manual partial cash-out mentioning Rahim Traders (1000 of 3000) -> tests reason-match fallback
    co_partial = (
        await _mcp_call(
            client,
            bot_key,
            "tools/call",
            {"name": "create_cash_out", "arguments": {"amount": 1000.0, "reason": "Rahim Traders collection জমা"}},
        )
    ).json()["result"]
    assert co_partial["isError"] is False

    # 5. Collection vs Cash-Out status audit
    status_res = (
        await _mcp_call(
            client,
            bot_key,
            "tools/call",
            {"name": "get_collection_cash_out_status", "arguments": {"date": "today"}},
        )
    ).json()["result"]
    assert status_res["isError"] is False, status_res
    st = status_res["structuredContent"]
    assert st["summary"]["customers_collected_count"] == 3
    assert st["summary"]["cashed_out_count"] == 1
    assert st["summary"]["partially_cashed_out_count"] == 1
    assert st["summary"]["not_cashed_out_count"] == 1
    assert [x["customer_name"] for x in st["cashed_out"]] == ["Karim Store"]
    assert st["partially_cashed_out"][0]["customer_name"] == "Rahim Traders"
    assert st["partially_cashed_out"][0]["cashed_out_amount"] == 1000.0
    assert st["partially_cashed_out"][0]["pending_amount"] == 2000.0
    assert st["not_cashed_out"][0]["customer_name"] == "Rahim Enterprise"
    assert any(o["source_type"] == "cash_sale" and o["amount"] == 6000.0 for o in st["other_cash_outs"])

    # Require ALL permissions (collection.view + cash_out.view)
    denied = (
        await _mcp_call(
            client,
            limited_key,
            "tools/call",
            {"name": "get_collection_cash_out_status", "arguments": {"date": "today"}},
        )
    ).json()["result"]
    assert denied["isError"] is True
    assert denied["structuredContent"]["error"] == "permission_denied"

    # 6. Expense NFC vs decomposed ড+নুক্তা ('ট্রে ভা\u09a1\u09bcা' -> 'ট্রে ভাড়া') & candidate hints on not_found
    exp_ok = (
        await _mcp_call(
            client,
            bot_key,
            "tools/call",
            {
                "name": "create_expense",
                "arguments": {
                    "category": "ট্রে ভা\u09a1\u09bcা",
                    "amount": 30.0,
                    "payment_method": "নগদ",
                    "description": "খোকনের ট্রে ভাড়া",
                },
            },
        )
    ).json()["result"]
    assert exp_ok["isError"] is False, exp_ok
    assert exp_ok["structuredContent"]["expense"]["amount"] == 30.0
    assert exp_ok["structuredContent"]["expense"]["payment_method"] == "Cash"

    exp_missing = (
        await _mcp_call(
            client,
            bot_key,
            "tools/call",
            {"name": "create_expense", "arguments": {"category": "অজানা ক্যাটাগরি", "amount": 50.0}},
        )
    ).json()["result"]
    assert exp_missing["isError"] is True
    assert exp_missing["structuredContent"]["error_type"] == "not_found"
    assert len(exp_missing["structuredContent"]["candidates"]) >= 1

    exp_list = (
        await _mcp_call(client, bot_key, "tools/call", {"name": "list_expenses", "arguments": {"date": "today"}})
    ).json()["result"]["structuredContent"]
    assert exp_list["total_amount"] == 30.0
    assert exp_list["by_category"][0]["category_name"] == "ট্রে ভাড়া"

    # 7. egg://context/business, get_daily_summary, and yesterday cash report/book
    biz_res = (
        await _mcp_call(client, bot_key, "resources/read", {"uri": "egg://context/business"})
    ).json()["result"]
    biz_json = json.loads(biz_res["contents"][0]["text"])
    assert "today_date" in biz_json and len(biz_json["expense_categories"]) >= 1

    summary_res = (
        await _mcp_call(client, bot_key, "tools/call", {"name": "get_daily_summary", "arguments": {"date": "today"}})
    ).json()["result"]
    assert summary_res["isError"] is False, summary_res
    ds = summary_res["structuredContent"]
    assert ds["collections"]["total_amount"] == 10000.0
    assert ds["expenses"]["total_amount"] == 30.0
    assert "cash_book" in ds and "daily_cash_report" in ds
    assert "remaining_cash" in ds["daily_cash_report"]

    for tool_nm in ("get_daily_cash_report", "get_cash_book"):
        rep = (
            await _mcp_call(client, bot_key, "tools/call", {"name": tool_nm, "arguments": {"date": "yesterday"}})
        ).json()["result"]
        assert rep["isError"] is False


@pytest.mark.asyncio
async def test_slm_compact_mode_profile_override_and_copy_from_user_rbac(mcp_env):
    client = mcp_env["client"]
    session_factory = mcp_env["session_factory"]
    owner = mcp_env["owner"]
    admin_role = mcp_env["admin_role"]
    owner_headers = mcp_env["owner_headers"]
    admin_headers = mcp_env["admin_headers"]

    # 1. Meta exposes 2 tool_modes and 4 presets including slm_daily_agent
    meta = (await client.get("/api/v1/mcp-keys/meta", headers=owner_headers)).json()["data"]
    assert {m["code"] for m in meta["tool_modes"]} == {"slm_compact", "full"}
    preset_map = {p["code"]: p for p in meta["presets"]}
    assert "slm_daily_agent" in preset_map
    assert preset_map["slm_daily_agent"]["default_tool_mode"] == "slm_compact"

    # 2. SLM key exposes <=16 tools, no 'title'/'$defs', compact single-line JSON response
    slm_create = await client.post(
        "/api/v1/mcp-keys",
        headers=owner_headers,
        json={"name": "Nemotron 4B Bot", "preset_code": "slm_daily_agent"},
    )
    assert slm_create.status_code == 201
    slm_data = slm_create.json()["data"]
    assert slm_data["key"]["tool_mode"] == "slm_compact"
    slm_key = slm_data["raw_api_key"]

    slm_tools = (await _mcp_call(client, slm_key, "tools/list", {})).json()["result"]["tools"]
    assert len(slm_tools) == 16
    for t in slm_tools:
        assert not _has_key_recursive(t["inputSchema"], "title")
        assert not _has_key_recursive(t["inputSchema"], "$defs")

    cb_res = (
        await _mcp_call(client, slm_key, "tools/call", {"name": "get_cash_book", "arguments": {}})
    ).json()["result"]
    assert cb_res["isError"] is False
    assert "\n" not in cb_res["content"][0]["text"]

    perm_res = (
        await _mcp_call(client, slm_key, "resources/read", {"uri": "egg://key/permissions"})
    ).json()["result"]
    perm_json = json.loads(perm_res["contents"][0]["text"])
    assert perm_json["tool_mode"] == "slm_compact"
    assert len(perm_json["visible_tools"]) == 16

    # 3. Full key returns 29 tools by default, overridden to 16 via ?profile=slm or X-MCP-Profile
    full_create = await client.post(
        "/api/v1/mcp-keys",
        headers=owner_headers,
        json={"name": "Full Key", "preset_code": "daily_entry_add_only"},
    )
    full_key = full_create.json()["data"]["raw_api_key"]
    full_tools = (await _mcp_call(client, full_key, "tools/list", {})).json()["result"]["tools"]
    assert len(full_tools) == 29

    prof_query = (
        await _mcp_call(client, full_key, "tools/list", {}, query_params="?profile=slm")
    ).json()["result"]["tools"]
    assert len(prof_query) == 16
    assert not _has_key_recursive(prof_query[0]["inputSchema"], "title")

    prof_hdr = (
        await _mcp_call(client, full_key, "tools/list", {}, extra_headers={"X-MCP-Profile": "slm_compact"})
    ).json()["result"]["tools"]
    assert len(prof_hdr) == 16

    # 4. Copyable users list excludes MCP service accounts and inactive users
    async with session_factory() as db:
        from app.core.security import get_password_hash
        inactive_u = User(
            id=str(uuid.uuid4()),
            full_name="Former Clerk",
            username="former_clerk",
            password_hash=get_password_hash("OldPass!123"),
            role_id=admin_role.id,
            status="inactive",
            is_service_account=False,
        )
        db.add(inactive_u)
        await db.commit()

    copy_users = (await client.get("/api/v1/mcp-keys/copyable-users", headers=owner_headers)).json()["data"]
    usernames = {u["username"] for u in copy_users}
    assert {"owner", "admin", "staff_test"}.issubset(usernames)
    assert "former_clerk" not in usernames
    assert all(not u["full_name"].startswith("MCP:") for u in copy_users)

    # 5. Copy from Owner strips ALL 19 FORBIDDEN_MCP_PERMISSION_CODES
    copy_owner_res = await client.post(
        "/api/v1/mcp-keys",
        headers=owner_headers,
        json={"name": "Copied Owner Ops", "copy_from_user_id": owner.id},
    )
    assert copy_owner_res.status_code == 201, copy_owner_res.json()
    copied_key_obj = copy_owner_res.json()["data"]["key"]
    copied_raw_key = copy_owner_res.json()["data"]["raw_api_key"]
    assert copied_key_obj["copied_from_user_id"] == owner.id
    assert copied_key_obj["copied_from_user_name"] == owner.full_name
    assert copied_key_obj["preset_code"] == "user_copy"
    assert set(copied_key_obj["permissions"]).isdisjoint(FORBIDDEN_MCP_PERMISSION_CODES)

    # REST hard guardrail still blocks /api/v1/users for copied key
    users_blocked = await client.get("/api/v1/users", headers={"Authorization": f"Bearer {copied_raw_key}"})
    assert users_blocked.status_code == 403

    # 6. Delegated Admin copying Owner strips both FORBIDDEN_MCP_PERMISSION_CODES and OWNER_ONLY_PERMISSION_CODES
    from app.models.permission import Permission
    async with session_factory() as db:
        from sqlalchemy.orm import selectinload
        adm_r = (
            await db.execute(select(Role).options(selectinload(Role.permissions)).where(Role.id == admin_role.id))
        ).scalar_one()
        mcp_perm = (await db.execute(select(Permission).where(Permission.code == "mcp_key.manage"))).scalar_one()
        if all(p.code != "mcp_key.manage" for p in adm_r.permissions):
            adm_r.permissions.append(mcp_perm)
            db.add(adm_r)
            await db.commit()

    adm_copy_res = await client.post(
        "/api/v1/mcp-keys",
        headers=admin_headers,
        json={"name": "Admin Delegated Copy", "copy_from_user_id": owner.id},
    )
    assert adm_copy_res.status_code == 201, adm_copy_res.json()
    adm_perms = set(adm_copy_res.json()["data"]["key"]["permissions"])
    assert adm_perms.isdisjoint(FORBIDDEN_MCP_PERMISSION_CODES)
    assert adm_perms.isdisjoint(OWNER_ONLY_PERMISSION_CODES)

    # 7. PUT clears copy_from_user_id and updates tool_mode
    upd_res = await client.put(
        f"/api/v1/mcp-keys/{copied_key_obj['id']}",
        headers=owner_headers,
        json={"tool_mode": "slm_compact", "copy_from_user_id": ""},
    )
    assert upd_res.status_code == 200
    upd_data = upd_res.json()["data"]
    assert upd_data["tool_mode"] == "slm_compact"
    assert upd_data["copied_from_user_id"] is None
    assert upd_data["copied_from_user_name"] is None


def test_migration_and_compat_columns_backwards_compatibility():
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "g9b0c1d2e3f4_add_mcp_key_tool_mode.py"
    )
    spec = importlib.util.spec_from_file_location("mig_g9b0c1d2e3f4", mig_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    sync_engine = create_engine("sqlite:///:memory:")
    try:
        with sync_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE mcp_api_keys (
                        id VARCHAR(36) PRIMARY KEY,
                        name VARCHAR(120) NOT NULL,
                        key_prefix VARCHAR(24) NOT NULL,
                        key_hash VARCHAR(128) NOT NULL,
                        permissions_json TEXT NOT NULL,
                        is_active BOOLEAN NOT NULL DEFAULT 1
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    INSERT INTO mcp_api_keys (id, name, key_prefix, key_hash, permissions_json, is_active)
                    VALUES ('legacy-1', 'Old Prod Key', 'egg_mcp_old', 'hash123', '["cash_report.view"]', 1)
                    """
                )
            )

            ctx = MigrationContext.configure(conn)
            with Operations.context(ctx):
                mod.upgrade()
                # Idempotent second upgrade call
                mod.upgrade()

            cols = {c["name"] for c in sa_inspect(conn).get_columns("mcp_api_keys")}
            assert "tool_mode" in cols
            assert "copied_from_user_id" in cols

            row = conn.execute(
                text("SELECT tool_mode, copied_from_user_id FROM mcp_api_keys WHERE id = 'legacy-1'")
            ).first()
            assert row == ("full", None)

            # Verify downgrade removes both columns cleanly
            with Operations.context(ctx):
                mod.downgrade()
            cols_after = {c["name"] for c in sa_inspect(conn).get_columns("mcp_api_keys")}
            assert "tool_mode" not in cols_after
            assert "copied_from_user_id" not in cols_after

            # Verify start.sh compat SQL restores them with safe defaults
            conn.execute(text("ALTER TABLE mcp_api_keys ADD COLUMN tool_mode VARCHAR(30) NOT NULL DEFAULT 'full'"))
            conn.execute(text("ALTER TABLE mcp_api_keys ADD COLUMN copied_from_user_id VARCHAR(36)"))
            row_restored = conn.execute(
                text("SELECT tool_mode, copied_from_user_id FROM mcp_api_keys WHERE id = 'legacy-1'")
            ).first()
            assert row_restored == ("full", None)
    finally:
        sync_engine.dispose()
