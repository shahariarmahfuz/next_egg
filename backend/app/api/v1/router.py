from fastapi import APIRouter
from app.api.v1.endpoints import (
    farm,
    auth,
    balance_adjustments,
    currencies,
    customer_collections,
    customers,
    dashboard,
    expense,
    health,
    permissions,
    product_returns,
    products,
    purchases,
    roles,
    sale_returns,
    sales,
    settings,
    supplier_payments,
    supplier_other_transactions,
    suppliers,
    users,
    profile,
    reports,
    accounts,
    calculator,
    mcp,
    mcp_keys,
)

api_router = APIRouter()


# Register Endpoint Routers
api_router.include_router(health.router, tags=["Health"])
api_router.include_router(auth.router)
api_router.include_router(profile.router)
api_router.include_router(users.router)
api_router.include_router(roles.router)
api_router.include_router(permissions.router)
api_router.include_router(dashboard.router)
api_router.include_router(products.router)
api_router.include_router(suppliers.router)
api_router.include_router(purchases.router)
api_router.include_router(customers.router)
api_router.include_router(sales.router)
api_router.include_router(farm.router, prefix="/farm", tags=["Farm"])

# Alias /farms directly for convenience
farms_alias_router = APIRouter()
farms_alias_router.add_api_route("/farms", farm.list_farms, methods=["GET"], include_in_schema=False)
farms_alias_router.add_api_route("/farms", farm.create_farm, methods=["POST"], status_code=201, include_in_schema=False)
farms_alias_router.add_api_route("/farms/{farm_id}", farm.get_farm, methods=["GET"], include_in_schema=False)
api_router.include_router(farms_alias_router, tags=["Farm"])
api_router.include_router(customer_collections.router)
api_router.include_router(sale_returns.router)
api_router.include_router(product_returns.router)
api_router.include_router(supplier_payments.router)
api_router.include_router(supplier_other_transactions.router)
api_router.include_router(balance_adjustments.router)
api_router.include_router(expense.router)
api_router.include_router(currencies.router)
api_router.include_router(settings.router)
api_router.include_router(reports.router)
api_router.include_router(accounts.router)
api_router.include_router(calculator.router)
api_router.include_router(mcp_keys.router)
api_router.include_router(mcp.router)
