import { http } from "./http";
import {
  BalanceAdjustmentItem,
  BalanceAdjustmentPayload,
  CalculatorHistoryCreatePayload,
  CalculatorHistoryFilters,
  CalculatorHistoryItem,
  CashBookSummary,
  CashSaleRemainderContextData,
  CashSaleRemainderPayload,
  CashSaleRemainderResponseData,
  CashOutInput,
  CashOutItem,
  CashOutUpdateInput,
  CollectionReportSummaryData,
  CustomerCollectionCreatePayload,
  CustomerCollectionItem,
  CustomerCollectionUpdatePayload,
  CustomerCreatePayload,
  CustomerDuesSummary,
  CustomerFinancialSummary,
  CustomerItem,
  CustomerLedgerResponse,
  CustomerUpdatePayload,
  CashOutReportData,
  DailyCashReportData,
  DailyStockReportData,
  DashboardCardsSummary,
  Expense,
  ExpenseCategory,
  ExpenseCategoryInput,
  ExpenseFilters,
  ExpenseInput,
  ExpenseReportSummary,
  FarmItem,
  FarmBalanceItem,
  FarmPayload,
  FarmDailyEntryItem,
  FarmDailyEntryCreatePayload,
  FarmDailyEntryUpdatePayload,
  FarmProductionItem,
  FarmProductionCreatePayload,
  FarmProductionUpdatePayload,
  FarmDeliveryItem,
  FarmDeliveryCreatePayload,
  FarmDeliveryBatchPayload,
  FarmDeliveryUpdatePayload,
  FarmReportResponse,
  FarmLedgerResponse,
  HealthCheckData,
  LoginRequest,
  LowStockProductItem,
  McpActivityItem,
  McpCopyableUser,
  McpKeyCreatePayload,
  McpKeyCreateResponse,
  McpKeyItem,
  McpKeyMetaResponse,
  McpKeyUpdatePayload,
  PaginatedResult,
  PermissionItem,
  ProductCreatePayload,
  ProductItem,
  ProductReturnCreatePayload,
  ProductReturnItem,
  ProductReturnReportSummaryData,
  ProductReturnUpdatePayload,
  ProductUpdatePayload,
  SmartCashOutBatchInput,
  SmartCashOutBatchResponseData,
  SmartCashOutStatusData,
  PurchaseCreatePayload,
  PurchaseItem as PurchaseModelItem,
  PurchaseReportSummaryData,
  PurchaseReturnableSummary,
  PurchaseUpdatePayload,
  RecentSaleItem,
  RoleItem,
  RolePermissionAssignPayload,
  SaleCreatePayload,
  SaleItem,
  SaleReportSummaryData,
  SaleReturnableSummary,
  SaleReturnCreatePayload,
  SaleReturnItem,
  SaleReturnReportSummaryData,
  SaleReturnUpdatePayload,
  SaleUpdatePayload,
  SupplierCreatePayload,
  SupplierFinancialSummary,
  SupplierItem,
  SupplierLedgerResponse,
  SupplierPaymentCreatePayload,
  SupplierPaymentItem,
  SupplierPaymentReportSummaryData,
  SupplierPaymentUpdatePayload,
  SupplierOtherTransactionItem,
  SupplierOtherTransactionCreatePayload,
  SupplierOtherTransactionUpdatePayload,
  SupplierUpdatePayload,
  TokenResponseData,
  LoginResponseData,
  RecoveryVerifyRequest,
  RecoveryVerifyResponse,
  RecoveryResetPasswordRequest,
  RecoveryModeResponse,
  UserCreatePayload,
  UserItem,
  UserUpdatePayload,
} from "@/types";

export const authService = {
  login: async (credentials: LoginRequest) => {
    return http.post<LoginResponseData>("/auth/login", credentials);
  },

  logout: async () => {
    return http.post<{}>("/auth/logout");
  },

  getMe: async () => {
    return http.get<{ user: UserItem; permissions: string[] }>("/auth/me");
  },

  refreshToken: async () => {
    return http.post<TokenResponseData>("/auth/refresh");
  },

  verifyRecoveryCode: async (payload: RecoveryVerifyRequest) => {
    return http.post<RecoveryVerifyResponse>("/auth/recovery/verify", payload);
  },

  resetPasswordWithRecovery: async (payload: RecoveryResetPasswordRequest) => {
    return http.post<{ message: string }>("/auth/recovery/reset-password", payload);
  },
};

export const userService = {
  getUsers: async (params?: {
    page?: number;
    size?: number;
    search?: string;
    role_id?: string;
    status?: string;
  }) => {
    return http.get<PaginatedResult<UserItem>>("/users", params);
  },

  getUserById: async (id: string) => {
    return http.get<UserItem>(`/users/${id}`);
  },

  createUser: async (payload: UserCreatePayload) => {
    return http.post<UserItem>("/users", payload);
  },

  updateUser: async (id: string, payload: UserUpdatePayload) => {
    return http.put<UserItem>(`/users/${id}`, payload);
  },

  deleteUser: async (id: string) => {
    return http.delete<{ id: string }>(`/users/${id}`);
  },

  enableRecoveryMode: async (userId: string) => {
    return http.post<RecoveryModeResponse>(`/users/${userId}/recovery-mode/enable`);
  },

  disableRecoveryMode: async (userId: string) => {
    return http.post<RecoveryModeResponse>(`/users/${userId}/recovery-mode/disable`);
  },
};

export const roleService = {
  getRoles: async () => {
    return http.get<RoleItem[]>("/roles");
  },

  getRoleById: async (id: string) => {
    return http.get<RoleItem>(`/roles/${id}`);
  },

  createRole: async (payload: { name: string; code: string; description?: string; permission_ids?: string[] }) => {
    return http.post<RoleItem>("/roles", payload);
  },

  updateRole: async (id: string, payload: { name?: string; description?: string; permission_ids?: string[] }) => {
    return http.put<RoleItem>(`/roles/${id}`, payload);
  },

  updateRolePermissions: async (id: string, payload: RolePermissionAssignPayload) => {
    return http.put<RoleItem>(`/roles/${id}/permissions`, payload);
  },

  deleteRole: async (id: string) => {
    return http.delete<{ id: string }>(`/roles/${id}`);
  },
};

export const permissionService = {
  getPermissions: async () => {
    return http.get<PermissionItem[]>("/permissions");
  },
};

export const productService = {
  getProducts: async (params?: {
    page?: number;
    size?: number;
    search?: string;
    category?: string;
    status?: string;
    product_type?: string;
  }) => {
    return http.get<PaginatedResult<ProductItem>>("/products", params);
  },

  getProductById: async (id: string) => {
    return http.get<ProductItem>(`/products/${id}`);
  },

  createProduct: async (payload: ProductCreatePayload) => {
    return http.post<ProductItem>("/products", payload);
  },

  updateProduct: async (id: string, payload: ProductUpdatePayload) => {
    return http.put<ProductItem>(`/products/${id}`, payload);
  },

  updateProductStatus: async (id: string, status: string) => {
    return http.patch<ProductItem>(`/products/${id}/status`, { status });
  },

  correctStock: async (
    id: string,
    payload: {
      actual_stock: number;
      adjustment_type?: "tracked" | "direct";
      adjustment_date?: string;
      reason?: string;
      notes?: string;
    }
  ) => {
    return http.patch<ProductItem>(`/products/${id}/correct-stock`, payload);
  },

  deleteProduct: async (id: string) => {
    return http.delete<{ id: string }>(`/products/${id}`);
  },

  hardDeleteProduct: async (id: string) => {
    return http.delete<{ id: string }>(`/products/${id}/hard-delete`);
  },

  getCategories: async () => {
    return http.get<string[]>("/products/categories");
  },
};

export const supplierService = {
  getSuppliers: async (params?: {
    page?: number;
    size?: number;
    search?: string;
    status?: string;
    due_only?: boolean;
  }) => {
    return http.get<PaginatedResult<SupplierItem>>("/suppliers", params);
  },

  getSupplierDues: async (params?: {
    page?: number;
    size?: number;
    search?: string;
  }) => {
    return http.get<PaginatedResult<SupplierItem>>("/suppliers/dues", params);
  },

  getSupplierById: async (id: string) => {
    return http.get<SupplierItem>(`/suppliers/${id}`);
  },

  createSupplier: async (payload: SupplierCreatePayload) => {
    return http.post<SupplierItem>("/suppliers", payload);
  },

  updateSupplier: async (id: string, payload: SupplierUpdatePayload) => {
    return http.put<SupplierItem>(`/suppliers/${id}`, payload);
  },

  updateSupplierStatus: async (id: string, status: string) => {
    return http.patch<SupplierItem>(`/suppliers/${id}/status`, { status });
  },

  deleteSupplier: async (id: string) => {
    return http.delete<{ id: string }>(`/suppliers/${id}`);
  },

  hardDeleteSupplier: async (id: string) => {
    return http.delete<{ id: string }>(`/suppliers/${id}/hard-delete`);
  },

  adjustBalance: async (id: string, payload: BalanceAdjustmentPayload) => {
    return http.post<BalanceAdjustmentItem>(`/suppliers/${id}/adjust-balance`, payload);
  },

  getBalanceAdjustments: async (id: string) => {
    return http.get<BalanceAdjustmentItem[]>(`/suppliers/${id}/balance-adjustments`);
  },

  deleteBalanceAdjustment: async (adjustmentId: string) => {
    return http.delete<{ id: string; supplier_id?: string }>(`/supplier-balance-adjustments/${adjustmentId}`);
  },

  getSupplierLedger: async (
    id: string,
    params?: { start_date?: string; end_date?: string; page?: number; page_size?: number; size?: number; all?: boolean }
  ) => {
    return http.get<SupplierLedgerResponse>(`/suppliers/${id}/ledger`, params);
  },
};

export const customerService = {
  getCustomers: async (params?: {
    page?: number;
    size?: number;
    search?: string;
    status?: string;
  }) => {
    return http.get<PaginatedResult<CustomerItem>>("/customers", params);
  },

  getCustomerDues: async (params?: {
    page?: number;
    size?: number;
    search?: string;
  }) => {
    return http.get<PaginatedResult<CustomerItem>>("/customers/dues", params);
  },

  getCustomerDuesSummary: async (params?: { search?: string }) => {
    return http.get<CustomerDuesSummary>("/customers/dues/summary", params);
  },

  getCustomerById: async (id: string) => {
    return http.get<CustomerItem>(`/customers/${id}`);
  },

  createCustomer: async (payload: CustomerCreatePayload) => {
    return http.post<CustomerItem>("/customers", payload);
  },

  updateCustomer: async (id: string, payload: CustomerUpdatePayload) => {
    return http.put<CustomerItem>(`/customers/${id}`, payload);
  },

  updateCustomerStatus: async (id: string, status: string) => {
    return http.patch<CustomerItem>(`/customers/${id}/status`, { status });
  },

  updateCustomerPhysicalPage: async (id: string, payload: { physical_page_number: string | null }) => {
    return http.patch<CustomerItem>(`/customers/${id}/physical-page`, payload);
  },

  deleteCustomer: async (id: string) => {
    return http.delete<{ id: string }>(`/customers/${id}`);
  },

  hardDeleteCustomer: async (id: string) => {
    return http.delete<{ id: string }>(`/customers/${id}/hard-delete`);
  },

  adjustBalance: async (id: string, payload: BalanceAdjustmentPayload) => {
    return http.post<BalanceAdjustmentItem>(`/customers/${id}/adjust-balance`, payload);
  },

  getBalanceAdjustments: async (id: string) => {
    return http.get<BalanceAdjustmentItem[]>(`/customers/${id}/balance-adjustments`);
  },

  deleteBalanceAdjustment: async (adjustmentId: string) => {
    return http.delete<{ id: string; customer_id?: string }>(`/customer-balance-adjustments/${adjustmentId}`);
  },

  getCustomerLedger: async (
    id: string,
    params?: { start_date?: string; end_date?: string; page?: number; page_size?: number; size?: number; all?: boolean }
  ) => {
    return http.get<CustomerLedgerResponse>(`/customers/${id}/ledger`, params);
  },
};

export const purchaseService = {
  getPurchases: async (params?: {
    page?: number;
    size?: number;
    search?: string;
    supplier_id?: string;
    payment_status?: string;
    product_id?: string;
    start_date?: string;
    end_date?: string;
  }) => {
    return http.get<PaginatedResult<PurchaseModelItem>>("/purchases", params);
  },

  getPurchaseReports: async (params?: {
    report_type?: string;
    target_date?: string;
    start_date?: string;
    end_date?: string;
    month?: number;
    year?: number;
  }) => {
    return http.get<PurchaseReportSummaryData>("/purchases/reports", params);
  },

  getPurchaseById: async (id: string) => {
    return http.get<PurchaseModelItem>(`/purchases/${id}`);
  },

  createPurchase: async (payload: PurchaseCreatePayload) => {
    return http.post<PurchaseModelItem>("/purchases", payload);
  },

  updatePurchase: async (id: string, payload: PurchaseUpdatePayload) => {
    return http.put<PurchaseModelItem>(`/purchases/${id}`, payload);
  },

  deletePurchase: async (id: string) => {
    return http.delete<{ id: string }>(`/purchases/${id}`);
  },

  hardDeletePurchase: async (id: string) => {
    return http.delete<{ id: string }>(`/purchases/${id}/hard-delete`);
  },
};

export const saleService = {
  getSales: async (params?: {
    page?: number;
    size?: number;
    search?: string;
    customer_id?: string;
    payment_status?: string;
    product_id?: string;
    start_date?: string;
    end_date?: string;
    from_date?: string;
    to_date?: string;
    sort_by?: string;
  }) => {
    return http.get<PaginatedResult<SaleItem>>("/sales", params);
  },

  getSaleReports: async (params?: {
    search?: string;
    customer_id?: string;
    payment_status?: string;
    product_id?: string;
    start_date?: string;
    end_date?: string;
    from_date?: string;
    to_date?: string;
  }) => {
    return http.get<SaleReportSummaryData>("/sales/reports", params);
  },

  getSaleById: async (id: string) => {
    return http.get<SaleItem>(`/sales/${id}`);
  },

  createSale: async (payload: SaleCreatePayload) => {
    return http.post<SaleItem>("/sales", payload);
  },

  getCashSaleRemainderContext: async (params?: { date?: string; customer_id?: string }) => {
    return http.get<CashSaleRemainderContextData>("/sales/cash-remainder/context", params);
  },

  submitCashSaleRemainder: async (payload: CashSaleRemainderPayload) => {
    return http.post<CashSaleRemainderResponseData>("/sales/cash-remainder", payload);
  },

  updateSale: async (id: string, payload: SaleUpdatePayload) => {
    return http.put<SaleItem>(`/sales/${id}`, payload);
  },

  deleteSale: async (id: string) => {
    return http.delete<{ id: string }>(`/sales/${id}`);
  },

  hardDeleteSale: async (id: string) => {
    return http.delete<{ id: string }>(`/sales/${id}/hard-delete`);
  },
};

export const collectionService = {
  getCollections: async (params?: {
    page?: number;
    size?: number;
    search?: string;
    customer_id?: string;
    payment_method?: string;
    start_date?: string;
    end_date?: string;
    sort_by?: string;
  }) => {
    return http.get<PaginatedResult<CustomerCollectionItem>>("/collections", params);
  },

  getCollectionById: async (id: string) => {
    return http.get<CustomerCollectionItem>(`/collections/${id}`);
  },

  getCustomerSummary: async (customerId: string) => {
    return http.get<CustomerFinancialSummary>(`/collections/customer-summary/${customerId}`);
  },

  getCollectionReports: async (params?: {
    preset_range?: string;
    start_date?: string;
    end_date?: string;
    search?: string;
    customer_id?: string;
    payment_method?: string;
  }) => {
    return http.get<CollectionReportSummaryData>("/collections/reports", params);
  },

  createCollection: async (payload: CustomerCollectionCreatePayload) => {
    return http.post<CustomerCollectionItem>("/collections", payload);
  },

  updateCollection: async (id: string, payload: CustomerCollectionUpdatePayload) => {
    return http.put<CustomerCollectionItem>(`/collections/${id}`, payload);
  },

  deleteCollection: async (id: string) => {
    return http.delete<{ id: string }>(`/collections/${id}`);
  },

  hardDeleteCollection: async (id: string) => {
    return http.delete<{ id: string }>(`/collections/${id}/hard-delete`);
  },
};

export const saleReturnService = {
  getSaleReturns: async (params?: {
    page?: number;
    size?: number;
    search?: string;
    customer_id?: string;
    sale_id?: string;
    product_id?: string;
    start_date?: string;
    end_date?: string;
    sort_by?: string;
  }) => {
    return http.get<PaginatedResult<SaleReturnItem>>("/sale-returns", params);
  },

  getSaleReturnById: async (id: string) => {
    return http.get<SaleReturnItem>(`/sale-returns/${id}`);
  },

  getReturnableInfo: async (saleIdentifier: string) => {
    return http.get<SaleReturnableSummary>(`/sale-returns/returnable-info/${saleIdentifier}`);
  },

  getSaleReturnReports: async (params?: {
    preset_range?: string;
    start_date?: string;
    end_date?: string;
    search?: string;
    customer_id?: string;
    product_id?: string;
  }) => {
    return http.get<SaleReturnReportSummaryData>("/sale-returns/reports", params);
  },

  createSaleReturn: async (payload: SaleReturnCreatePayload) => {
    return http.post<SaleReturnItem>("/sale-returns", payload);
  },

  updateSaleReturn: async (id: string, payload: SaleReturnUpdatePayload) => {
    return http.put<SaleReturnItem>(`/sale-returns/${id}`, payload);
  },

  deleteSaleReturn: async (id: string) => {
    return http.delete<{ id: string }>(`/sale-returns/${id}`);
  },

  hardDeleteSaleReturn: async (id: string) => {
    return http.delete<{ id: string }>(`/sale-returns/${id}/hard-delete`);
  },
};

export const productReturnService = {
  getProductReturns: async (params?: {
    page?: number;
    size?: number;
    search?: string;
    supplier_id?: string;
    purchase_id?: string;
    product_id?: string;
    start_date?: string;
    end_date?: string;
    sort_by?: string;
  }) => {
    return http.get<PaginatedResult<ProductReturnItem>>("/product-returns", params);
  },

  getProductReturnById: async (id: string) => {
    return http.get<ProductReturnItem>(`/product-returns/${id}`);
  },

  getReturnableInfo: async (purchaseIdentifier: string) => {
    return http.get<PurchaseReturnableSummary>(`/product-returns/returnable-info/${purchaseIdentifier}`);
  },

  getProductReturnReports: async (params?: {
    preset_range?: string;
    start_date?: string;
    end_date?: string;
    search?: string;
    supplier_id?: string;
    product_id?: string;
  }) => {
    return http.get<ProductReturnReportSummaryData>("/product-returns/reports", params);
  },

  createProductReturn: async (payload: ProductReturnCreatePayload) => {
    return http.post<ProductReturnItem>("/product-returns", payload);
  },

  updateProductReturn: async (id: string, payload: ProductReturnUpdatePayload) => {
    return http.put<ProductReturnItem>(`/product-returns/${id}`, payload);
  },

  deleteProductReturn: async (id: string) => {
    return http.delete<{ id: string }>(`/product-returns/${id}`);
  },

  hardDeleteProductReturn: async (id: string) => {
    return http.delete<{ id: string }>(`/product-returns/${id}/hard-delete`);
  },
};

export const supplierPaymentService = {
  getSupplierPayments: async (params?: {
    page?: number;
    size?: number;
    search?: string;
    supplier_id?: string;
    payment_method?: string;
    start_date?: string;
    end_date?: string;
    sort_by?: string;
  }) => {
    return http.get<PaginatedResult<SupplierPaymentItem>>("/supplier-payments", params);
  },

  getSupplierPaymentById: async (id: string) => {
    return http.get<SupplierPaymentItem>(`/supplier-payments/${id}`);
  },

  getSupplierFinancialSummary: async (supplierId: string) => {
    return http.get<SupplierFinancialSummary>(`/supplier-payments/supplier-summary/${supplierId}`);
  },

  getSupplierPaymentReports: async (params?: {
    preset_range?: string;
    start_date?: string;
    end_date?: string;
    search?: string;
    supplier_id?: string;
    payment_method?: string;
  }) => {
    return http.get<SupplierPaymentReportSummaryData>("/supplier-payments/reports", params);
  },

  createSupplierPayment: async (payload: SupplierPaymentCreatePayload) => {
    return http.post<SupplierPaymentItem>("/supplier-payments", payload);
  },

  updateSupplierPayment: async (id: string, payload: SupplierPaymentUpdatePayload) => {
    return http.put<SupplierPaymentItem>(`/supplier-payments/${id}`, payload);
  },

  deleteSupplierPayment: async (id: string) => {
    return http.delete<{ id: string }>(`/supplier-payments/${id}`);
  },

  hardDeleteSupplierPayment: async (id: string) => {
    return http.delete<{ id: string }>(`/supplier-payments/${id}/hard-delete`);
  },
};

export const supplierOtherTransactionService = {
  getTransactions: async (params?: {
    page?: number;
    size?: number;
    search?: string;
    supplier_id?: string;
    transaction_type?: string;
    start_date?: string;
    end_date?: string;
  }) => {
    return http.get<PaginatedResult<SupplierOtherTransactionItem>>("/supplier-other-transactions", params);
  },

  getTransactionById: async (id: string) => {
    return http.get<SupplierOtherTransactionItem>(`/supplier-other-transactions/${id}`);
  },

  createTransaction: async (payload: SupplierOtherTransactionCreatePayload) => {
    return http.post<SupplierOtherTransactionItem>("/supplier-other-transactions", payload);
  },

  updateTransaction: async (id: string, payload: SupplierOtherTransactionUpdatePayload) => {
    return http.put<SupplierOtherTransactionItem>(`/supplier-other-transactions/${id}`, payload);
  },

  deleteTransaction: async (id: string) => {
    return http.delete<{ id: string }>(`/supplier-other-transactions/${id}`);
  },
};

export const dashboardService = {
  getSummary: async (start_date?: string, end_date?: string) => {
    const params = new URLSearchParams();
    if (start_date) params.append("start_date", start_date);
    if (end_date) params.append("end_date", end_date);
    const qs = params.toString() ? `?${params.toString()}` : "";
    return http.get<DashboardCardsSummary>(`/dashboard/summary${qs}`);
  },

  getRecentSales: async () => {
    return http.get<RecentSaleItem[]>("/dashboard/recent-sales");
  },

  getLowStockProducts: async () => {
    return http.get<LowStockProductItem[]>("/dashboard/low-stock-products");
  },
};

export const systemService = {
  getHealth: async () => {
    return http.get<HealthCheckData>("/health");
  },
};

export const expenseService = {
  getCategories: async (active_only = false) => {
    return http.get<ExpenseCategory[]>(`/expenses/categories?active_only=${active_only}`);
  },

  createCategory: async (payload: ExpenseCategoryInput) => {
    return http.post<ExpenseCategory>("/expenses/categories", payload);
  },

  updateCategory: async (id: string, payload: Partial<ExpenseCategoryInput>) => {
    return http.put<ExpenseCategory>(`/expenses/categories/${id}`, payload);
  },

  deleteCategory: async (id: string) => {
    return http.delete<{ id: string }>(`/expenses/categories/${id}`);
  },

  hideCategory: async (id: string) => {
    return http.patch<ExpenseCategory>(`/expenses/categories/${id}/hide`);
  },

  hardDeleteCategory: async (id: string) => {
    return http.delete<{
      id: string;
      category_name: string;
      deleted_expenses_count: number;
      deleted_amount: number;
    }>(`/expenses/categories/${id}/hard-delete`);
  },

  getExpenses: async (filters: ExpenseFilters = {}) => {
    const params = new URLSearchParams();
    if (filters.search) params.append("search", filters.search);
    if (filters.category_id) params.append("category_id", filters.category_id);
    if (filters.payment_method) params.append("payment_method", filters.payment_method);
    if (filters.start_date) params.append("start_date", filters.start_date);
    if (filters.end_date) params.append("end_date", filters.end_date);
    if (filters.page) params.append("page", filters.page.toString());
    if (filters.page_size) params.append("page_size", filters.page_size.toString());

    const queryString = params.toString();
    return http.get<PaginatedResult<Expense>>(`/expenses${queryString ? `?${queryString}` : ""}`);
  },

  getExpenseById: async (id: string) => {
    return http.get<Expense>(`/expenses/${id}`);
  },

  createExpense: async (payload: ExpenseInput) => {
    return http.post<Expense>("/expenses", payload);
  },

  updateExpense: async (id: string, payload: Partial<ExpenseInput>) => {
    return http.put<Expense>(`/expenses/${id}`, payload);
  },

  deleteExpense: async (id: string) => {
    return http.delete<{ id: string }>(`/expenses/${id}`);
  },

  hardDeleteExpense: async (id: string) => {
    return http.delete<{ id: string }>(`/expenses/${id}/hard-delete`);
  },

  getReportSummary: async (filters: Omit<ExpenseFilters, "search" | "page" | "page_size"> = {}) => {
    const params = new URLSearchParams();
    if (filters.category_id) params.append("category_id", filters.category_id);
    if (filters.payment_method) params.append("payment_method", filters.payment_method);
    if (filters.start_date) params.append("start_date", filters.start_date);
    if (filters.end_date) params.append("end_date", filters.end_date);

    const queryString = params.toString();
    return http.get<ExpenseReportSummary>(`/expenses/report/summary${queryString ? `?${queryString}` : ""}`);
  },
};

export const farmService = {
  getFarms: async (status?: string) => {
    return http.get<FarmBalanceItem[]>("/farm/farms", status ? { status } : undefined);
  },

  getFarm: async (id: string) => {
    return http.get<FarmItem>(`/farm/farms/${id}`);
  },

  createFarm: async (payload: FarmPayload) => {
    return http.post<FarmItem>("/farm/farms", payload);
  },

  updateFarm: async (id: string, payload: Partial<FarmPayload>) => {
    return http.put<FarmItem>(`/farm/farms/${id}`, payload);
  },

  updatePreviousTray: async (id: string, previous_tray: number) => {
    return http.put<FarmBalanceItem>(`/farm/farms/${id}/previous-tray`, { previous_tray });
  },

  deleteFarm: async (id: string) => {
    return http.delete<{ id: string }>(`/farm/farms/${id}`);
  },

  createEntry: async (payload: FarmDailyEntryCreatePayload) => {
    return http.post<FarmDailyEntryItem>("/farm/entries", payload);
  },

  getEntries: async (params?: {
    page?: number;
    size?: number;
    start_date?: string;
    end_date?: string;
    farm_id?: string;
  }) => {
    return http.get<PaginatedResult<FarmDailyEntryItem>>("/farm/entries", params);
  },

  getEntry: async (id: string) => {
    return http.get<FarmDailyEntryItem>(`/farm/entries/${id}`);
  },

  updateEntry: async (id: string, payload: FarmDailyEntryUpdatePayload) => {
    return http.put<FarmDailyEntryItem>(`/farm/entries/${id}`, payload);
  },

  deleteEntry: async (id: string) => {
    return http.delete<{ id: string }>(`/farm/entries/${id}`);
  },

  createProduction: async (payload: FarmProductionCreatePayload) => {
    return http.post<FarmProductionItem>("/farm/production", payload);
  },

  getProductions: async (params?: {
    page?: number;
    size?: number;
    start_date?: string;
    end_date?: string;
    farm_id?: string;
    search?: string;
  }) => {
    return http.get<PaginatedResult<FarmProductionItem>>("/farm/production", params);
  },

  getProduction: async (id: string) => {
    return http.get<FarmProductionItem>(`/farm/production/${id}`);
  },

  updateProduction: async (id: string, payload: FarmProductionUpdatePayload) => {
    return http.put<FarmProductionItem>(`/farm/production/${id}`, payload);
  },

  deleteProduction: async (id: string) => {
    return http.delete<{ id: string }>(`/farm/production/${id}`);
  },

  createDelivery: async (payload: FarmDeliveryCreatePayload | FarmDeliveryBatchPayload) => {
    return http.post<FarmDeliveryItem>("/farm/delivery", payload);
  },

  getDeliveries: async (params?: {
    page?: number;
    size?: number;
    start_date?: string;
    end_date?: string;
    farm_id?: string;
    destination?: string;
    search?: string;
  }) => {
    return http.get<PaginatedResult<FarmDeliveryItem>>("/farm/delivery", params);
  },

  getDelivery: async (id: string) => {
    return http.get<FarmDeliveryItem>(`/farm/delivery/${id}`);
  },

  updateDelivery: async (id: string, payload: FarmDeliveryUpdatePayload) => {
    return http.put<FarmDeliveryItem>(`/farm/delivery/${id}`, payload);
  },

  deleteDelivery: async (id: string) => {
    return http.delete<{ id: string }>(`/farm/delivery/${id}`);
  },

  getFarmReport: async (params?: {
    farm_id?: string;
    start_date?: string;
    end_date?: string;
  }) => {
    return http.get<FarmReportResponse>("/farm/report", params);
  },

  getFarmLedger: async (farmId: string, params?: { start_date?: string; end_date?: string }) => {
    return http.get<FarmLedgerResponse>(`/farm/farms/${farmId}/ledger`, params);
  },
};

export const profileService = {
  getProfile: async () => {
    return http.get<UserItem>("/profile");
  },
  updateProfile: async (payload: { full_name?: string; profile_logo_url?: string | null }) => {
    return http.put<UserItem>("/profile", payload);
  },
};

export const accountsService = {
  getCashBook: async (params?: { target_date?: string; start_date?: string; end_date?: string }) => {
    return http.get<CashBookSummary>("/accounts/cash-book", params);
  },
  createCashOut: async (payload: CashOutInput) => {
    return http.post<CashOutItem>("/accounts/cash-out", payload);
  },
  getCashOuts: async (params?: { page?: number; size?: number; start_date?: string; end_date?: string; search?: string }) => {
    return http.get<PaginatedResult<CashOutItem>>("/accounts/cash-out", params);
  },
  getCashOut: async (id: string) => {
    return http.get<CashOutItem>(`/accounts/cash-out/${id}`);
  },
  updateCashOut: async (id: string, payload: CashOutUpdateInput) => {
    return http.put<CashOutItem>(`/accounts/cash-out/${id}`, payload);
  },
  deleteCashOut: async (id: string) => {
    return http.delete<{ id: string }>(`/accounts/cash-out/${id}`);
  },
  getSmartCashOutStatus: async (params?: { date?: string }) => {
    return http.get<SmartCashOutStatusData>("/accounts/cash-out/smart-status", params);
  },
  createSmartCashOut: async (payload: SmartCashOutBatchInput) => {
    return http.post<SmartCashOutBatchResponseData>("/accounts/cash-out/smart", payload);
  },
};

export const cashOutService = {
  createCashOut: accountsService.createCashOut,
  getCashOuts: accountsService.getCashOuts,
  getCashOut: accountsService.getCashOut,
  updateCashOut: accountsService.updateCashOut,
  deleteCashOut: accountsService.deleteCashOut,
  getSmartCashOutStatus: accountsService.getSmartCashOutStatus,
  createSmartCashOut: accountsService.createSmartCashOut,
};

export const settingsService = {
  getBusinessSettings: async () => {
    return http.get<any>("/settings/business");
  },
  updateBusinessSettings: async (payload: any) => {
    return http.put<any>("/settings/business", payload);
  },
  getSupplierPrintConfig: async () => {
    return http.get<{ supplier_id?: string | null; supplier?: any }>("/settings/supplier-print");
  },
  updateSupplierPrintConfig: async (payload: { supplier_id?: string | null }) => {
    return http.put<{ supplier_id?: string | null; supplier?: any }>("/settings/supplier-print", payload);
  },
  getStockReportCustomerConfig: async () => {
    return http.get<{ customer_id?: string | null; customer?: any }>("/settings/stock-report-customer");
  },
  updateStockReportCustomerConfig: async (payload: { customer_id?: string | null }) => {
    return http.put<{ customer_id?: string | null; customer?: any }>("/settings/stock-report-customer", payload);
  },
  getPrintMergeConfig: async () => {
    return http.get<{
      merge_mode: "normal" | "selected" | "all";
      selected_customer_ids: string[];
      selected_customers?: any[];
    }>("/settings/print-merge");
  },
  updatePrintMergeConfig: async (payload: {
    merge_mode: "normal" | "selected" | "all";
    selected_customer_ids: string[];
  }) => {
    return http.put<{
      merge_mode: "normal" | "selected" | "all";
      selected_customer_ids: string[];
      selected_customers?: any[];
    }>("/settings/print-merge", payload);
  },
};

export const reportService = {
  getStockReport: async (params: { product_id: string; target_date: string; timezone?: string }) => {
    return http.get<DailyStockReportData>("/reports/stock", params);
  },
  getCashReport: async (params?: { target_date?: string; start_date?: string; end_date?: string; timezone?: string }) => {
    return http.get<DailyCashReportData>("/reports/cash-report", params);
  },
  getCashOutReport: async (params?: {
    start_date?: string;
    end_date?: string;
    search?: string;
    reason?: string;
    created_by_id?: string;
    page?: number;
    page_size?: number;
    timezone?: string;
  }) => {
    return http.get<CashOutReportData>("/reports/cash-out", params);
  },
};

export const calculatorService = {
  getHistory: async (params: CalculatorHistoryFilters = {}) => {
    return http.get<PaginatedResult<CalculatorHistoryItem>>("/calculators/history", params);
  },
  createHistory: async (payload: CalculatorHistoryCreatePayload) => {
    return http.post<CalculatorHistoryItem>("/calculators/history", payload);
  },
  deleteHistoryItem: async (id: string) => {
    return http.delete<{ id: string }>(`/calculators/history/${id}`);
  },
  clearHistory: async (params: Omit<CalculatorHistoryFilters, "page" | "size" | "product_name"> = {}) => {
    const search = new URLSearchParams();
    if (params.target_date) search.append("target_date", params.target_date);
    if (params.start_date) search.append("start_date", params.start_date);
    if (params.end_date) search.append("end_date", params.end_date);
    if (params.show_all !== undefined) search.append("show_all", String(params.show_all));
    if (params.calculator_type) search.append("calculator_type", params.calculator_type);
    if (params.timezone) search.append("timezone", params.timezone);
    const qs = search.toString();
    return http.delete<{ deleted_count: number }>(`/calculators/history${qs ? `?${qs}` : ""}`);
  },
};

export const mcpKeyService = {
  getMeta: async () => {
    return http.get<McpKeyMetaResponse>("/mcp-keys/meta");
  },
  getCopyableUsers: async () => {
    return http.get<McpCopyableUser[]>("/mcp-keys/copyable-users");
  },
  listKeys: async () => {
    return http.get<McpKeyItem[]>("/mcp-keys");
  },
  createKey: async (payload: McpKeyCreatePayload) => {
    return http.post<McpKeyCreateResponse>("/mcp-keys", payload);
  },
  updateKey: async (id: string, payload: McpKeyUpdatePayload) => {
    return http.put<McpKeyItem>(`/mcp-keys/${id}`, payload);
  },
  rotateKey: async (id: string) => {
    return http.post<McpKeyCreateResponse>(`/mcp-keys/${id}/rotate`);
  },
  revokeKey: async (id: string) => {
    return http.delete<McpKeyItem>(`/mcp-keys/${id}`);
  },
  getActivity: async (params?: {
    key_id?: string;
    tool_name?: string;
    status_filter?: string;
    page?: number;
    size?: number;
  }) => {
    return http.get<PaginatedResult<McpActivityItem>>("/mcp-keys/activity", params);
  },
};





