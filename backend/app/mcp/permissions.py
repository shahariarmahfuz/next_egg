from typing import Any, Dict, List
from app.exceptions.custom import BadRequestException

FORBIDDEN_MCP_PERMISSION_CODES = {
    "user.view",
    "user.create",
    "user.edit",
    "user.delete",
    "role.view",
    "role.edit",
    "settings.view",
    "settings.edit",
    "mcp_key.manage",
    "customer.balance.adjust",
    "customer.balance.adjustment.delete",
    "supplier.balance.adjust",
    "supplier.balance.adjustment.delete",
    "profile.view",
    "profile.edit",
    "calculator.view",
    "sales.print",
    "sales.report.export",
    "expense.report.export",
}


def _perm(
    code: str,
    name: str,
    module: str,
    module_label: str,
    category: str,
    description: str,
    risk: str = "low",
) -> Dict[str, Any]:
    return {
        "code": code,
        "name": name,
        "module": module,
        "module_label": module_label,
        "category": category,
        "risk": risk,
        "description": description,
    }


MCP_PERMISSION_CATALOG: List[Dict[str, Any]] = [
    # Sales
    _perm("sales.view", "View Sales", "sales", "Sales", "view", "List and inspect sales invoices"),
    _perm("sales.create", "Create Sales", "sales", "Sales", "create", "Create new sales invoices (updates stock and customer balance)", "medium"),
    _perm("sales.edit", "Edit Sales", "sales", "Sales", "edit", "Modify existing sales invoices", "high"),
    _perm("sales.delete", "Soft-Delete Sales", "sales", "Sales", "delete", "Delete sales invoices (restores stock and balance)", "high"),
    _perm("sales.report.view", "View Sales Report", "sales", "Sales", "view", "View aggregated sales reports"),

    # Collections
    _perm("collection.view", "View Collections", "collection", "Customer Collections", "view", "List and inspect customer collection vouchers"),
    _perm("collection.create", "Create Collections", "collection", "Customer Collections", "create", "Record customer dues payments", "medium"),
    _perm("collection.edit", "Edit Collections", "collection", "Customer Collections", "edit", "Modify existing collection vouchers", "high"),
    _perm("collection.delete", "Soft-Delete Collections", "collection", "Customer Collections", "delete", "Delete collection vouchers", "high"),
    _perm("collection.report", "View Collection Report", "collection", "Customer Collections", "view", "View collection summary reports"),

    # Customers
    _perm("customer.view", "View Customers", "customer", "Customers", "view", "Search customers, view profiles and ledgers"),
    _perm("customer.due.view", "View Customer Dues", "customer", "Customers", "view", "View customer due summaries and due list"),
    _perm("customer.ledger.summary.view", "View Customer Ledger Summary", "customer", "Customers", "view", "View full financial summary cards on customer ledgers (Owner-restricted)", "medium"),
    _perm("customer.create", "Create Customers", "customer", "Customers", "create", "Create new customer profiles", "medium"),
    _perm("customer.edit", "Edit Customers", "customer", "Customers", "edit", "Update existing customer profiles", "high"),
    _perm("customer.physical_page.manage", "Manage Physical Page #", "customer", "Customers", "edit", "Set or update customer physical ledger page numbers", "medium"),
    _perm("customer.delete", "Soft-Delete Customers", "customer", "Customers", "delete", "Delete unused customer profiles", "high"),

    # Products
    _perm("product.view", "View Products", "product", "Products", "view", "Search products and inspect prices and stock"),
    _perm("product.create", "Create Products", "product", "Products", "create", "Add new products to catalog", "medium"),
    _perm("product.edit", "Edit Products", "product", "Products", "edit", "Update product details and prices", "high"),
    _perm("product.delete", "Soft-Delete Products", "product", "Products", "delete", "Delete unused product profiles", "high"),

    # Expenses
    _perm("expense.category.view", "View Expense Categories", "expense", "Expenses", "view", "List expense categories"),
    _perm("expense.category.create", "Create Expense Categories", "expense", "Expenses", "create", "Create new expense categories", "medium"),
    _perm("expense.view", "View Expenses", "expense", "Expenses", "view", "List and inspect expense vouchers"),
    _perm("expense.create", "Create Expenses", "expense", "Expenses", "create", "Record new business expenses", "medium"),
    _perm("expense.edit", "Edit Expenses", "expense", "Expenses", "edit", "Modify existing expense entries", "high"),
    _perm("expense.delete", "Soft-Delete Expenses", "expense", "Expenses", "delete", "Delete expense entries", "high"),
    _perm("expense.report.view", "View Expense Report", "expense", "Expenses", "view", "View expense summary reports"),

    # Cash Book & Cash Out
    _perm("accounts.cash_book.view", "View Cash Book", "cash_out", "Cash Book & Cash Out", "view", "View daily Cash Book statement and closing cash-in-hand"),
    _perm("accounts.cash_out.create", "Create Cash Out", "cash_out", "Cash Book & Cash Out", "create", "Record physical cash-out withdrawals", "medium"),
    _perm("cash_out.view", "View Cash Outs", "cash_out", "Cash Book & Cash Out", "view", "List and inspect cash-out vouchers"),
    _perm("cash_out.edit", "Edit Cash Outs", "cash_out", "Cash Book & Cash Out", "edit", "Modify existing cash-out vouchers", "high"),
    _perm("cash_out.delete", "Soft-Delete Cash Outs", "cash_out", "Cash Book & Cash Out", "delete", "Delete cash-out vouchers", "high"),

    # Purchases
    _perm("purchase.view", "View Purchases", "purchase", "Purchases", "view", "List and inspect supplier purchase orders"),
    _perm("purchase.create", "Create Purchases", "purchase", "Purchases", "create", "Create purchase orders (adds stock and supplier due)", "medium"),
    _perm("purchase.edit", "Edit Purchases", "purchase", "Purchases", "edit", "Modify existing purchase orders", "high"),
    _perm("purchase.delete", "Soft-Delete Purchases", "purchase", "Purchases", "delete", "Delete purchase orders", "high"),
    _perm("purchase.report", "View Purchase Report", "purchase", "Purchases", "view", "View aggregated purchase reports"),

    # Suppliers
    _perm("supplier.view", "View Suppliers", "supplier", "Suppliers", "view", "Search suppliers and view supplier ledgers"),
    _perm("supplier.create", "Create Suppliers", "supplier", "Suppliers", "create", "Add new supplier profiles", "medium"),
    _perm("supplier.edit", "Edit Suppliers", "supplier", "Suppliers", "edit", "Modify supplier details", "high"),
    _perm("supplier.delete", "Soft-Delete Suppliers", "supplier", "Suppliers", "delete", "Delete unused supplier profiles", "high"),

    # Supplier Payments
    _perm("supplier_payment.view", "View Supplier Payments", "supplier_payment", "Supplier Payments", "view", "List and inspect supplier payment vouchers"),
    _perm("supplier_payment.create", "Create Supplier Payments", "supplier_payment", "Supplier Payments", "create", "Record payments made to suppliers", "medium"),
    _perm("supplier_payment.edit", "Edit Supplier Payments", "supplier_payment", "Supplier Payments", "edit", "Modify supplier payment vouchers", "high"),
    _perm("supplier_payment.delete", "Soft-Delete Supplier Payments", "supplier_payment", "Supplier Payments", "delete", "Delete supplier payment vouchers", "high"),
    _perm("supplier_payment.report", "View Supplier Payment Report", "supplier_payment", "Supplier Payments", "view", "View supplier payment summary reports"),

    # Sale Returns
    _perm("sale_return.view", "View Sale Returns", "sale_return", "Sale Returns", "view", "List and inspect customer sale returns"),
    _perm("sale_return.create", "Create Sale Returns", "sale_return", "Sale Returns", "create", "Record customer sale returns", "medium"),
    _perm("sale_return.edit", "Edit Sale Returns", "sale_return", "Sale Returns", "edit", "Modify sale return vouchers", "high"),
    _perm("sale_return.delete", "Soft-Delete Sale Returns", "sale_return", "Sale Returns", "delete", "Delete sale return vouchers", "high"),
    _perm("sale_return.report", "View Sale Return Report", "sale_return", "Sale Returns", "view", "View sale return summary reports"),

    # Product (Purchase) Returns
    _perm("product_return.view", "View Purchase Returns", "product_return", "Purchase Returns", "view", "List and inspect supplier product returns"),
    _perm("product_return.create", "Create Purchase Returns", "product_return", "Purchase Returns", "create", "Record product returns back to suppliers", "medium"),
    _perm("product_return.edit", "Edit Purchase Returns", "product_return", "Purchase Returns", "edit", "Modify product return vouchers", "high"),
    _perm("product_return.delete", "Soft-Delete Purchase Returns", "product_return", "Purchase Returns", "delete", "Delete product return vouchers", "high"),
    _perm("product_return.report", "View Purchase Return Report", "product_return", "Purchase Returns", "view", "View product return summary reports"),

    # Farm
    _perm("farm.view", "View Farms", "farm", "Farm Operations", "view", "View farm profiles and tray balances"),
    _perm("farm.create", "Create Farms", "farm", "Farm Operations", "create", "Create new farm locations", "medium"),
    _perm("farm.edit", "Edit Farms", "farm", "Farm Operations", "edit", "Modify farm details and opening trays", "high"),
    _perm("farm.delete", "Soft-Delete Farms", "farm", "Farm Operations", "delete", "Delete farm locations", "high"),
    _perm("farm.production.view", "View Farm Production", "farm", "Farm Operations", "view", "List and inspect farm production records"),
    _perm("farm.production.create", "Create Farm Production", "farm", "Farm Operations", "create", "Record daily farm production trays", "medium"),
    _perm("farm.production.edit", "Edit Farm Production", "farm", "Farm Operations", "edit", "Modify production records", "high"),
    _perm("farm.production.delete", "Soft-Delete Farm Production", "farm", "Farm Operations", "delete", "Delete production records", "high"),
    _perm("farm.delivery.view", "View Farm Deliveries", "farm", "Farm Operations", "view", "List and inspect farm delivery dispatches"),
    _perm("farm.delivery.create", "Create Farm Deliveries", "farm", "Farm Operations", "create", "Record farm delivery dispatches", "medium"),
    _perm("farm.delivery.edit", "Edit Farm Deliveries", "farm", "Farm Operations", "edit", "Modify delivery dispatches", "high"),
    _perm("farm.delivery.delete", "Soft-Delete Farm Deliveries", "farm", "Farm Operations", "delete", "Delete delivery dispatches", "high"),
    _perm("farm.report", "View Farm Report", "farm", "Farm Operations", "view", "View farm production and delivery breakdown reports"),

    # Reports & Dashboard
    _perm("dashboard.view", "View Dashboard Overview", "reports", "Dashboard & Reports", "view", "View overall business KPIs and summary"),
    _perm("dashboard.filtered.view", "View Filtered Dashboard", "reports", "Dashboard & Reports", "view", "View date-filtered dashboard analytics"),
    _perm("reports.view", "View Reports Center", "reports", "Dashboard & Reports", "view", "Access general reports endpoints"),
    _perm("stock_report.view", "View Daily Stock Report", "reports", "Dashboard & Reports", "view", "View daily product stock balance, cash/due sales units"),
    _perm("cash_report.view", "View Daily Cash Report", "reports", "Dashboard & Reports", "view", "View daily cash inflow, outflow, and net remaining cash"),
    _perm("cash_out_report.view", "View Cash Out Report", "reports", "Dashboard & Reports", "view", "View cash-out summary and withdrawals breakdown"),
]

ALLOWED_MCP_PERMISSION_CODES = {p["code"] for p in MCP_PERMISSION_CATALOG}

_DAILY_ENTRY_PERMS = [
    "dashboard.view",
    "customer.view",
    "customer.create",
    "customer.due.view",
    "customer.physical_page.manage",
    "product.view",
    "sales.view",
    "sales.create",
    "collection.view",
    "collection.create",
    "expense.category.view",
    "expense.view",
    "expense.create",
    "accounts.cash_book.view",
    "accounts.cash_out.create",
    "cash_out.view",
    "cash_report.view",
    "stock_report.view",
    "cash_out_report.view",
    "reports.view",
]

_FULL_OPS_ADD_ONLY_PERMS = sorted(
    set(_DAILY_ENTRY_PERMS)
    | {
        "product.create",
        "supplier.view",
        "supplier.create",
        "purchase.view",
        "purchase.create",
        "supplier_payment.view",
        "supplier_payment.create",
        "sale_return.view",
        "sale_return.create",
        "product_return.view",
        "product_return.create",
        "expense.category.create",
        "farm.view",
        "farm.create",
        "farm.production.view",
        "farm.production.create",
        "farm.delivery.view",
        "farm.delivery.create",
        "farm.report",
        "dashboard.filtered.view",
        "sales.report.view",
        "collection.report",
        "expense.report.view",
        "purchase.report",
        "supplier_payment.report",
        "sale_return.report",
        "product_return.report",
    }
)

_READ_ONLY_PERMS = sorted(
    p["code"]
    for p in MCP_PERMISSION_CATALOG
    if p["category"] == "view" and p["code"] != "customer.ledger.summary.view"
)

MCP_TOOL_MODES: List[Dict[str, Any]] = [
    {
        "code": "slm_compact",
        "name": "Compact AI / Small Model Mode (SLM)",
        "description": (
            "Exposes focused daily business tools (~16 tools) with compact schemas and concise JSON responses. "
            "Built specifically for custom/local 4B AI models (Nemotron, Qwen) and fast CPU inference."
        ),
    },
    {
        "code": "full",
        "name": "Full Enterprise MCP Mode",
        "description": (
            "Exposes all permitted tools (up to 77 tools) including bulk reconciliation, purchases, suppliers, "
            "returns, and farm operations. Ideal for frontier AI clients (Antigravity, Claude, Codex)."
        ),
    },
]

VALID_MCP_TOOL_MODES = {m["code"] for m in MCP_TOOL_MODES}

MCP_KEY_PRESETS: List[Dict[str, Any]] = [
    {
        "code": "daily_entry_add_only",
        "name": "Daily Entry (Add-Only)",
        "description": "Best for daily AI entry & Cash-in-Hand matching: view/create Sales, Collections, Expenses, Cash Outs, Customers, and Daily Reports. No edits or deletes.",
        "default_tool_mode": "full",
        "permissions": sorted(_DAILY_ENTRY_PERMS),
    },
    {
        "code": "slm_daily_agent",
        "name": "AI Daily Agent (Compact SLM)",
        "description": "Recommended for custom/local AI assistants (Nemotron/Qwen): safe add-only daily sales, cash-sale remainder, collections, cash-out tracking, expenses, and daily reports in Compact SLM mode.",
        "default_tool_mode": "slm_compact",
        "permissions": sorted(_DAILY_ENTRY_PERMS),
    },
    {
        "code": "full_ops_add_only",
        "name": "Full Operations (Add-Only)",
        "description": "View/create across all modules including Purchases, Suppliers, Returns, and Farm Operations. No edits or deletes.",
        "default_tool_mode": "full",
        "permissions": _FULL_OPS_ADD_ONLY_PERMS,
    },
    {
        "code": "read_only",
        "name": "Read-Only Analyst",
        "description": "Strict read-only access for checking Cash Book, dues, stock, and daily reports with zero write capabilities.",
        "default_tool_mode": "full",
        "permissions": _READ_ONLY_PERMS,
    },
]

MCP_PRESET_MAP: Dict[str, Dict[str, Any]] = {p["code"]: p for p in MCP_KEY_PRESETS}


def validate_mcp_permissions(codes: List[str]) -> List[str]:
    """
    Validate and deduplicate requested MCP key permission codes.
    Explicitly rejects forbidden admin/destructive permissions and unknown codes.
    """
    if not codes:
        raise BadRequestException("At least one permission must be selected for an MCP API key.")

    cleaned = []
    seen = set()
    invalid = []
    forbidden = []

    for raw in codes:
        code = (raw or "").strip()
        if not code:
            continue
        if code in FORBIDDEN_MCP_PERMISSION_CODES:
            forbidden.append(code)
            continue
        if code not in ALLOWED_MCP_PERMISSION_CODES:
            invalid.append(code)
            continue
        if code not in seen:
            seen.add(code)
            cleaned.append(code)

    if forbidden:
        raise BadRequestException(
            f"Forbidden administrative/destructive permissions cannot be assigned to API keys: {', '.join(sorted(set(forbidden)))}"
        )
    if invalid:
        raise BadRequestException(
            f"Unsupported MCP permission codes: {', '.join(sorted(set(invalid)))}"
        )
    if not cleaned:
        raise BadRequestException("At least one valid permission must be selected.")

    return sorted(cleaned)
