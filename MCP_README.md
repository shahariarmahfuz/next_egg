# Next Egg — Remote MCP Server & Scoped API Keys Guide

A native **Remote Streamable HTTP MCP (Model Context Protocol) Server** and **Dual-Scope API Key System** built directly inside the **Next Egg** FastAPI backend (`/api/v1/mcp`).

This enables AI coding/productivity agents (**Antigravity**, **Codex CLI**, **Claude Desktop / Code**, **Cursor**, or custom automation scripts) to record daily egg sales, cash/due units, customer collections, expenses, cash-outs, purchases, returns, farm logs, and perform **Cash-in-Hand reconciliation** directly over HTTP with zero browser automation.

---

## Table of Contents

1. [Architecture & Transport](#1-architecture--transport)
2. [Quick Start via Admin UI (`/mcp-keys`)](#2-quick-start-via-admin-ui-mcp-keys)
3. [Client Configuration Snippets](#3-client-configuration-snippets)
4. [Daily Entry & Cash-in-Hand Reconciliation Workflow](#4-daily-entry--cash-in-hand-reconciliation-workflow)
5. [Permission Presets, Dynamic Filtering & Guardrails](#5-permission-presets-dynamic-filtering--guardrails)
6. [Complete MCP Tool Reference (72 Tools)](#6-complete-mcp-tool-reference-72-tools)
7. [REST API Dual-Scope Authentication](#7-rest-api-dual-scope-authentication)
8. [Database Migration, Startup Compatibility & Testing](#8-database-migration-startup-compatibility--testing)

---

## 1. Architecture & Transport

- **Endpoint:** `POST /api/v1/mcp` (`application/json` or `text/event-stream` JSON-RPC 2.0 responses)
  - `GET /api/v1/mcp` intentionally returns `405 Method Not Allowed` (stateless Streamable HTTP transport — no long-lived SSE connections that time out on Render/Next.js proxies).
  - `DELETE /api/v1/mcp` returns `200 {"status": "session_closed"}`.
- **Single-Container Ready:** Routes cleanly through the existing Next.js `/api/v1/:path*` rewrite and Nginx `/api/` proxy — no separate sidecar process or extra port required.
- **Supported JSON-RPC Methods:** `initialize`, `ping`, `tools/list`, `tools/call`, `resources/list`, `resources/read`, `prompts/list`, `prompts/get`.
- **Supported Protocol Versions:** `2025-06-18`, `2025-03-26` (default), `2024-11-05`.
- **Built-in MCP Resources & Prompts:**
  - Resources: `egg://guide/daily-workflow` (Markdown guide), `egg://key/permissions` (active key scope & visible tools)
  - Prompts: `daily_entry_and_reconcile`, `end_of_day_cash_check`
- **Dual-Scope Credentials:** API keys use prefix `egg_mcp_...`, are stored as **SHA-256 hashes**, are displayed **only once** at creation/rotation, and authenticate **both** `/api/v1/mcp` and `/api/v1/*` REST APIs via:
  - `Authorization: Bearer egg_mcp_...`
  - or `X-API-Key: egg_mcp_...`

---

## 2. Quick Start via Admin UI (`/mcp-keys`)

### RBAC Governance (`mcp_key.manage`)
- Key management is protected by the Owner-only permission **`mcp_key.manage`**.
- **Owner** can create, configure, enable/disable, rotate, revoke keys, inspect logs, and optionally delegate `mcp_key.manage` to another role (e.g., Admin) via **`/roles`**.
- Non-Owner users cannot self-grant or revoke `mcp_key.manage`.

### Creating Your First Key
1. Log in as **Owner**.
2. Open **MCP & API Keys** (`/mcp-keys`) from the dashboard sidebar.
3. Click **Create Key**, enter a label (for example, `Daily Entry Bot`), optionally set an expiration date, and choose a preset — **`Daily Entry (Add-Only)`** is recommended for daily sales & cash matching.
4. Immediately copy and save the generated `egg_mcp_...` secret (only its prefix is retained afterward; if lost, use **Rotate**).
5. Copy the ready-to-use configuration block from the modal tabs (**Antigravity**, **Codex**, **Claude / Cursor**, or **cURL**).

### Managing Keys & Monitoring
- **Instant Toggle:** Enable/disable any key without deleting its history.
- **Rotate Secret:** Generates a fresh `egg_mcp_...` secret while keeping the key's permissions and audit trail, immediately invalidating the old secret.
- **Revoke Permanently:** Permanently disables the key (`revoked_at`) and deactivates its service actor.
- **Activity Log Tab:** Paginated audit log (`/api/v1/mcp-keys/activity`) filterable by Key ID, tool/action name search, and status (`success` / `error`).

---

## 3. Client Configuration Snippets

Replace `https://your-domain.com` with your deployed Next Egg URL (or `http://localhost:3000` / `http://127.0.0.1:8000` locally) and `egg_mcp_...` with your secret key.

### Antigravity (`mcp_config.json`)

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

### Codex CLI (`config.toml`)

```toml
[mcp_servers.next_egg]
url = "https://your-domain.com/api/v1/mcp"
http_headers = { Authorization = "Bearer egg_mcp_<YOUR_SECRET_KEY>" }
```

### Claude Desktop / Cursor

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

### cURL Quick Verification

```bash
# Test MCP initialize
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
      "clientInfo": {"name": "curl-test", "version": "1.0"}
    }
  }'

# Test Dual-Scope REST API
curl -s "https://your-domain.com/api/v1/accounts/cash-book" \
  -H "Authorization: Bearer egg_mcp_<YOUR_SECRET_KEY>"
```

---

## 4. Daily Entry & Cash-in-Hand Reconciliation Workflow

The MCP server includes a dedicated two-step workflow designed to eliminate manual UI entry errors and mismatched cash drawers:

1. **Parse Daily Notes:** Give your agent raw notes containing cash/due sales, collections, expenses, cash-outs, and your counted `physical_cash_in_hand`.
2. **Dry-Run (`reconcile_daily_cash`):**
   - Resolves customers (by UUID, code, **`physical_page_number`** such as `"12"` or `"page 12"`, or unambiguous name), products, and expense categories using the **Smart Entity Resolver** (`backend/app/mcp/resolver.py`).
   - Returns structured ambiguity candidates or missing-entity errors **without** silently creating duplicate customers or products.
   - Simulates all pending entries against the authoritative daily Cash Book and returns:
     - `existing_cash_book` (current recorded cash totals for `target_date`)
     - `pending_summary` (sales cash/due, collections, expenses, cash-outs, net cash delta, and `product_units_breakdown` separating cash vs. due units)
     - `projected_cash_in_hand` vs. `physical_cash_in_hand` with `reconciliation_status` (`EXACT_MATCH`, `CASH_SURPLUS`, or `CASH_SHORTAGE`) and `difference`.
3. **User Confirmation & Atomic Commit (`commit_daily_batch`):**
   - Once you review and confirm the dry-run summary, the agent calls `commit_daily_batch` with the verified entries and a unique **`idempotency_key`** (e.g., `daily-2026-11-23-batch-1`).
   - All Sales, Collections, Expenses, and Cash Outs execute inside a **single atomic DB transaction**: if any item fails, the entire batch rolls back cleanly.
   - Re-sending the same `idempotency_key` with the same payload safely returns the cached response (`replayed: true`) with zero duplicate entries; reusing the key with a modified payload returns an idempotency conflict error.

---

## 5. Permission Presets, Dynamic Filtering & Guardrails

### Key Presets

| Preset Code | Display Name | Permissions | Intended Use |
| :--- | :--- | :---: | :--- |
| `daily_entry_add_only` | **Daily Entry (Add-Only)** | `20` | Recommended for daily entry: view/create Customers, Products, Sales, Collections, Expenses, Cash Book, Cash Out, and Daily Reports. No edits or deletes. |
| `full_ops_add_only` | **Full Operations (Add-Only)** | `47` | View/create across all operational modules including Purchases, Suppliers, Supplier Payments, Sale/Product Returns, Farm Operations, and Reports. No edits or deletes. |
| `read_only` | **Read-Only Analyst** | `31` | Strictly read-only access for Cash Book, dues, stock, ledgers, and reports. Zero write actions. |

You can also customize individual permission checkboxes from the **76-permission MCP catalog** (`backend/app/mcp/permissions.py`). **Edit** and **Soft-Delete** tools are disabled in presets and must be explicitly checked per key.

### Dynamic Tool Filtering & Hard Guardrails
- **Dynamic Discovery:** `tools/list` returns only the tools permitted by the active key's permissions, and `tools/call` re-checks permissions before execution.
- **Forbidden Permissions (`19` blocked codes):** Even if manually requested, API keys can **never** hold:
  - `user.view`, `user.create`, `user.edit`, `user.delete`
  - `role.view`, `role.edit`
  - `settings.view`, `settings.edit`
  - `mcp_key.manage`
  - `customer.balance.adjust`, `customer.balance.adjustment.delete`, `supplier.balance.adjust`, `supplier.balance.adjustment.delete`
  - `profile.view`, `profile.edit`, `calculator.view`
  - `sales.print`, `sales.report.export`, `expense.report.export`
- **Hard-Blocked REST Paths & Operations:** Both MCP and REST API key auth permanently block (`403 Forbidden`) permanent `hard-delete` / `mode=hard` actions, balance adjustments, stock corrections, `/users`, `/roles`, `/permissions`, `/settings`, `/profile`, `/calculator`, and `/mcp-keys` management routes.

### Bot Actor Attribution
- Every MCP API key automatically creates a dedicated **hidden service account** (`is_service_account = True`, `full_name = "MCP: <Key Name>"`).
- Vouchers, cash-outs, and activity logs record `MCP: <Key Name>` as the actor, while human login, password recovery, refresh tokens, `/api/v1/users` listings, and role user counts automatically exclude all service accounts.

---

## 6. Complete MCP Tool Reference (72 Tools)

### Daily Bulk & Cash-in-Hand (2)
| Tool | Read-Only | Destructive | Required Permission(s) | Description |
| :--- | :---: | :---: | :--- | :--- |
| `reconcile_daily_cash` | Yes | No | `accounts.cash_book.view` OR `cash_report.view` | Dry-run entity resolution, product cash/due unit tally, and Cash-in-Hand reconciliation against `physical_cash_in_hand`. |
| `commit_daily_batch` | No | No | `sales.create` / `collection.create` / `expense.create` / `accounts.cash_out.create` (matching submitted sections) | Atomic 1-shot commit of daily Sales, Collections, Expenses, and Cash Outs with mandatory `idempotency_key`. |

### Customers (6)
| Tool | Read-Only | Destructive | Required Permission(s) |
| :--- | :---: | :---: | :--- |
| `search_customers` | Yes | No | `customer.view` OR `customer.due.view` |
| `get_customer_ledger` | Yes | No | `customer.view` |
| `get_customer_dues_summary` | Yes | No | `customer.due.view` |
| `create_customer` | No | No | `customer.create` |
| `update_customer` | No | No | `customer.edit` OR `customer.physical_page.manage` |
| `delete_customer` | No | Yes | `customer.delete` |

### Products (4)
| Tool | Read-Only | Destructive | Required Permission(s) |
| :--- | :---: | :---: | :--- |
| `search_products` | Yes | No | `product.view` |
| `create_product` | No | No | `product.create` |
| `update_product` | No | No | `product.edit` |
| `delete_product` | No | Yes | `product.delete` |

### Sales (4)
| Tool | Read-Only | Destructive | Required Permission(s) |
| :--- | :---: | :---: | :--- |
| `list_sales` | Yes | No | `sales.view` |
| `create_sale` | No | No | `sales.create` |
| `update_sale` | No | No | `sales.edit` |
| `delete_sale` | No | Yes | `sales.delete` |

### Customer Collections (4)
| Tool | Read-Only | Destructive | Required Permission(s) |
| :--- | :---: | :---: | :--- |
| `list_collections` | Yes | No | `collection.view` |
| `create_collection` | No | No | `collection.create` |
| `update_collection` | No | No | `collection.edit` |
| `delete_collection` | No | Yes | `collection.delete` |

### Expenses & Categories (6)
| Tool | Read-Only | Destructive | Required Permission(s) |
| :--- | :---: | :---: | :--- |
| `list_expense_categories` | Yes | No | `expense.category.view` OR `expense.view` OR `expense.create` |
| `create_expense_category` | No | No | `expense.category.create` |
| `list_expenses` | Yes | No | `expense.view` |
| `create_expense` | No | No | `expense.create` |
| `update_expense` | No | No | `expense.edit` |
| `delete_expense` | No | Yes | `expense.delete` |

### Cash Book & Cash Out (5)
| Tool | Read-Only | Destructive | Required Permission(s) |
| :--- | :---: | :---: | :--- |
| `get_cash_book` | Yes | No | `accounts.cash_book.view` OR `reports.view` |
| `list_cash_outs` | Yes | No | `cash_out.view` |
| `create_cash_out` | No | No | `accounts.cash_out.create` |
| `update_cash_out` | No | No | `cash_out.edit` |
| `delete_cash_out` | No | Yes | `cash_out.delete` |

### Suppliers & Supplier Payments (9)
| Tool | Read-Only | Destructive | Required Permission(s) |
| :--- | :---: | :---: | :--- |
| `search_suppliers` | Yes | No | `supplier.view` |
| `get_supplier_ledger` | Yes | No | `supplier.view` |
| `create_supplier` | No | No | `supplier.create` |
| `update_supplier` | No | No | `supplier.edit` |
| `delete_supplier` | No | Yes | `supplier.delete` |
| `list_supplier_payments` | Yes | No | `supplier_payment.view` |
| `create_supplier_payment` | No | No | `supplier_payment.create` |
| `update_supplier_payment` | No | No | `supplier_payment.edit` |
| `delete_supplier_payment` | No | Yes | `supplier_payment.delete` |

### Purchases (4)
| Tool | Read-Only | Destructive | Required Permission(s) |
| :--- | :---: | :---: | :--- |
| `list_purchases` | Yes | No | `purchase.view` |
| `create_purchase` | No | No | `purchase.create` |
| `update_purchase` | No | No | `purchase.edit` |
| `delete_purchase` | No | Yes | `purchase.delete` |

### Sale Returns & Product Returns (8)
| Tool | Read-Only | Destructive | Required Permission(s) |
| :--- | :---: | :---: | :--- |
| `list_sale_returns` | Yes | No | `sale_return.view` |
| `create_sale_return` | No | No | `sale_return.create` |
| `update_sale_return` | No | No | `sale_return.edit` |
| `delete_sale_return` | No | Yes | `sale_return.delete` |
| `list_product_returns` | Yes | No | `product_return.view` |
| `create_product_return` | No | No | `product_return.create` |
| `update_product_return` | No | No | `product_return.edit` |
| `delete_product_return` | No | Yes | `product_return.delete` |

### Farm Operations (13)
| Tool | Read-Only | Destructive | Required Permission(s) |
| :--- | :---: | :---: | :--- |
| `list_farms` | Yes | No | `farm.view` |
| `create_farm` | No | No | `farm.create` |
| `update_farm` | No | No | `farm.edit` |
| `delete_farm` | No | Yes | `farm.delete` |
| `list_farm_productions` | Yes | No | `farm.production.view` |
| `create_farm_production` | No | No | `farm.production.create` |
| `update_farm_production` | No | No | `farm.production.edit` |
| `delete_farm_production` | No | Yes | `farm.production.delete` |
| `list_farm_deliveries` | Yes | No | `farm.delivery.view` |
| `create_farm_delivery` | No | No | `farm.delivery.create` |
| `update_farm_delivery` | No | No | `farm.delivery.edit` |
| `delete_farm_delivery` | No | Yes | `farm.delivery.delete` |
| `get_farm_report` | Yes | No | `farm.report` |

### Dashboard & Reports (7)
| Tool | Read-Only | Destructive | Required Permission(s) |
| :--- | :---: | :---: | :--- |
| `get_dashboard_overview` | Yes | No | `dashboard.view` OR `dashboard.filtered.view` |
| `get_daily_cash_report` | Yes | No | `cash_report.view` |
| `get_daily_stock_report` | Yes | No | `stock_report.view` |
| `get_sales_report` | Yes | No | `reports.view` OR `sales.report.view` |
| `get_expense_report` | Yes | No | `expense.report.view` |
| `get_collection_report` | Yes | No | `reports.view` OR `collection.report` |
| `get_cash_out_report` | Yes | No | `cash_out_report.view` |

---

## 7. REST API Dual-Scope Authentication

The same `egg_mcp_...` API key can call allowed FastAPI REST endpoints under `/api/v1/*`:

- Accepted headers: `Authorization: Bearer egg_mcp_...` or `X-API-Key: egg_mcp_...`
- `GET /api/v1/auth/me` returns the hidden service account profile (`MCP: <Key Name>`) and the key's effective permission list.
- `POST /api/v1/accounts/cash-out` checks virtual API-key scope `accounts.cash_out.create` cleanly without altering human RBAC `cash_out` permissions.
- All administrative/destructive REST paths (`/users`, `/roles`, `/permissions`, `/settings`, `/profile`, `/calculator`, `/mcp-keys`, `/balance-adjustments`, `hard-delete`, `mode=hard`) reject API keys with `403 Forbidden`.

---

## 8. Database Migration, Startup Compatibility & Testing

- **Alembic Migration:** `backend/alembic/versions/f8a9b0c1d2e3_add_mcp_api_keys_and_idempotency.py`
  - Adds `users.is_service_account` (`BOOLEAN NOT NULL DEFAULT false`) + index
  - Creates `mcp_api_keys` and `mcp_idempotency_records`
  - Seeds `mcp_key.manage` permission (`module = "mcp"`)
- **Startup Guard (`start.sh`):** Runs `alembic upgrade head`, then `Base.metadata.create_all`, idempotent `ensure_compat_columns` (adds `users.is_service_account` if missing on diverged DBs), and `seed_initial_data`.
- **Run Isolated MCP Tests:**

```bash
cd backend
DATABASE_URL="sqlite+aiosqlite:///:memory:" pytest tests/test_mcp_server.py -v
```
