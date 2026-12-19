"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Search,
  Eye,
  RotateCcw,
  CircleCheck,
  CircleAlert,
  Boxes,
  Printer,
  Loader2,
  ChevronLeft,
  ChevronRight,
} from "lucide-react";
import { productReturnService, productService, supplierService } from "@/services/api";
import { ProductItem, ProductReturnItem, SupplierItem } from "@/types";
import { PageHeader } from "@/components/common/page-header";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Label } from "@/components/ui/label";
import { CustomSelect } from "@/components/ui/custom-select";
import { ProductReturnViewModal } from "@/components/product-returns/product-return-view-modal";
import { printProductReturnVoucher } from "@/components/product-returns/product-return-export-utils";
import { useDebounce } from "@/hooks/use-debounce";
import { formatCurrency, formatDate, formatNumber } from "@/utils/formatters";
import { getTodayDateStr } from "@/utils/business-date";

export default function ProductReturnsReportPage() {
  const today = getTodayDateStr();
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState("");
  const [selectedSupplierId, setSelectedSupplierId] = useState<string>("");
  const [selectedProductId, setSelectedProductId] = useState<string>("");
  const [startDate, setStartDate] = useState(today);
  const [endDate, setEndDate] = useState(today);
  const [viewingReturn, setViewingReturn] = useState<ProductReturnItem | null>(null);
  const [printingId, setPrintingId] = useState<string | null>(null);

  const shiftDays = (days: number) => {
    const parseAndShift = (dateStr: string) => {
      if (!dateStr) return getTodayDateStr();
      const [y, m, d] = dateStr.split("-").map(Number);
      const date = new Date(y, m - 1, d);
      date.setDate(date.getDate() + days);
      const yyyy = date.getFullYear();
      const mm = String(date.getMonth() + 1).padStart(2, "0");
      const dd = String(date.getDate()).padStart(2, "0");
      return `${yyyy}-${mm}-${dd}`;
    };

    setStartDate(parseAndShift(startDate));
    setEndDate(parseAndShift(endDate));
    setPage(1);
  };

  const goToToday = () => {
    const todayStr = getTodayDateStr();
    setStartDate(todayStr);
    setEndDate(todayStr);
    setPage(1);
  };

  const handlePrintReturn = async (ret: ProductReturnItem) => {
    try {
      setPrintingId(ret.id);
      await printProductReturnVoucher(ret);
    } catch (err) {
      console.error("Failed to print product return voucher:", err);
    } finally {
      setPrintingId(null);
    }
  };

  const debouncedSearch = useDebounce(search, 300);

  const { data: productsData } = useQuery({
    queryKey: ["all-products-dropdown"],
    queryFn: () => productService.getProducts({ size: 100 }),
  });

  const products: ProductItem[] = productsData?.data?.items || [];
  const selectedProduct = products.find((p) => p.id === selectedProductId);

  const { data: suppliersData } = useQuery({
    queryKey: ["all-suppliers-dropdown"],
    queryFn: () => supplierService.getSuppliers({ size: 100 }),
  });

  const suppliers: SupplierItem[] = suppliersData?.data?.items || [];

  const { data: returnsData, isLoading } = useQuery({
    queryKey: [
      "product-returns-reports",
      page,
      debouncedSearch,
      selectedSupplierId,
      selectedProductId,
      startDate,
      endDate,
    ],
    queryFn: () =>
      productReturnService.getProductReturns({
        page,
        size: 15,
        search: debouncedSearch || undefined,
        supplier_id: selectedSupplierId || undefined,
        product_id: selectedProductId || undefined,
        start_date: startDate || undefined,
        end_date: endDate || undefined,
      }),
  });

  const { data: reportSummaryData, isLoading: isSummaryLoading } = useQuery({
    queryKey: [
      "product-returns-report-summary",
      debouncedSearch,
      selectedSupplierId,
      selectedProductId,
      startDate,
      endDate,
    ],
    queryFn: () =>
      productReturnService.getProductReturnReports({
        search: debouncedSearch || undefined,
        supplier_id: selectedSupplierId || undefined,
        product_id: selectedProductId || undefined,
        start_date: startDate || undefined,
        end_date: endDate || undefined,
      }),
  });

  const returns: ProductReturnItem[] = returnsData?.data?.items || [];
  const totalPages = returnsData?.data?.pages || 1;
  const pageSize = 15;
  const totalReturnedAmount = reportSummaryData?.data?.total_returned_amount ?? 0;
  const totalRefundReceived = reportSummaryData?.data?.total_refund_received ?? 0;
  const totalReturnsCount = reportSummaryData?.data?.total_returns_count ?? 0;
  const totalReturnUnits = reportSummaryData?.data?.total_return_units ?? 0;
  const netDueReduction = Math.max(0, totalReturnedAmount - totalRefundReceived);

  const hasActiveFilters = Boolean(
    search || selectedSupplierId || selectedProductId || startDate || endDate
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-4">
        <PageHeader
          title="Product Returns Report"
          description="Comprehensive report of all product returns to suppliers."
        />
        <div className="flex flex-wrap items-center gap-2.5 w-full md:w-auto">
          {/* Quick Date Navigation */}
          <div className="flex items-center gap-1 bg-card/60 backdrop-blur-sm p-1 rounded-xl border border-border/70 shadow-2xs">
            <Button
              type="button"
              variant="ghost"
              size="icon"
              onClick={() => shiftDays(-1)}
              className="h-8 w-8 text-muted-foreground hover:text-foreground rounded-lg"
              title="Previous Day (-1d)"
            >
              <ChevronLeft className="h-4 w-4" />
            </Button>
            <Button
              type="button"
              variant={startDate === today && endDate === today ? "default" : "ghost"}
              size="sm"
              onClick={goToToday}
              className="h-8 px-3 text-xs font-semibold rounded-lg"
              title="Reset to Today"
            >
              Today
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              onClick={() => shiftDays(1)}
              className="h-8 w-8 text-muted-foreground hover:text-foreground rounded-lg"
              title="Next Day (+1d)"
            >
              <ChevronRight className="h-4 w-4" />
            </Button>
          </div>

          {/* Responsive Date Range Selector */}
          <div className="flex flex-wrap items-center gap-2 bg-card/60 backdrop-blur-sm p-1.5 rounded-xl border border-border/70 shadow-2xs w-full sm:w-auto">
            <div className="flex items-center space-x-1.5 flex-1 sm:flex-none min-w-0">
              <Label
                htmlFor="start_date"
                className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider pl-1 shrink-0"
              >
                From
              </Label>
              <Input
                type="date"
                id="start_date"
                value={startDate}
                onChange={(e) => {
                  setStartDate(e.target.value);
                  setPage(1);
                }}
                className="w-full sm:w-auto h-8 text-xs bg-background/80 border-border/60 rounded-lg min-w-0"
              />
            </div>
            <span className="hidden sm:inline text-muted-foreground/40 text-xs font-bold">—</span>
            <div className="flex items-center space-x-1.5 flex-1 sm:flex-none min-w-0">
              <Label
                htmlFor="end_date"
                className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider shrink-0"
              >
                To
              </Label>
              <Input
                type="date"
                id="end_date"
                value={endDate}
                onChange={(e) => {
                  setEndDate(e.target.value);
                  setPage(1);
                }}
                className="w-full sm:w-auto h-8 text-xs bg-background/80 border-border/60 rounded-lg min-w-0"
              />
            </div>
          </div>
        </div>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4 mb-6">
        <Card className="border-border/60 bg-gradient-to-br from-card/80 to-card/40 backdrop-blur-sm shadow-xs rounded-2xl overflow-hidden hover:border-blue-500/30 transition-all">
          <CardContent className="p-3.5 sm:p-5 flex flex-col justify-between h-full">
            <div className="flex items-center justify-between gap-1 mb-1.5">
              <span className="text-[11px] sm:text-xs font-bold text-blue-600 dark:text-blue-400 uppercase tracking-wider truncate">
                {selectedProduct ? `${selectedProduct.name} Returns` : "Total Returns"}
              </span>
              <div className="h-7 w-7 rounded-lg bg-blue-500/10 dark:bg-blue-950/40 flex items-center justify-center shrink-0">
                <RotateCcw className="h-4 w-4 text-blue-600 dark:text-blue-400" />
              </div>
            </div>
            {isSummaryLoading ? (
              <Skeleton className="h-7 w-24 mt-0.5" />
            ) : (
              <div
                className="text-xl sm:text-2xl font-black tracking-tight text-blue-600 dark:text-blue-300 truncate"
                title={formatCurrency(totalReturnedAmount)}
              >
                {formatCurrency(totalReturnedAmount)}
              </div>
            )}
            <div className="mt-1 text-[11px] font-medium text-muted-foreground truncate">
              {totalReturnsCount} {totalReturnsCount === 1 ? "return" : "returns"}
            </div>
          </CardContent>
        </Card>

        <Card className="border-border/60 bg-gradient-to-br from-card/80 to-card/40 backdrop-blur-sm shadow-xs rounded-2xl overflow-hidden hover:border-emerald-500/30 transition-all">
          <CardContent className="p-3.5 sm:p-5 flex flex-col justify-between h-full">
            <div className="flex items-center justify-between gap-1 mb-1.5">
              <span className="text-[11px] sm:text-xs font-bold text-emerald-600 dark:text-emerald-400 uppercase tracking-wider truncate">
                {selectedProduct ? `${selectedProduct.name} Refund` : "Total Refunded"}
              </span>
              <div className="h-7 w-7 rounded-lg bg-emerald-500/10 dark:bg-emerald-950/40 flex items-center justify-center shrink-0">
                <CircleCheck className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
              </div>
            </div>
            {isSummaryLoading ? (
              <Skeleton className="h-7 w-24 mt-0.5" />
            ) : (
              <div
                className="text-xl sm:text-2xl font-black tracking-tight text-emerald-600 dark:text-emerald-300 truncate"
                title={formatCurrency(totalRefundReceived)}
              >
                {formatCurrency(totalRefundReceived)}
              </div>
            )}
          </CardContent>
        </Card>

        <Card className="border-border/60 bg-gradient-to-br from-card/80 to-card/40 backdrop-blur-sm shadow-xs rounded-2xl overflow-hidden hover:border-amber-500/30 transition-all">
          <CardContent className="p-3.5 sm:p-5 flex flex-col justify-between h-full">
            <div className="flex items-center justify-between gap-1 mb-1.5">
              <span className="text-[11px] sm:text-xs font-bold text-amber-600 dark:text-amber-400 uppercase tracking-wider truncate">
                Due Reduction
              </span>
              <div className="h-7 w-7 rounded-lg bg-amber-500/10 dark:bg-amber-950/40 flex items-center justify-center shrink-0">
                <CircleAlert className="h-4 w-4 text-amber-600 dark:text-amber-400" />
              </div>
            </div>
            {isSummaryLoading ? (
              <Skeleton className="h-7 w-24 mt-0.5" />
            ) : (
              <div
                className="text-xl sm:text-2xl font-black tracking-tight text-amber-600 dark:text-amber-300 truncate"
                title={formatCurrency(netDueReduction)}
              >
                {formatCurrency(netDueReduction)}
              </div>
            )}
          </CardContent>
        </Card>

        <Card className="border-border/60 bg-gradient-to-br from-card/80 to-card/40 backdrop-blur-sm shadow-xs rounded-2xl overflow-hidden hover:border-purple-500/30 transition-all">
          <CardContent className="p-3.5 sm:p-5 flex flex-col justify-between h-full">
            <div className="flex items-center justify-between gap-1 mb-1.5">
              <span className="text-[11px] sm:text-xs font-bold text-purple-600 dark:text-purple-400 uppercase tracking-wider truncate">
                {selectedProduct ? `${selectedProduct.name} Units` : "Total Units"}
              </span>
              <div className="h-7 w-7 rounded-lg bg-purple-500/10 dark:bg-purple-950/40 flex items-center justify-center shrink-0">
                <Boxes className="h-4 w-4 text-purple-600 dark:text-purple-400" />
              </div>
            </div>
            {isSummaryLoading ? (
              <Skeleton className="h-7 w-24 mt-0.5" />
            ) : (
              <div
                className="text-xl sm:text-2xl font-black tracking-tight text-purple-600 dark:text-purple-300 truncate"
                title={formatNumber(totalReturnUnits)}
              >
                {formatNumber(totalReturnUnits)}
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Filters & Table Card */}
      <Card className="border-border/60 bg-card/50 backdrop-blur-sm shadow-xs rounded-2xl overflow-hidden flex flex-col">
        <div className="p-3.5 sm:p-4 border-b border-border/60 bg-muted/15 flex flex-col sm:flex-row gap-3 items-stretch sm:items-center justify-between">
          <div className="relative w-full sm:w-72">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
            <Input
              placeholder="Search return no, PO or supplier..."
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              className="pl-9 bg-background/80 border-border/60 h-9 text-xs rounded-xl w-full"
            />
          </div>

          <div className="flex flex-wrap items-center gap-2.5 w-full sm:w-auto">
            {/* Supplier Dropdown Filter */}
            <CustomSelect
              value={selectedSupplierId}
              onValueChange={(val) => {
                setSelectedSupplierId(val);
                setPage(1);
              }}
              options={[
                { value: "", label: "All Suppliers" },
                ...suppliers.map((sup) => ({
                  value: sup.id,
                  label: `${sup.name}${sup.phone ? ` (${sup.phone})` : ""}`,
                  keywords: `${sup.name} ${sup.phone || ""}`,
                })),
              ]}
              placeholder="All Suppliers"
              searchPlaceholder="Search supplier name or phone..."
              emptyText="No suppliers found"
              searchable={true}
              ariaLabel="Filter by supplier"
              className="w-full sm:w-48"
              triggerClassName="h-9 text-xs font-medium rounded-xl border-border/60 bg-background/80"
            />

            {/* Product Dropdown Filter */}
            <CustomSelect
              value={selectedProductId}
              onValueChange={(val) => {
                setSelectedProductId(val);
                setPage(1);
              }}
              options={[
                { value: "", label: "All Products" },
                ...products.map((product) => ({
                  value: product.id,
                  label: product.name,
                })),
              ]}
              placeholder="All Products"
              searchPlaceholder="Search product..."
              emptyText="No products found"
              searchable={true}
              ariaLabel="Filter by product"
              className="w-full sm:w-48"
              triggerClassName="h-9 text-xs font-medium rounded-xl border-border/60 bg-background/80"
            />

            {hasActiveFilters && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-9 text-xs rounded-xl border-border/60 bg-background/80 w-full sm:w-auto"
                onClick={() => {
                  setStartDate("");
                  setEndDate("");
                  setSearch("");
                  setSelectedSupplierId("");
                  setSelectedProductId("");
                  setPage(1);
                }}
              >
                Show All
              </Button>
            )}
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-muted/30 text-muted-foreground">
              <tr>
                <th className="px-3 py-2.5 align-middle font-medium w-[60px] text-center whitespace-nowrap">#</th>
                <th className="px-3 py-2.5 align-middle font-medium text-left whitespace-nowrap">Return No</th>
                <th className="px-3 py-2.5 align-middle font-medium text-left whitespace-nowrap">PO No</th>
                <th className="px-3 py-2.5 align-middle font-medium text-left whitespace-nowrap">Date</th>
                <th className="px-3 py-2.5 align-middle font-medium text-left whitespace-nowrap">Supplier</th>
                <th className="px-3 py-2.5 align-middle font-medium text-left whitespace-nowrap">
                  {selectedProduct ? `${selectedProduct.name} Total` : "Grand Total"}
                </th>
                <th className="px-3 py-2.5 align-middle font-medium text-left whitespace-nowrap">
                  {selectedProduct ? `${selectedProduct.name} Refund` : "Refunded"}
                </th>
                <th className="px-3 py-2.5 align-middle font-medium text-right whitespace-nowrap w-[90px]">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {isLoading ? (
                Array.from({ length: 5 }).map((_, i) => (
                  <tr key={i} className="h-10">
                    <td className="px-3 py-2 align-middle text-center"><Skeleton className="h-4 w-6 mx-auto" /></td>
                    <td className="px-3 py-2 align-middle"><Skeleton className="h-4 w-20" /></td>
                    <td className="px-3 py-2 align-middle"><Skeleton className="h-4 w-20" /></td>
                    <td className="px-3 py-2 align-middle"><Skeleton className="h-4 w-24" /></td>
                    <td className="px-3 py-2 align-middle"><Skeleton className="h-4 w-32" /></td>
                    <td className="px-3 py-2 align-middle"><Skeleton className="h-4 w-20" /></td>
                    <td className="px-3 py-2 align-middle"><Skeleton className="h-4 w-20" /></td>
                    <td className="px-3 py-2 align-middle text-right"><Skeleton className="h-4 w-14 ml-auto" /></td>
                  </tr>
                ))
              ) : returns.length === 0 ? (
                <tr>
                  <td colSpan={8} className="p-8 text-center text-muted-foreground">
                    No product returns found matching your criteria.
                  </td>
                </tr>
              ) : (
                returns.map((ret, index) => {
                  const serialNumber = (page - 1) * pageSize + index + 1;
                  const matchingItems = selectedProductId
                    ? ret.items?.filter((it) => it.product_id === selectedProductId) || []
                    : [];
                  const isProductFiltered = Boolean(selectedProductId && matchingItems.length > 0);
                  const itemTotal = matchingItems.reduce((acc, it) => acc + (it.total_price || 0), 0);
                  const itemQuantity = matchingItems.reduce((acc, it) => acc + (it.quantity || 0), 0);
                  const itemRefund =
                    ret.grand_total > 0 ? itemTotal * (ret.refund_received / ret.grand_total) : 0;

                  return (
                    <tr key={ret.id} className="hover:bg-accent/40 transition-colors h-10">
                      <td className="px-3 py-2 align-middle text-center font-medium text-muted-foreground whitespace-nowrap">
                        {serialNumber}
                      </td>
                      <td className="px-3 py-2 align-middle font-medium text-blue-600 dark:text-blue-400 whitespace-nowrap">
                        {ret.return_no}
                      </td>
                      <td className="px-3 py-2 align-middle font-medium text-primary whitespace-nowrap">
                        {ret.purchase?.purchase_no || ret.purchase?.invoice_no || "-"}
                      </td>
                      <td className="px-3 py-2 align-middle text-muted-foreground whitespace-nowrap">
                        {formatDate(ret.return_date)}
                      </td>
                      <td
                        className="px-3 py-2 align-middle font-medium text-foreground whitespace-nowrap max-w-[200px] truncate"
                        title={ret.supplier?.name || "Walk-in Vendor"}
                      >
                        {ret.supplier?.name || "Walk-in Vendor"}
                      </td>
                      <td className="px-3 py-2 align-middle whitespace-nowrap">
                        {isProductFiltered ? (
                          <div className="flex flex-col">
                            <span className="font-semibold text-foreground">{formatCurrency(itemTotal)}</span>
                            <span className="text-[10px] text-muted-foreground font-normal">
                              {formatNumber(itemQuantity)} {matchingItems[0]?.product?.unit || "pcs"} • Ret:{" "}
                              {formatCurrency(ret.grand_total)}
                            </span>
                          </div>
                        ) : (
                          <span className="font-semibold text-foreground">{formatCurrency(ret.grand_total)}</span>
                        )}
                      </td>
                      <td className="px-3 py-2 align-middle whitespace-nowrap">
                        {isProductFiltered ? (
                          <div className="flex flex-col">
                            <span className="font-semibold text-emerald-500">{formatCurrency(itemRefund)}</span>
                            <span className="text-[10px] text-muted-foreground/80 font-normal">
                              Ret: {formatCurrency(ret.refund_received)}
                            </span>
                          </div>
                        ) : (
                          <Badge variant={ret.refund_received > 0 ? "secondary" : "outline"} className="font-medium">
                            {formatCurrency(ret.refund_received)}
                          </Badge>
                        )}
                      </td>
                      <td className="px-3 py-2 align-middle text-right whitespace-nowrap">
                        <div className="flex items-center justify-end gap-1.5">
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-7 w-7 text-muted-foreground hover:text-foreground"
                            onClick={() => setViewingReturn(ret)}
                            title="View Details"
                          >
                            <Eye className="h-3.5 w-3.5" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-7 w-7 text-muted-foreground hover:text-foreground"
                            onClick={() => handlePrintReturn(ret)}
                            disabled={printingId === ret.id}
                            title="Print Voucher"
                          >
                            {printingId === ret.id ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
                            ) : (
                              <Printer className="h-3.5 w-3.5 text-primary" />
                            )}
                          </Button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {totalPages > 1 && (
          <div className="flex items-center justify-between p-4 border-t bg-muted/20">
            <span className="text-xs text-muted-foreground">
              Page {page} of {totalPages}
            </span>
            <div className="flex space-x-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={page === 1}
              >
                Previous
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                disabled={page === totalPages}
              >
                Next
              </Button>
            </div>
          </div>
        )}
      </Card>

      <ProductReturnViewModal
        productReturn={viewingReturn}
        isOpen={!!viewingReturn}
        onClose={() => setViewingReturn(null)}
      />
    </div>
  );
}
