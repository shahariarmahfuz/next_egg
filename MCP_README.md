# Next Egg — Remote MCP Server & Scoped API Keys Handbook

A complete, self-contained reference for the **Native Remote Streamable HTTP MCP Server** (`/api/v1/mcp`), **Dual-Scope Scoped API Keys** (`egg_mcp_...`), **Daily Cash-in-Hand Reconciliation Engine**, and **`/mcp-keys` Admin UI** built directly into **Next Egg**.

> This handbook is designed so anyone (human operators or future AI agents) can set up, operate, audit, troubleshoot, and extend the MCP integration from scratch without any prior context.

---

## Table of Contents

1. [Overview & System Architecture](#1-overview--system-architecture)
2. [Admin UI (`/mcp-keys`) & RBAC Governance](#2-admin-ui-mcp-keys--rbac-governance)
3. [Client Setup (Antigravity, Codex CLI, Claude, Cursor & cURL)](#3-client-setup-antigravity-codex-cli-claude-cursor--curl)
4. [Daily Entry & Cash-in-Hand Reconciliation Playbook](#4-daily-entry--cash-in-hand-reconciliation-playbook)
5. [Copy-Paste Daily AI Prompts (Banglish / Bengali & English)](#5-copy-paste-daily-ai-prompts-banglish--bengali--english)
6. [Smart Entity Resolver (UUID, Code & Physical Ledger Page `#`)](#6-smart-entity-resolver-uuid-code--physical-ledger-page-)
7. [Security Model, Presets, Dynamic Filtering & Guardrails](#7-security-model-presets-dynamic-filtering--guardrails)
8. [Complete MCP Tool Reference (72 Tools)](#8-complete-mcp-tool-reference-72-tools)
9. [Dual-Scope REST API Guide](#9-dual-scope-rest-api-guide)
10. [Database Schema, Migrations, Deployment & Complete File Map](#10-database-schema-migrations-deployment--complete-file-map)
11. [Troubleshooting FAQ & Developer Extension Recipe](#11-troubleshooting-faq--developer-extension-recipe)

---

## 1. Overview & System Architecture

Instead of running a separate MCP bridge process or automating clicks in a browser, Next Egg embeds a **stateless Streamable HTTP MCP Server** natively inside FastAPI at `/api/v1/mcp`.

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ AI Client (Antigravity / Codex CLI / Claude / Cursor / Custom Script)      │
│   Authorization: Bearer egg_mcp_<secret>   (or X-API-Key: egg_mcp_<secret>) │
└───────────────────────────────────┬────────────────────────────────────────┘
                                    │ HTTPS POST /api/v1/mcp  (JSON-RPC 2.0)
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ Reverse Proxy Layer (Render Next.js Rewrite `/api/v1/:path*` or Nginx)     │
└───────────────────────────────────┬────────────────────────────────────────┘
                                    │ Internal HTTP -> 127.0.0.1:8000
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ FastAPI Backend (`backend/app/api/v1/endpoints/mcp.py`)                    │
│  1. Extract & SHA-256 hash API key -> verify active, unrevoked, unexpired  │
│  2. Attach hidden service actor (`User`, `is_service_account=True`)        │
│  3. Route JSON-RPC method (`initialize`, `tools/list`, `tools/call`, ...)  │
│  4. Dynamically filter tools by key's granted permission set               │
│  5. Validate Pydantic args -> Resolve entities -> Run business services    │
│  6. Write audit row to `activity_logs` (`action = "mcp.<tool_name>"`)      │
└───────────────────────────────────┬────────────────────────────────────────┘
                                    │ Async SQLAlchemy (`asyncpg` / `aiosqlite`)
                                    ▼
                         PostgreSQL (Neon / Self-Hosted)
```

### Protocol & Endpoint Behavior

| HTTP Request | Purpose | Response |
| :--- | :--- | :--- |
| `POST /api/v1/mcp` | JSON-RPC 2.0 requests & batches | `200 OK` (`application/json`, or `text/event-stream` if `Accept: text/event-stream` without `application/json`), or `202 Accepted` for JSON-RPC notifications (`notifications/...` or messages without `id`) |
| `GET /api/v1/mcp` | Disabled long-lived SSE stream | `405 Method Not Allowed` (`Allow: POST, DELETE, OPTIONS`) — stateless HTTP prevents Render/proxy SSE timeouts |
| `DELETE /api/v1/mcp` | Close stateless session | `200 OK` (`{"status": "session_closed"}`) |

- **Negotiated MCP Protocol Versions:** `2025-06-18`, `2025-03-26` (default), `2024-11-05`.
- **Supported JSON-RPC Methods:** `initialize`, `ping`, `tools/list`, `tools/call`, `resources/list`, `resources/read`, `prompts/list`, `prompts/get`.
- **Built-in MCP Resources:**
  - `egg://guide/daily-workflow` (`text/markdown`) — step-by-step workflow instructions embedded in the server.
  - `egg://key/permissions` (`application/json`) — current key ID, name, actor name (`MCP: <Key Name>`), active permission codes, and currently visible tool names.
- **Built-in MCP Prompts:**
  - `daily_entry_and_reconcile` (args: `raw_notes`, optional `physical_cash_in_hand`, optional `target_date`)
  - `end_of_day_cash_check` (args: optional `target_date`)

---

## 2. Admin UI (`/mcp-keys`) & RBAC Governance

### Who Can Manage Keys (`mcp_key.manage`)
- Management of MCP & API keys is protected by the Owner-only permission code **`mcp_key.manage`** (`module = "mcp"`).
- **Owner** always has `mcp_key.manage` and sees **MCP & API Keys** (`/mcp-keys`) in the dashboard sidebar.
- **Owner can delegate** `mcp_key.manage` to Admin or a custom role in **`/roles`** (`RolePermissionMatrix`).
- Non-Owner users (even if delegated `mcp_key.manage`) are blocked by `RoleService` from granting or revoking Owner-only permissions (`customer.ledger.summary.view`, `mcp_key.manage`) on roles.

### Key Lifecycle in `/mcp-keys`
1. **Create Key (`POST /api/v1/mcp-keys`):**
   - Enter `name` (1–120 chars), optional `description`, optional `expires_at` timestamp.
   - Pick a quick **Preset** (`daily_entry_add_only`, `full_ops_add_only`, `read_only`) OR check/uncheck individual permissions across module cards (filterable in the modal).
   - Generates `egg_mcp_<random_secret>` (`raw_api_key`). **This raw secret is returned once only** — the database stores only `key_prefix` (for display) and `SHA-256(raw_api_key)` (`key_hash`).
2. **Edit Key (`PUT /api/v1/mcp-keys/{key_id}`):**
   - Update `name`, `description`, `preset_code`, `permissions`, `is_active`, `expires_at`, or `clear_expires_at: true`.
   - Changing permissions takes effect immediately on the agent's next `tools/list` / `tools/call`.
3. **Instant Disable / Enable:** Toggle `is_active` anytime without losing audit history or changing the secret.
4. **Rotate Secret (`POST /api/v1/mcp-keys/{key_id}/rotate`):**
   - Generates a brand-new `egg_mcp_...` secret for the same key & permissions and immediately invalidates the old secret (revoked keys cannot be rotated).
5. **Permanent Revoke (`DELETE /api/v1/mcp-keys/{key_id}`):**
   - Sets `is_active = False`, `revoked_at = now()`, and deactivates the linked service account (`status = "inactive"`). Cannot be undone.
6. **Activity Log Tab (`GET /api/v1/mcp-keys/activity`):**
   - Paginated log of MCP key creations/updates/rotations/revocations (`entity_type = "mcp_key"`) and every MCP tool execution (`entity_type = "mcp_tool"`, `action = "mcp.<tool_name>"`).
   - Filterable by `key_id`, `status_filter` (`success` / `error`), and `tool_name` search.

### Management API Endpoints Reference
| Method & Path | Permission | Purpose |
| :--- | :--- | :--- |
| `GET /api/v1/mcp-keys/meta` | `mcp_key.manage` | Returns `endpoint_path` (`/api/v1/mcp`), 76-item catalog, 3 presets, and 19 forbidden codes |
| `GET /api/v1/mcp-keys` | `mcp_key.manage` | List all active, disabled, expired, and revoked keys |
| `POST /api/v1/mcp-keys` | `mcp_key.manage` | Create key + hidden `MCP: <name>` service user; returns `raw_api_key` once |
| `PUT /api/v1/mcp-keys/{key_id}` | `mcp_key.manage` | Update metadata, scope, `is_active`, or expiry |
| `POST /api/v1/mcp-keys/{key_id}/rotate` | `mcp_key.manage` | Rotate secret and return new `raw_api_key` once |
| `DELETE /api/v1/mcp-keys/{key_id}` | `mcp_key.manage` | Permanently revoke key and deactivate its service actor |
| `GET /api/v1/mcp-keys/activity` | `mcp_key.manage` | Paginated MCP audit logs (`page`, `size`, `key_id`, `tool_name`, `status_filter`) |

---

## 3. Client Setup (Antigravity, Codex CLI, Claude, Cursor & cURL)

Use your deployed HTTPS origin (e.g. `https://your-app.onrender.com`) or local backend/frontend URL (e.g. `http://127.0.0.1:8000` or `http://localhost:3000`).

### Option A: Antigravity (`mcp_config.json`)

```json
{
  "mcpServers": {
    "next_egg": {
      "serverUrl": "https://your-domain.com/api/v1/mcp",
      "headers": {
        "Authorization": "Bearer egg_mcp_<YOUR_SECRET_KEY>"
      }
    }
  }
}
```

### Option B: Codex CLI (`~/.codex/config.toml`)

```toml
[mcp_servers.next_egg]
url = "https://your-domain.com/api/v1/mcp"
http_headers = { Authorization = "Bearer egg_mcp_<YOUR_SECRET_KEY>" }
```

### Option C: Claude Desktop / Claude Code / Cursor

```json
{
  "mcpServers": {
    "next_egg": {
      "type": "http",
      "url": "https://your-domain.com/api/v1/mcp",
      "headers": {
        "Authorization": "Bearer egg_mcp_<YOUR_SECRET_KEY>"
      }
    }
  }
}
```

### Option D: cURL Quick Diagnostics (Test Connection in 10 Seconds)

```bash
# 1. Handshake (initialize)
curl -s -X POST "https://your-domain.com/api/v1/mcp" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer egg_mcp_<YOUR_SECRET_KEY>" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
      "protocolVersion": "2025-03-26",
      "capabilities": {},
      "clientInfo": {"name": "curl-check", "version": "1.0"}
    }
  }'

# 2. List tools visible to this API key
curl -s -X POST "https://your-domain.com/api/v1/mcp" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer egg_mcp_<YOUR_SECRET_KEY>" \
  -d '{"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}'

# 3. Read today's Cash Book via MCP
curl -s -X POST "https://your-domain.com/api/v1/mcp" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer egg_mcp_<YOUR_SECRET_KEY>" \
  -d '{
    "jsonrpc": "2.0",
    "id": 3,
    "method": "tools/call",
    "params": {"name": "get_cash_book", "arguments": {}}
  }'
```

> Tip: `/mcp-keys` generates these exact snippets with your live domain pre-filled inside the **Setup** / **Secret Key** modal (`frontend/src/components/mcp/mcp-key-secret-modal.tsx`).

---

## 4. Daily Entry & Cash-in-Hand Reconciliation Playbook

For daily business entry, always follow the **Dry-Run First -> Review & Clarify -> Atomic Commit Once** workflow.

### Step 1: Dry-Run Simulation (`reconcile_daily_cash`)

The agent sends all parsed Sales, Collections, Expenses, and Cash Outs plus your counted **`physical_cash_in_hand`** (and optional `target_date` `YYYY-MM-DD`, which otherwise defaults to today in the configured business timezone):

```json
{
  "target_date": "2026-11-23",
  "physical_cash_in_hand": 24500.0,
  "sales": [
    {
      "customer": "page 12",
      "paid_amount": 11800.0,
      "items": [
        { "product": "Brown Egg", "quantity": 1000, "unit_price": 11.8 }
      ]
    },
    {
      "customer": "Rahim Traders",
      "paid_amount": 0.0,
      "notes": "Full due",
      "items": [
        { "product": "White Egg", "quantity": 500, "total_price": 5500.0, "pricing_mode": "total_price" }
      ]
    }
  ],
  "collections": [
    {
      "customer": "15",
      "amount": 15000.0,
      "discount_amount": 0.0,
      "payment_method": "cash"
    }
  ],
  "expenses": [
    {
      "category": "Transport",
      "amount": 1200.0,
      "payment_method": "Cash",
      "description": "Pickup van"
    }
  ],
  "cash_outs": [
    {
      "amount": 2000.0,
      "reason": "Owner Cash Withdrawal"
    }
  ]
}
```

#### What `reconcile_daily_cash` Validates Without Modifying Any DB Row
1. **Entity Resolution:** Resolves every customer (`ID`, `customer_code`, `physical_page_number`, or name), product (`product_type == "FARM"` blocked from normal sales), and expense category (`ensure_default_categories` runs automatically). Missing/inactive references go into `errors`, and multiple matches go into `ambiguities` with `candidates`.
2. **Pricing & Stock/Due Guards:**
   - Supports both `pricing_mode: "unit_price"` (`quantity * unit_price`) and `pricing_mode: "total_price"` (authoritative line total). If `unit_price` and `total_price` are omitted, defaults to product `selling_price`.
   - Rejects collection `amount + discount_amount` if it exceeds that customer's simulated due (including sales earlier in the same batch).
3. **Product Cash vs. Due Unit Tally (`product_units_breakdown`):**
   Each product shows:
   - `total_units`
   - `cash_sale_units` (when `due_amount <= 0`)
   - `due_sale_units` (when `paid_amount <= 0`)
   - `partial_sale_units` (partial payment sales)
4. **Authoritative Cash-in-Hand Calculation:**
   - Reads existing day Cash Book (`cash_in_hand`) + `pending_sales_paid` + `pending_collections_cash` - `pending_expenses_cash` - `pending_cash_outs` = `projected_cash_in_hand`.
   - Compares `physical_cash_in_hand - projected_cash_in_hand` to emit:
     - `EXACT_MATCH` (`|difference| < 0.01`)
     - `CASH_SURPLUS` (`difference > 0` — possibly a missing cash sale or collection)
     - `CASH_SHORTAGE` (`difference < 0` — possibly an unrecorded expense, cash-out, or unpaid due marked as paid)
     - `PROJECTED_ONLY` (when `physical_cash_in_hand` was omitted)

#### Example `reconcile_daily_cash` Response Structure
```json
{
  "ready_to_commit": true,
  "target_date": "2026-11-23",
  "timezone": "Asia/Dhaka",
  "currency_symbol": "৳",
  "errors": [],
  "ambiguities": [],
  "existing_cash_book": {
    "previous_balance": 0.0,
    "today_cash_received": 900.0,
    "today_cash_expense": 0.0,
    "today_cash_out": 0.0,
    "total_refund_paid": 0.0,
    "cash_in_hand": 900.0
  },
  "pending_summary": {
    "sales_count": 2,
    "sales_grand_total": 17300.0,
    "sales_cash_paid": 11800.0,
    "sales_due_created": 5500.0,
    "collections_count": 1,
    "collections_cash_received": 15000.0,
    "collections_non_cash": 0.0,
    "expenses_count": 1,
    "expenses_cash_paid": 1200.0,
    "expenses_non_cash": 0.0,
    "cash_outs_count": 1,
    "cash_outs_total": 2000.0,
    "net_pending_cash_in": 26800.0,
    "net_pending_cash_out": 3200.0,
    "product_units_breakdown": [
      {
        "product_id": "...",
        "product_name": "Brown Egg",
        "unit": "Pcs",
        "total_units": 1000.0,
        "cash_sale_units": 1000.0,
        "due_sale_units": 0.0,
        "partial_sale_units": 0.0
      }
    ]
  },
  "projected_cash_in_hand": 24500.0,
  "physical_cash_in_hand": 24500.0,
  "difference": 0.0,
  "reconciliation_status": "EXACT_MATCH",
  "reconciliation_message": "EXACT MATCH: Physical cash (৳24,500.00) matches projected Cash in Hand (৳24,500.00).",
  "resolved_preview": { "...": "Resolved IDs, page numbers, and normalized UTC timestamps" }
}
```

### Step 2: Confirmation & Atomic Commit (`commit_daily_batch`)

Once the user confirms the dry-run summary, the agent calls `commit_daily_batch` with the same items plus:
- `idempotency_key` (required, 4–128 chars, e.g. `"daily-2026-11-23-close-1"`)
- `require_cash_match` (optional boolean, default `false`; if `true` and `physical_cash_in_hand` is provided, rejects unless `reconciliation_status == "EXACT_MATCH"`)

**Atomicity & Retry Guarantees:**
- Permissions are checked per submitted section (`sales.create` for `sales`, `collection.create` for `collections`, `expense.create` for `expenses`, `accounts.cash_out.create` for `cash_outs`). Empty sections require no extra permission.
- All records (`Sale` + FIFO inventory consumption + `CustomerCollection` + `Expense` + `CashOut` + `McpIdempotencyRecord` + `ActivityLog`) commit in a **single database transaction** (`commit=False` on inner service calls). Any mid-batch failure rolls back everything cleanly (`0` partial entries).
- Re-sending the same `idempotency_key` with the **exact same payload** returns the stored response with `"idempotent_replay": true` (no duplicates).
- Re-sending the same `idempotency_key` with a **different payload** fails cleanly with a conflict error (`ConflictException`).

> Note: Standalone `create_sale`, `create_collection`, `create_expense`, and `create_cash_out` tools also accept an optional `idempotency_key` stored in `mcp_idempotency_records`.

---

## 5. Copy-Paste Daily AI Prompts (Banglish / Bengali & English)

### Prompt 1: End-of-Day Bulk Entry + Cash Matching
> আজকের হিসাব এন্ট্রি দাও (তারিখ `2026-11-23`, আমার হাতে নগদ ক্যাশ আছে `42,500` টাকা):
> - Page 12: লাল ডিম 2000 পিস 11.50 টাকা করে (নগদ পুরোটা পরিশোধ)
> - করিম এন্টারপ্রাইজ (Page 7): সাদা ডিম 1500 পিস মোট 16,500 টাকা, পুরোটা বাকি
> - Page 19 থেকে বাকি কালেকশন: 10,000 টাকা (cash)
> - খরচ (Transport): ভ্যান ভাড়া 800 টাকা
> - Cash Out: মালিক নিল 5,000 টাকা
>
> প্রথমে `reconcile_daily_cash` দিয়ে dry-run করে Cash-in-Hand মিলেছে কিনা এবং কোন প্রোডাক্ট নগদ/বাকি কত পিস গেছে দেখাও। আমি কনফার্ম করলে তারপর `commit_daily_batch` চালাবে।

### Prompt 2: Page Number দিয়ে Customer Due & Ledger চেক
> `page 12` এবং `"রহিম"` নামের কাস্টমারদের বর্তমান বাকি ও সাম্প্রতিক লেজার দেখাও (`get_customer_ledger`, `get_customer_dues_summary`)। কেউ অস্পষ্ট থাকলে ক্যান্ডিডেট লিস্ট দেখাও, আন্দাজে কিছু ধরবে না।

### Prompt 3: দিনের শেষ Stock & Cash Audit
> `get_cash_book`, `get_daily_cash_report`, `get_daily_stock_report` এবং `get_cash_out_report` চেক করে আজকের ওপেনিং, ক্যাশ বিক্রি, কালেকশন, খরচ, ক্যাশ আউট, ক্লোজিং ক্যাশ ও ডিমের অবশিষ্ট স্টক সংক্ষেপে দাও।

---

## 6. Smart Entity Resolver (`backend/app/mcp/resolver.py`)

MCP tools never force an AI agent to guess database UUIDs, and **never silently auto-create missing entities** (to prevent typo duplicates like `"Rahim"` vs `"Raheem"`).

### Customer Lookup Order (`resolve_customer`)
1. **Exact UUID (`Customer.id`)**
2. **Exact Customer Code (`Customer.customer_code`)** — case-insensitive
3. **Exact Physical Ledger Page Number (`Customer.physical_page_number`)** — automatically strips common prefixes: `"page no."`, `"page no"`, `"page#"`, `"page "`, `"p."`, `"pg."`, `"pg "`, `"#"` (so `"page 12"`, `"p. 12"`, `"#12"`, `"12"` all match `"12"`)
4. **Exact Name (`Customer.name`)** — trimmed, case-insensitive
5. **Partial Match (`ILIKE`)** across `name`, `phone`, `customer_code`, `physical_page_number` (up to 15 rows checked)

### Other Resolvers
- **`resolve_product`:** Matches `id` -> `product_code` or `barcode` -> exact `name` -> partial `ILIKE` on `name`/`product_code`/`barcode`. Excludes `product_type == "FARM"` unless `allow_farm=True` (prevents Farm entities from being sold as trading products).
- **`resolve_expense_category`:** Calls `expense_service.ensure_default_categories(db)` first, then matches `id` -> exact `name` -> partial `ILIKE` on `name`.
- **`resolve_supplier`:** Matches `id` -> `supplier_code` -> exact `name` -> partial `ILIKE` on `name`/`company_name`/`phone`/`supplier_code`.
- **`resolve_farm`:** Matches `id` -> `code` -> exact `name` -> partial `ILIKE` on `name`/`code`.

### Structured Error Kinds (`EntityResolutionError`)
When resolution stops, tools return structured JSON (`isError: true`) with:
- `"error_type": "ambiguous"` + `"candidates": [...]` — agent asks user which exact ID/code/page to pick
- `"error_type": "not_found"` — agent asks user to clarify or explicitly calls `create_customer` / `create_product` / etc. if the key permits it
- `"error_type": "inactive"` or `"error_type": "invalid"`

---

## 7. Security Model, Presets, Guardrails & Service Actor Isolation

### Permission Presets (`backend/app/mcp/permissions.py`)

| Preset Code | Label | Count | Exact Scope Summary |
| :--- | :--- | :---: | :--- |
| `daily_entry_add_only` | **Daily Entry (Add-Only)** | `20` | `dashboard.view`, `customer.{view,create,due.view,physical_page.manage}`, `product.view`, `sales.{view,create}`, `collection.{view,create}`, `expense.{category.view,view,create}`, `accounts.cash_book.view`, `accounts.cash_out.create`, `cash_out.view`, `cash_report.view`, `stock_report.view`, `cash_out_report.view`, `reports.view` |
| `full_ops_add_only` | **Full Operations (Add-Only)** | `47` | All `daily_entry_add_only` permissions + `product.create`, `supplier.{view,create}`, `purchase.{view,create}`, `supplier_payment.{view,create}`, `sale_return.{view,create}`, `product_return.{view,create}`, `expense.category.create`, `farm.{view,create,production.view,production.create,delivery.view,delivery.create,report}`, `dashboard.filtered.view`, and module report view permissions |
| `read_only` | **Read-Only Analyst** | `31` | All `category == "view"` catalog permissions **except** `customer.ledger.summary.view` (which remains opt-in) |

> Edit & Soft-Delete permissions (`*.edit`, `*.delete`) are **never** included in any preset — Owner must opt-in per key via checkboxes.  
> Custom keys are validated against the **76-code `MCP_PERMISSION_CATALOG`**.

### Dynamic Tool Hiding + Execution Enforcement
- `tools/list` filters `MCP_TOOLS` using `tool.is_allowed(ctx.permissions)`: unpermitted tools are **completely hidden** from the AI agent.
- `tools/call` re-evaluates `tool.is_allowed(ctx.permissions)` at runtime and rejects unauthorized calls with `"error": "permission_denied"`.

### Hard Guardrails — Never Exposed to MCP or REST API Keys

#### 19 Forbidden Permission Codes (`FORBIDDEN_MCP_PERMISSION_CODES`)
Even `POST /api/v1/mcp-keys` and `PUT /api/v1/mcp-keys/{id}` reject creating/updating any key with:
- `user.view`, `user.create`, `user.edit`, `user.delete`
- `role.view`, `role.edit`
- `settings.view`, `settings.edit`
- `mcp_key.manage`
- `customer.balance.adjust`, `customer.balance.adjustment.delete`, `supplier.balance.adjust`, `supplier.balance.adjustment.delete`
- `profile.view`, `profile.edit`, `calculator.view`
- `sales.print`, `sales.report.export`, `expense.report.export`

#### Hard-Blocked REST Routes for API Keys (`403 Forbidden`)
In `backend/app/dependencies/auth.py` (`API_KEY_BLOCKED_PATH_SEGMENTS`), API keys are blocked from:
- Paths containing: `/hard-delete`, `/mcp-keys`, `/users`, `/roles`, `/permissions`, `/settings`, `/balance-adjustments`, `/customer-balance-adjustments`, `/supplier-balance-adjustments`, `/adjust-balance`, `/correct-stock`, `/auth/recovery`, `/calculators`
- Any request with query parameter `?mode=hard`
- Non-`GET` requests to `/profile`
- **Permanent Hard-Deletes** are never exposed as MCP tools; delete tools in MCP call soft-delete only.

### Hidden Bot Service Actor & Isolation
Every MCP API key creates a dedicated `User` record (`role = employee`, `status = active`, unguessable random password hash, `is_service_account = True`, `full_name = "MCP: <Key Name>"`):
- **Attribution:** Sales, collections, expenses, cash-outs, and `activity_logs` show `MCP: <Key Name>` as the creator.
- **Strict Isolation:**
  - `auth_service.authenticate_user`, `login`, and `refresh_access_token` reject `is_service_account=True` (cannot log in via password or refresh cookie, cannot be put into recovery mode).
  - `user_repository` excludes `is_service_account=True` from paginated `/api/v1/users` lists, direct `get_user`, updates/deletes, and `role_repository` `user_count`.
  - If an API key is renamed or revoked, its service user name/status updates automatically (`MCP: <New Name>` / `status="inactive"`).

---

## 8. Complete MCP Tool Reference (72 Tools)

### Daily Bulk & Cash-in-Hand (2)
| Tool | Hint | Required Permission(s) |
| :--- | :--- | :--- |
| `reconcile_daily_cash` | read-only | `accounts.cash_book.view` OR `cash_report.view` |
| `commit_daily_batch` | write (idempotent) | Per submitted non-empty section: `sales.create`, `collection.create`, `expense.create`, `accounts.cash_out.create` |

### Customers (6)
| Tool | Hint | Required Permission(s) |
| :--- | :--- | :--- |
| `search_customers` | read-only | `customer.view` OR `customer.due.view` |
| `get_customer_ledger` | read-only | `customer.view` |
| `get_customer_dues_summary` | read-only | `customer.due.view` |
| `create_customer` | write | `customer.create` |
| `update_customer` | write | `customer.edit` OR `customer.physical_page.manage` *(updating non-page fields requires `customer.edit`)* |
| `delete_customer` | soft-delete | `customer.delete` |

### Products (4)
| Tool | Hint | Required Permission(s) |
| :--- | :--- | :--- |
| `search_products` | read-only | `product.view` |
| `create_product` | write | `product.create` |
| `update_product` | write | `product.edit` |
| `delete_product` | soft-delete | `product.delete` |

### Sales (4)
| Tool | Hint | Required Permission(s) |
| :--- | :--- | :--- |
| `list_sales` | read-only | `sales.view` |
| `create_sale` | write | `sales.create` |
| `update_sale` | write | `sales.edit` |
| `delete_sale` | soft-delete | `sales.delete` |

### Customer Collections (4)
| Tool | Hint | Required Permission(s) |
| :--- | :--- | :--- |
| `list_collections` | read-only | `collection.view` |
| `create_collection` | write | `collection.create` |
| `update_collection` | write | `collection.edit` |
| `delete_collection` | soft-delete | `collection.delete` |

### Expenses & Expense Categories (6)
| Tool | Hint | Required Permission(s) |
| :--- | :--- | :--- |
| `list_expense_categories` | read-only | `expense.category.view` OR `expense.view` OR `expense.create` |
| `create_expense_category` | write | `expense.category.create` |
| `list_expenses` | read-only | `expense.view` |
| `create_expense` | write | `expense.create` |
| `update_expense` | write | `expense.edit` |
| `delete_expense` | soft-delete | `expense.delete` |

### Cash Book & Cash Out (5)
| Tool | Hint | Required Permission(s) |
| :--- | :--- | :--- |
| `get_cash_book` | read-only | `accounts.cash_book.view` OR `reports.view` |
| `list_cash_outs` | read-only | `cash_out.view` |
| `create_cash_out` | write | `accounts.cash_out.create` |
| `update_cash_out` | write | `cash_out.edit` |
| `delete_cash_out` | soft-delete | `cash_out.delete` |

### Suppliers & Supplier Payments (9)
| Tool | Hint | Required Permission(s) |
| :--- | :--- | :--- |
| `search_suppliers` | read-only | `supplier.view` |
| `get_supplier_ledger` | read-only | `supplier.view` |
| `create_supplier` | write | `supplier.create` |
| `update_supplier` | write | `supplier.edit` |
| `delete_supplier` | soft-delete | `supplier.delete` |
| `list_supplier_payments` | read-only | `supplier_payment.view` |
| `create_supplier_payment` | write | `supplier_payment.create` |
| `update_supplier_payment` | write | `supplier_payment.edit` |
| `delete_supplier_payment` | soft-delete | `supplier_payment.delete` |

### Purchases (4)
| Tool | Hint | Required Permission(s) |
| :--- | :--- | :--- |
| `list_purchases` | read-only | `purchase.view` |
| `create_purchase` | write | `purchase.create` |
| `update_purchase` | write | `purchase.edit` |
| `delete_purchase` | soft-delete | `purchase.delete` |

### Sale Returns & Product Returns (8)
| Tool | Hint | Required Permission(s) |
| :--- | :--- | :--- |
| `list_sale_returns` | read-only | `sale_return.view` |
| `create_sale_return` | write | `sale_return.create` |
| `update_sale_return` | write | `sale_return.edit` |
| `delete_sale_return` | soft-delete | `sale_return.delete` |
| `list_product_returns` | read-only | `product_return.view` |
| `create_product_return` | write | `product_return.create` |
| `update_product_return` | write | `product_return.edit` |
| `delete_product_return` | soft-delete | `product_return.delete` |

### Farm Operations (13)
| Tool | Hint | Required Permission(s) |
| :--- | :--- | :--- |
| `list_farms` | read-only | `farm.view` |
| `create_farm` | write | `farm.create` |
| `update_farm` | write | `farm.edit` |
| `delete_farm` | soft-delete | `farm.delete` |
| `list_farm_productions` | read-only | `farm.production.view` |
| `create_farm_production` | write | `farm.production.create` |
| `update_farm_production` | write | `farm.production.edit` |
| `delete_farm_production` | soft-delete | `farm.production.delete` |
| `list_farm_deliveries` | read-only | `farm.delivery.view` |
| `create_farm_delivery` | write | `farm.delivery.create` |
| `update_farm_delivery` | write | `farm.delivery.edit` |
| `delete_farm_delivery` | soft-delete | `farm.delivery.delete` |
| `get_farm_report` | read-only | `farm.report` |

### Dashboard & Reports (7)
| Tool | Hint | Required Permission(s) |
| :--- | :--- | :--- |
| `get_dashboard_overview` | read-only | `dashboard.view` OR `dashboard.filtered.view` |
| `get_daily_cash_report` | read-only | `cash_report.view` |
| `get_daily_stock_report` | read-only | `stock_report.view` |
| `get_sales_report` | read-only | `reports.view` OR `sales.report.view` |
| `get_expense_report` | read-only | `expense.report.view` |
| `get_collection_report` | read-only | `reports.view` OR `collection.report` |
| `get_cash_out_report` | read-only | `cash_out_report.view` |

> **Restricted Fields Inside Read Tools:**
> - `get_customer_ledger` hides summary financial cards (`total_sales`, `total_collections`, `current_due`, `net_due`, etc.) unless the key holds `customer.ledger.summary.view`.
> - `get_dashboard_overview` only returns date-filtered metrics when `start_date`/`end_date` is passed **and** the key holds `dashboard.filtered.view`.

---

## 9. Dual-Scope REST API Guide

Any `egg_mcp_...` API key also works against allowed FastAPI REST endpoints under `/api/v1/*`:

```bash
# Using Authorization: Bearer
curl -s "https://your-domain.com/api/v1/customers?search=12" \
  -H "Authorization: Bearer egg_mcp_<YOUR_SECRET_KEY>"

# Or using X-API-Key
curl -s "https://your-domain.com/api/v1/accounts/cash-book" \
  -H "X-API-Key: egg_mcp_<YOUR_SECRET_KEY>"
```

- **`GET /api/v1/auth/me`**: Returns the linked service account (`MCP: <Key Name>`) and the API key's exact `permissions` array.
- **`POST /api/v1/accounts/cash-out`**: Uses `RequirePermission("cash_out.view", api_key_permissions="accounts.cash_out.create")` so human RBAC (`cash_out.{view,edit,delete}`) remains unchanged while API keys must explicitly hold `accounts.cash_out.create`.
- **`GET /api/v1/customers/{id}/ledger`**: Respects `customer.ledger.summary.view` on API keys (`summary_restricted: true` when absent).
- **`GET /api/v1/dashboard/summary`**: Enforces `dashboard.filtered.view` when `start_date`/`end_date` filters are requested via API key.
- **Unauthenticated Branding Endpoint Exception:** `GET /api/v1/settings/business` uses `get_optional_current_user` for public login branding and treats API keys as anonymous (`None`); authenticated settings routes like `PUT /api/v1/settings/business` and `GET /api/v1/settings/supplier-print` return `403 Forbidden` for API keys.

---

## 10. Database Schema, Migrations, Deployment & Complete File Map

### Database Changes
1. **`users.is_service_account`** (`BOOLEAN NOT NULL DEFAULT false`, indexed `ix_users_is_service_account`)
2. **`mcp_api_keys`**: `id`, `created_at`, `updated_at`, `is_deleted`, `name`, `description`, `key_prefix`, `key_hash` (unique), `permissions_json`, `preset_code`, `is_active`, `expires_at`, `last_used_at`, `usage_count`, `service_user_id` (unique FK -> `users.id` `ON DELETE RESTRICT`), `created_by_id` (FK -> `users.id` `ON DELETE SET NULL`), `revoked_at`.
3. **`mcp_idempotency_records`**: `id`, `created_at`, `updated_at`, `is_deleted`, `mcp_api_key_id` (FK -> `mcp_api_keys.id` `ON DELETE CASCADE`), `idempotency_key`, `operation`, `request_hash`, `response_json`, with unique constraint `uq_mcp_idempotency_key (mcp_api_key_id, operation, idempotency_key)`.
4. **Seeded Permission:** `mcp_key.manage` (`module = "mcp"`), excluded from default Admin/Employee seed lists in `backend/app/db/seed.py`.

### Migration & Render/Docker Startup Compatibility
- Alembic migration: `backend/alembic/versions/f8a9b0c1d2e3_add_mcp_api_keys_and_idempotency.py` (`down_revision = "e1f2a3b4c5d6"`).
- Root `start.sh` imports `app.models.Base`, runs `alembic upgrade head`, then `Base.metadata.create_all`, then `ensure_compat_columns` (adds `users.is_service_account` + index safely if missing on an existing DB with a diverged `alembic_version`), and finally runs `seed_initial_data`.

### Complete File Map
**Backend (Core MCP Package):**
- `backend/app/mcp/__init__.py`
- `backend/app/mcp/permissions.py` — 76-perm catalog, 3 presets, 19 forbidden codes, `validate_mcp_permissions`
- `backend/app/mcp/resolver.py` — Smart Entity Resolver (UUID, code, physical page `#`, exact/partial name)
- `backend/app/mcp/batch_service.py` — `reconcile_daily_cash`, atomic `commit_daily_batch`, `run_with_idempotency`
- `backend/app/mcp/tools.py` — 72 Pydantic-validated `MCP_TOOLS` + `_write_tool_audit` + `_dump`
- `backend/app/mcp/protocol.py` — JSON-RPC 2.0 handler, capabilities, resources & prompts

**Backend (Models, Auth, Services, Endpoints, Migration & Tests):**
- `backend/app/models/mcp_api_key.py`, `backend/app/models/mcp_idempotency.py`, `backend/app/models/user.py`, `backend/app/models/__init__.py`
- `backend/app/schemas/mcp_key.py`, `backend/app/core/security.py`
- `backend/app/services/mcp_key_service.py`, `backend/app/services/role_service.py`, `backend/app/services/auth_service.py`, `backend/app/services/user_service.py`
- `backend/app/services/{sale,customer_collection,expense,cash_out,cash_book}_service.py` (`commit: bool = True`, collision-safe voucher numbers, UTC datetime normalization)
- `backend/app/repositories/{user,role}_repository.py`
- `backend/app/dependencies/{auth,permissions}.py`
- `backend/app/api/v1/endpoints/{mcp,mcp_keys,accounts,auth,customers,dashboard}.py`, `backend/app/api/v1/router.py`
- `backend/app/db/seed.py`
- `backend/alembic/versions/f8a9b0c1d2e3_add_mcp_api_keys_and_idempotency.py`
- `backend/tests/test_mcp_server.py`

**Frontend (Admin UI) & Ops:**
- `frontend/src/app/(dashboard)/mcp-keys/page.tsx`
- `frontend/src/components/mcp/mcp-key-form-modal.tsx`
- `frontend/src/components/mcp/mcp-key-secret-modal.tsx`
- `frontend/src/components/layout/sidebar.tsx`, `frontend/src/components/roles/role-permission-matrix.tsx`
- `frontend/src/services/api.ts`, `frontend/src/types/mcp_key.ts`, `frontend/src/types/index.ts`
- `start.sh`

---

## 11. Troubleshooting FAQ & Developer Extension Recipe

### Common Errors & Fixes

| Symptom / Error | Cause | Fix |
| :--- | :--- | :--- |
| `HTTP 401` / JSON-RPC `-32001` | Missing `egg_mcp_...` header, disabled/revoked/expired key, or wrong secret | Check `Authorization: Bearer egg_mcp_...` or `X-API-Key`; verify key is **Active** & unexpired in `/mcp-keys`, or **Rotate** key |
| `HTTP 405 Method Not Allowed` on `/api/v1/mcp` | Client sent `GET /api/v1/mcp` expecting an SSE stream | Configure client as Streamable **HTTP** (`POST /api/v1/mcp`), matching snippets in Section 3 |
| Expected tool missing from `tools/list` | Key does not hold the tool's required permission(s) | Edit the key in `/mcp-keys` and check the needed permission (or switch preset / enable edit or soft-delete) |
| `EntityResolutionError` (`ambiguous` / `not_found`) | Multiple customers/products matched, or entity does not exist yet | Pick exact `id`, `customer_code`, or `physical_page_number` (`"page 12"`) from `candidates`, or create entity explicitly first |
| `"Farm product ... cannot be used in regular sales/purchases"` | Attempted to sell/buy a `product_type == "FARM"` record as trading stock | Use the trading egg product or farm tools (`create_farm_production` / `create_farm_delivery`) |
| `CASH_SHORTAGE` or `CASH_SURPLUS` | Counted physical cash differs from Cash Book + pending entries | Check for unrecorded expenses/cash-outs (`SHORTAGE`) or unrecorded cash sales/collections (`SURPLUS`) before committing |
| `Idempotency key '...' was already used ... with a different payload` | Reused an old `idempotency_key` after editing batch items | Generate a fresh unique `idempotency_key` (e.g. append `-v2` or new timestamp) |
| `HTTP 403` on REST call with API key | Endpoint is in blocked admin/hard-delete routes or key lacks that permission | Administrative/hard-delete/balance-adjustment/settings actions require a human Owner/Admin session by design |

### Adding a New MCP Tool (3 Steps)
1. Define a Pydantic `Args` model (`class MyToolArgs(BaseModel): ...`) and async handler (`async def _tool_my_action(db, ctx, args) -> Dict[str, Any]: ...`) in `backend/app/mcp/tools.py`.
2. Append `McpToolDefinition(name=..., description=..., required_permissions=[...], args_model=MyToolArgs, handler=_tool_my_action, read_only=..., destructive=...)` to `MCP_TOOLS` in `backend/app/mcp/tools.py` using existing catalog permissions from `backend/app/mcp/permissions.py`.
3. Add assertions to `backend/tests/test_mcp_server.py` and run the test suites:

```bash
# Backend MCP + RBAC tests
cd backend
DATABASE_URL="sqlite+aiosqlite:///:memory:" pytest \
  tests/test_mcp_server.py \
  tests/test_employee_seed_isolation.py \
  tests/test_customer_ledger_summary_rbac.py \
  tests/test_customer_physical_page.py -v

# Frontend TypeScript & production build check
cd ../frontend
npx tsc --noEmit && npm run build
```
