import uuid
from datetime import datetime, timedelta, timezone
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token
from app.db.seed import seed_initial_data
from app.dependencies.db import get_db
from app.main import create_app
from app.models.base import Base
from app.models.customer import Customer
from app.models.mcp_api_key import McpApiKey
from app.models.product import Product
from app.models.role import Role
from app.models.sale import Sale
from app.models.user import User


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


async def _mcp_call(client: AsyncClient, api_key: str, method: str, params: dict | None = None, req_id: int = 1):
    body = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        body["params"] = params
    return await client.post(
        "/api/v1/mcp",
        headers={"Authorization": f"Bearer {api_key}"},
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
