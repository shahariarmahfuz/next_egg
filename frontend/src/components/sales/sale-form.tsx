"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  ShoppingCart,
  Search,
  Trash2,
  Save,
  Printer,
  ArrowLeft,
  Loader2,
  UserCheck,
  Package,
  AlertTriangle,
  ChevronsUpDown,
} from "lucide-react";
import { customerService, productService, saleService } from "@/services/api";
import {
  CashSaleRemainderPayload,
  CustomerItem,
  ProductItem,
  SaleCreatePayload,
} from "@/types";
import {
  CashSaleRemainderPanel,
  KnownRemainderRow,
} from "@/components/sales/cash-sale-remainder-panel";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { useDebounce } from "@/hooks/use-debounce";
import { formatCurrency } from "@/utils/formatters";
import {
  calculateDueAmount,
  calculateGrandTotal,
  calculateLineTotal,
  calculateSubtotal,
  calculateUnitPrice,
  roundToPrecision,
} from "@/utils/price";
import { cn } from "@/lib/utils";
import { toast } from "sonner";
import { getTodayDateStr, businessDateToISO } from "@/utils/business-date";

interface LineItemState {
  product: ProductItem;
  quantity: number;
  unit_price: number;
  total_price: number;
  pricing_mode: "unit_price" | "total_price";
  error?: string;
}

export function SaleForm() {
  const router = useRouter();
  const queryClient = useQueryClient();

  // Customer State
  const [customerSearch, setCustomerSearch] = useState("");
  const [selectedCustomer, setSelectedCustomer] = useState<CustomerItem | null>(null);
  const [openCustomerPopover, setOpenCustomerPopover] = useState(false);

  // Special Cash Sale Remainder Mode (normally OFF)
  const [isRemainderMode, setIsRemainderMode] = useState(false);
  const [subtractExistingToday, setSubtractExistingToday] = useState(true);
  const [remTotalQuantity, setRemTotalQuantity] = useState("");
  const [remAmountMode, setRemAmountMode] = useState<"total_amount" | "remainder_unit_price">("total_amount");
  const [remTotalAmount, setRemTotalAmount] = useState("");
  const [remUnitPrice, setRemUnitPrice] = useState("");
  const [remProduct, setRemProduct] = useState<ProductItem | null>(null);
  const [remKnownItems, setRemKnownItems] = useState<KnownRemainderRow[]>([]);

  // Form Fields State
  const [saleDate, setSaleDate] = useState<string>(
    getTodayDateStr()
  );
  const [customInvoiceNo, setCustomInvoiceNo] = useState<string>("");

  // Product Search State
  const [productSearch, setProductSearch] = useState("");
  const [openProductPopover, setOpenProductPopover] = useState(false);

  // Invoice Line Items State
  const [lineItems, setLineItems] = useState<LineItemState[]>([]);

  // Header Financial Parameters
  const [orderDiscount, setOrderDiscount] = useState<number>(0);
  const [taxAmount, setTaxAmount] = useState<number>(0);
  const [paidAmount, setPaidAmount] = useState<number>(0);
  const [notes, setNotes] = useState("");

  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const debouncedCustomerQuery = useDebounce(customerSearch, 300);
  const debouncedProductQuery = useDebounce(productSearch, 300);

  // Fetch Customers Search
  const { data: customerSearchData, isLoading: isCustomerLoading } = useQuery({
    queryKey: ["customers-search", debouncedCustomerQuery],
    queryFn: () => customerService.getCustomers({ search: debouncedCustomerQuery, size: 20 }),
    enabled: true,
  });

  // Fetch Cash Sale Remainder Context (default cash customer & today's existing entries) when ON
  const { data: remainderContextRes, isLoading: isRemainderContextLoading } = useQuery({
    queryKey: ["cash-sale-remainder-context", saleDate, selectedCustomer?.id || "default"],
    queryFn: () =>
      saleService.getCashSaleRemainderContext({
        date: saleDate,
        customer_id: selectedCustomer?.id,
      }),
    enabled: isRemainderMode,
  });

  const remainderContext = remainderContextRes?.data;

  // Auto-select default cash sale customer (e.g. 'নগদ বিক্রি') when switching Remainder Mode ON without a customer
  useEffect(() => {
    if (isRemainderMode && !selectedCustomer && remainderContext?.customer) {
      setSelectedCustomer(remainderContext.customer);
    }
  }, [isRemainderMode, selectedCustomer, remainderContext?.customer]);

  // Build debounced dry-run preview request when Remainder Mode inputs are valid
  const serializedRemainderPreviewReq = useMemo(() => {
    if (!isRemainderMode || !remProduct) return "";
    const qtyNum = Number(remTotalQuantity);
    if (!Number.isFinite(qtyNum) || qtyNum <= 0) return "";
    if (!selectedCustomer && !remainderContext?.customer) return "";

    const validKnown: {
      product_id: string;
      quantity: number;
      total_price?: number;
      unit_price?: number;
    }[] = [];

    for (const row of remKnownItems) {
      const hasAnyValue = Boolean(row.product || row.quantity.trim() || row.priceValue.trim());
      if (!hasAnyValue) continue;
      const rowQty = Number(row.quantity);
      const rowPrice = Number(row.priceValue);
      if (
        !row.product ||
        !Number.isFinite(rowQty) ||
        rowQty <= 0 ||
        row.priceValue.trim() === "" ||
        !Number.isFinite(rowPrice) ||
        rowPrice < 0
      ) {
        return "";
      }
      validKnown.push({
        product_id: row.product.id,
        quantity: rowQty,
        total_price: row.priceMode === "total_price" ? rowPrice : undefined,
        unit_price: row.priceMode === "unit_price" ? rowPrice : undefined,
      });
    }

    const totalAmtTrim = remTotalAmount.trim();
    const remRateTrim = remUnitPrice.trim();
    const payload: CashSaleRemainderPayload = {
      total_quantity: qtyNum,
      total_amount:
        remAmountMode === "total_amount" && totalAmtTrim !== "" && Number.isFinite(Number(totalAmtTrim))
          ? Number(totalAmtTrim)
          : undefined,
      remainder_unit_price:
        remAmountMode === "remainder_unit_price" && remRateTrim !== "" && Number.isFinite(Number(remRateTrim))
          ? Number(remRateTrim)
          : undefined,
      known_items: validKnown,
      remainder_product_id: remProduct.id,
      customer_id: selectedCustomer?.id || remainderContext?.customer?.id,
      date: saleDate,
      subtract_existing_today: subtractExistingToday,
      dry_run: true,
    };
    return JSON.stringify(payload);
  }, [
    isRemainderMode,
    remProduct,
    remTotalQuantity,
    remAmountMode,
    remTotalAmount,
    remUnitPrice,
    remKnownItems,
    selectedCustomer,
    remainderContext?.customer,
    saleDate,
    subtractExistingToday,
  ]);

  const debouncedRemainderReq = useDebounce(serializedRemainderPreviewReq, 250);

  const {
    data: remainderPreviewRes,
    isFetching: isRemainderPreviewFetching,
    error: remainderPreviewQueryError,
  } = useQuery({
    queryKey: ["cash-sale-remainder-preview", debouncedRemainderReq],
    queryFn: () =>
      saleService.submitCashSaleRemainder(JSON.parse(debouncedRemainderReq) as CashSaleRemainderPayload),
    enabled: isRemainderMode && Boolean(debouncedRemainderReq),
    retry: false,
  });

  const remainderPreview = remainderPreviewRes?.data || null;
  const remainderPreviewError =
    remainderPreviewQueryError instanceof Error ? remainderPreviewQueryError.message : null;

  // Fetch Products Search
  const { data: productSearchData, isLoading: isProductLoading } = useQuery({
    queryKey: ["products-search", debouncedProductQuery],
    queryFn: () => productService.getProducts({ search: debouncedProductQuery, status: "active", product_type: "NORMAL", size: 20 }),
    enabled: true,
  });

  const customerSuggestions: CustomerItem[] = customerSearchData?.data?.items || [];
  const productSuggestions: ProductItem[] = productSearchData?.data?.items || [];

  // Line Item Calculations: Total = Quantity * Unit Price
  // Using shared calculateLineTotal from @/utils/price

  // Add Product to Invoice
  const handleSelectProduct = (product: ProductItem) => {
    if (product.product_type === "FARM") {
      setErrorMsg(`"${product.name}" is a Farm Product (Quantity Tracking Only) and cannot be sold via regular sales.`);
      return;
    }
    const existingIndex = lineItems.findIndex((item) => item.product.id === product.id);

    if (existingIndex >= 0) {
      const existing = lineItems[existingIndex];
      const newQty = existing.quantity + 1;

      const updated = [...lineItems];
      let newTotal = existing.total_price;
      let newUnit = existing.unit_price;

      if (existing.pricing_mode === "total_price") {
        newUnit = calculateUnitPrice(existing.total_price, newQty);
      } else {
        newTotal = calculateLineTotal(newQty, existing.unit_price);
      }

      updated[existingIndex] = {
        ...existing,
        quantity: newQty,
        unit_price: newUnit,
        total_price: newTotal,
        error: undefined,
      };
      setLineItems(updated);
    } else {
      const newItem: LineItemState = {
        product,
        quantity: 1,
        unit_price: product.selling_price,
        total_price: calculateLineTotal(1, product.selling_price),
        pricing_mode: "unit_price",
      };
      setLineItems([...lineItems, newItem]);
    }

    setProductSearch("");
    setOpenProductPopover(false);
    setErrorMsg(null);
  };

  // Update Line Item Values
  const handleUpdateItem = (
    index: number,
    field: "quantity" | "unit_price" | "total_price",
    value: number
  ) => {
    const updated = [...lineItems];
    const item = { ...updated[index] };

    if (field === "quantity") {
      item.quantity = value;
      if (value <= 0) {
        item.error = "Quantity must be greater than zero";
      } else {
        item.error = undefined;
      }

      // Quantity change:
      // Mode B (total_price): Total Price is AUTHORITATIVE. Recalculate Unit Price = Total Price / Quantity
      // Mode A (unit_price): Unit Price is AUTHORITATIVE. Recalculate Total Price = Quantity * Unit Price
      if (value > 0) {
        if (item.pricing_mode === "total_price") {
          item.unit_price = calculateUnitPrice(item.total_price, item.quantity);
        } else {
          item.total_price = calculateLineTotal(item.quantity, item.unit_price);
        }
      }
    } else if (field === "unit_price") {
      item.pricing_mode = "unit_price";
      item.unit_price = value < 0 ? 0 : roundToPrecision(value, 4);
      // Mode A: Total Price = Quantity * Unit Price
      if (item.quantity > 0) {
        item.total_price = calculateLineTotal(item.quantity, item.unit_price);
      }
    } else if (field === "total_price") {
      item.pricing_mode = "total_price";
      item.total_price = value < 0 ? 0 : roundToPrecision(value, 4);
      // Mode B: Total Price is authoritative. Unit Price = Total Price / Quantity
      if (item.quantity > 0) {
        item.unit_price = calculateUnitPrice(item.total_price, item.quantity);
      } else {
        item.error = "Quantity must be greater than zero to set total price";
      }
    }

    updated[index] = item;
    setLineItems(updated);
  };

  // Remove Line Item
  const handleRemoveItem = (index: number) => {
    setLineItems(lineItems.filter((_, i) => i !== index));
  };

  // Real-time Summary Calculations
  const subtotal = calculateSubtotal(lineItems);
  const grandTotal = calculateGrandTotal(subtotal, orderDiscount, taxAmount);
  const dueAmount = calculateDueAmount(grandTotal, paidAmount);

  const projectedCustomerDue = roundToPrecision(
    (selectedCustomer?.current_balance || 0) + dueAmount,
    4
  );

  // Form Submit Handler
  const createSaleMutation = useMutation({
    mutationFn: (payload: SaleCreatePayload) => saleService.createSale(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["sales"] });
      queryClient.invalidateQueries({ queryKey: ["sales-reports"] });
      queryClient.invalidateQueries({ queryKey: ["products"] });
      queryClient.invalidateQueries({ queryKey: ["customers"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      queryClient.invalidateQueries({ queryKey: ["dashboardSummary"] });
      queryClient.invalidateQueries({ queryKey: ["cash-book"] });
    },
  });

  const cashRemainderMutation = useMutation({
    mutationFn: (payload: CashSaleRemainderPayload) => saleService.submitCashSaleRemainder(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["sales"] });
      queryClient.invalidateQueries({ queryKey: ["sales-reports"] });
      queryClient.invalidateQueries({ queryKey: ["products"] });
      queryClient.invalidateQueries({ queryKey: ["customers"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      queryClient.invalidateQueries({ queryKey: ["dashboardSummary"] });
      queryClient.invalidateQueries({ queryKey: ["cash-book"] });
      queryClient.invalidateQueries({ queryKey: ["cash-sale-remainder-context"] });
      queryClient.invalidateQueries({ queryKey: ["cash-sale-remainder-preview"] });
    },
  });

  const handleAddKnownItem = () => {
    setRemKnownItems((prev) => [
      ...prev,
      {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        product: null,
        quantity: "",
        priceMode: "total_price",
        priceValue: "",
      },
    ]);
  };

  const handleUpdateKnownItem = (id: string, patch: Partial<KnownRemainderRow>) => {
    setRemKnownItems((prev) => prev.map((row) => (row.id === id ? { ...row, ...patch } : row)));
  };

  const handleRemoveKnownItem = (id: string) => {
    setRemKnownItems((prev) => prev.filter((row) => row.id !== id));
  };

  const handleRemainderSubmit = async (andPrint: boolean) => {
    const activeCustomer = selectedCustomer || remainderContext?.customer || null;
    if (!activeCustomer) {
      setErrorMsg("Please select a Cash Sale customer (e.g. নগদ বিক্রি).");
      return;
    }
    const qtyNum = Number(remTotalQuantity);
    if (!Number.isFinite(qtyNum) || qtyNum <= 0) {
      setErrorMsg("Please enter a valid Total Day Quantity (> 0).");
      return;
    }
    if (!remProduct) {
      setErrorMsg("Please select the Remainder Product.");
      return;
    }

    const parsedKnown: {
      product_id: string;
      quantity: number;
      total_price?: number;
      unit_price?: number;
    }[] = [];
    for (const row of remKnownItems) {
      const hasAnyValue = Boolean(row.product || row.quantity.trim() || row.priceValue.trim());
      if (!hasAnyValue) continue;
      const rowQty = Number(row.quantity);
      const rowPrice = Number(row.priceValue);
      if (!row.product) {
        setErrorMsg("Please select a product for every known item row or remove incomplete rows.");
        return;
      }
      if (!Number.isFinite(rowQty) || rowQty <= 0) {
        setErrorMsg(`Please enter a valid quantity (> 0) for '${row.product.name}'.`);
        return;
      }
      if (row.priceValue.trim() === "" || !Number.isFinite(rowPrice) || rowPrice < 0) {
        setErrorMsg(`Please enter a valid price for '${row.product.name}'.`);
        return;
      }
      parsedKnown.push({
        product_id: row.product.id,
        quantity: rowQty,
        total_price: row.priceMode === "total_price" ? rowPrice : undefined,
        unit_price: row.priceMode === "unit_price" ? rowPrice : undefined,
      });
    }

    if (remainderPreview?.already_up_to_date) {
      const msg =
        remainderPreview.message ||
        "আজকের নগদ বিক্রি আগেই সম্পূর্ণ এন্ট্রি করা আছে, নতুন কোনো অবশিষ্ট পিস বাকি নেই।";
      toast.info(msg);
      return;
    }

    const totalAmtTrim = remTotalAmount.trim();
    const remRateTrim = remUnitPrice.trim();
    const payload: CashSaleRemainderPayload = {
      total_quantity: qtyNum,
      total_amount:
        remAmountMode === "total_amount" && totalAmtTrim !== "" && Number.isFinite(Number(totalAmtTrim))
          ? Number(totalAmtTrim)
          : undefined,
      remainder_unit_price:
        remAmountMode === "remainder_unit_price" && remRateTrim !== "" && Number.isFinite(Number(remRateTrim))
          ? Number(remRateTrim)
          : undefined,
      known_items: parsedKnown,
      remainder_product_id: remProduct.id,
      customer_id: activeCustomer.id,
      date: saleDate,
      subtract_existing_today: subtractExistingToday,
      dry_run: false,
      invoice_no: customInvoiceNo.trim() || undefined,
      notes: notes.trim() || undefined,
    };

    setIsSubmitting(true);
    try {
      const res = await cashRemainderMutation.mutateAsync(payload);
      const data = res?.data;
      if (data?.needs_clarification || data?.already_up_to_date) {
        const msg = data.message || "Please review the calculated remainder details.";
        setErrorMsg(msg);
        toast.info(msg);
        return;
      }

      toast.success(
        data?.sale?.invoice_no
          ? `Cash sale remainder saved (${data.sale.invoice_no}).`
          : "Cash sale remainder saved successfully."
      );
      if (andPrint && data?.sale?.id) {
        router.push(`/sales/${data.sale.id}/print`);
      } else {
        setRemTotalQuantity("");
        setRemTotalAmount("");
        setRemUnitPrice("");
        setRemKnownItems([]);
        setNotes("");
        setCustomInvoiceNo("");
      }
    } catch (err: any) {
      const msg = err?.message || "Failed to save cash sale remainder.";
      setErrorMsg(msg);
      toast.error(msg);
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleSubmit = async (andPrint: boolean = false) => {
    setErrorMsg(null);

    if (isRemainderMode) {
      await handleRemainderSubmit(andPrint);
      return;
    }

    // Validations
    if (!selectedCustomer) {
      setErrorMsg("Please select a registered customer.");
      return;
    }

    if (lineItems.length === 0) {
      setErrorMsg("Cannot submit empty sales invoice. Please add at least one product.");
      return;
    }

    const hasErrors = lineItems.some((item) => item.error !== undefined);
    if (hasErrors) {
      setErrorMsg("Please fix stock validation errors on invoice items before submitting.");
      return;
    }

    setIsSubmitting(true);

    try {
      const payload: SaleCreatePayload = {
        customer_id: selectedCustomer?.id || "",
        invoice_no: customInvoiceNo.trim() || undefined,
        sale_date: businessDateToISO(saleDate),
        items: lineItems.map((item) => ({
          product_id: item.product.id,
          quantity: item.quantity,
          unit_price: roundToPrecision(item.unit_price, 4),
          discount: 0,
          total_price: roundToPrecision(item.total_price, 4),
          pricing_mode: item.pricing_mode,
        })),
        discount_amount: roundToPrecision(orderDiscount, 4),
        tax_amount: roundToPrecision(taxAmount, 4),
        paid_amount: roundToPrecision(paidAmount, 4),
        notes: notes.trim() || undefined,
        note: notes.trim() || undefined,
      };

      const res = await createSaleMutation.mutateAsync(payload);
      toast.success("Sales invoice created successfully.");

      if (andPrint && res?.data?.id) {
        router.push(`/sales/${res.data.id}/print`);
      } else {
        // Reset the form manually since we stay on the page
        setLineItems([]);
        setOrderDiscount(0);
        setTaxAmount(0);
        setPaidAmount(0);
        setNotes("");
        setCustomInvoiceNo("");
      }
    } catch (err: any) {
      const msg = err.message || "Failed to process sale order.";
      setErrorMsg(msg);
      toast.error(msg);
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="space-y-6 max-w-full w-full pb-12">
      {/* Header */}
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-foreground flex items-center gap-2">
            <ShoppingCart className="h-5 w-5 sm:h-6 sm:w-6 text-primary shrink-0" />
            <span>Add Sale</span>
          </h1>
          <p className="text-xs text-muted-foreground mt-0.5 truncate">
            {isRemainderMode
              ? "Auto-calculate remaining daily cash sales"
              : "Create a new sales invoice"}
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => router.push("/sales")}
          className="shrink-0 h-9 text-xs"
        >
          <ArrowLeft className="mr-1.5 h-3.5 w-3.5" />
          Back
        </Button>
      </div>

      {errorMsg && (
        <div className="p-4 rounded-xl bg-destructive/15 text-destructive border border-destructive/30 text-xs flex items-center gap-2">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      {/* Main Grid: Left = Sale Details & Items (Expanded), Right = Order Summary */}
      <div className="grid grid-cols-1 lg:grid-cols-3 xl:grid-cols-4 gap-6 w-full">
        {/* Left Column (Span 2 on LG, Span 3 on XL) */}
        <div className="lg:col-span-2 xl:col-span-3 space-y-6 w-full">
          {/* Unified "Sale Details" Card */}
          <Card className="glass-card w-full">
            <CardHeader className="py-3 px-4 border-b">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-sm font-semibold flex items-center gap-2 shrink-0">
                  <ShoppingCart className="h-4 w-4 text-primary shrink-0" />
                  <span>Sale Details</span>
                </CardTitle>

                <button
                  type="button"
                  role="switch"
                  aria-checked={isRemainderMode}
                  aria-label="Toggle Daily Remainder Mode"
                  onClick={() => {
                    const nextMode = !isRemainderMode;
                    setIsRemainderMode(nextMode);
                    setErrorMsg(null);
                  }}
                  className={cn(
                    "inline-flex items-center gap-2 rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer shrink-0",
                    isRemainderMode
                      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                      : "border-border bg-muted/40 text-muted-foreground hover:bg-muted/70 hover:text-foreground"
                  )}
                >
                  <span>Auto Remainder</span>
                  <span
                    className={cn(
                      "relative inline-flex h-4 w-7 shrink-0 items-center rounded-full transition-colors",
                      isRemainderMode ? "bg-emerald-600" : "bg-muted-foreground/30"
                    )}
                  >
                    <span
                      className={cn(
                        "inline-block h-3 w-3 rounded-full bg-white shadow-sm transition-transform",
                        isRemainderMode ? "translate-x-3.5" : "translate-x-0.5"
                      )}
                    />
                  </span>
                </button>
              </div>
            </CardHeader>
            <CardContent className="p-4 space-y-4">
              {/* Row 1 (Full Width): Customer */}
              <div className="space-y-1.5 w-full">
                <label className="text-xs font-semibold text-foreground block">
                  Customer
                </label>
                <Popover open={openCustomerPopover} onOpenChange={setOpenCustomerPopover}>
                  <PopoverTrigger asChild>
                    {selectedCustomer ? (
                      /* Entire customer card is clickable to reopen selector - NO "Change Customer" button */
                      <div className="p-3 rounded-xl bg-primary/10 border border-primary/20 hover:bg-primary/15 cursor-pointer transition-colors flex items-center justify-between gap-3 text-xs w-full">
                        <div className="flex items-center gap-2 min-w-0">
                          <UserCheck className="h-4 w-4 text-primary shrink-0" />
                          <span className="font-bold text-foreground truncate">{selectedCustomer.name}</span>
                        </div>
                        <ChevronsUpDown className="h-4 w-4 shrink-0 text-muted-foreground opacity-70" />
                      </div>
                    ) : (
                      <Button
                        variant="outline"
                        role="combobox"
                        aria-expanded={openCustomerPopover}
                        className="w-full justify-between h-10 text-xs font-normal bg-background/50 border-input hover:bg-accent/50"
                      >
                        <span className="flex items-center gap-2 text-muted-foreground truncate">
                          <Search className="h-3.5 w-3.5 shrink-0 opacity-70" />
                          Select customer...
                        </span>
                        <ChevronsUpDown className="ml-2 h-4 w-4 shrink-0 opacity-50" />
                      </Button>
                    )}
                  </PopoverTrigger>
                  <PopoverContent className="w-[var(--radix-popover-trigger-width)] p-0" align="start">
                    <Command shouldFilter={false}>
                      <CommandInput
                        placeholder="Search by name, code, or phone..."
                        value={customerSearch}
                        onValueChange={setCustomerSearch}
                      />
                      <CommandList>
                        {isCustomerLoading ? (
                          <div className="py-6 text-center text-xs text-muted-foreground flex items-center justify-center gap-2">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            Searching customers...
                          </div>
                        ) : customerSuggestions.length === 0 ? (
                          <CommandEmpty>No customers found.</CommandEmpty>
                        ) : (
                          <CommandGroup>
                            {customerSuggestions.map((cust) => (
                              <CommandItem
                                key={cust.id}
                                value={`${cust.name} ${cust.customer_code || ""} ${cust.phone || ""} ${cust.id}`}
                                onSelect={() => {
                                  setSelectedCustomer(cust);
                                  setOpenCustomerPopover(false);
                                  setCustomerSearch("");
                                }}
                                className="py-2.5 px-3 hover:bg-accent/70 cursor-pointer text-xs"
                              >
                                <span className="font-medium text-foreground">
                                  {cust.name}{cust.phone ? ` (${cust.phone})` : ""}
                                </span>
                              </CommandItem>
                            ))}
                          </CommandGroup>
                        )}
                      </CommandList>
                    </Command>
                  </PopoverContent>
                </Popover>
              </div>

              {/* Row 2: Sale Date, Phone, Address */}
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                {/* Sale Date */}
                <div className="space-y-1.5">
                  <label className="text-xs font-semibold text-foreground block">
                    Sale Date
                  </label>
                  <Input
                    type="date"
                    value={saleDate}
                    onChange={(e) => setSaleDate(e.target.value)}
                    className="h-10 text-xs bg-background/50"
                  />
                </div>

                {/* Phone */}
                <div className="space-y-1.5">
                  <label className="text-xs font-semibold text-foreground block">
                    Phone
                  </label>
                  <Input
                    readOnly
                    value={selectedCustomer?.phone || ""}
                    placeholder="N/A"
                    className="h-10 text-xs bg-muted/40 text-muted-foreground"
                  />
                </div>

                {/* Address */}
                <div className="space-y-1.5">
                  <label className="text-xs font-semibold text-foreground block">
                    Address
                  </label>
                  <Input
                    readOnly
                    value={selectedCustomer?.address || ""}
                    placeholder="N/A"
                    className="h-10 text-xs bg-muted/40 text-muted-foreground truncate"
                  />
                </div>
              </div>

              {/* Row 3: Customer Code, Invoice Number */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {/* Customer Code */}
                <div className="space-y-1.5">
                  <label className="text-xs font-semibold text-foreground block">
                    Customer Code
                  </label>
                  <Input
                    readOnly
                    value={selectedCustomer?.customer_code || ""}
                    placeholder="N/A"
                    className="h-10 text-xs bg-muted/40 text-muted-foreground"
                  />
                </div>

                {/* Invoice # */}
                <div className="space-y-1.5">
                  <label className="text-xs font-semibold text-foreground block">
                    Invoice # <span className="text-muted-foreground font-normal">(Optional)</span>
                  </label>
                  <Input
                    type="text"
                    value={customInvoiceNo}
                    onChange={(e) => setCustomInvoiceNo(e.target.value)}
                    placeholder="Auto-generated if empty"
                    className="h-10 text-xs bg-background/50"
                  />
                </div>
              </div>

              {!isRemainderMode && (
                /* Row 4: Product Search */
                <div className="space-y-1.5 pt-2 border-t w-full">
                <label className="text-xs font-semibold text-foreground flex items-center gap-1.5">
                  <Package className="h-3.5 w-3.5 text-primary" /> Add Product
                </label>
                <Popover open={openProductPopover} onOpenChange={setOpenProductPopover}>
                  <PopoverTrigger asChild>
                    <Button
                      variant="outline"
                      role="combobox"
                      aria-expanded={openProductPopover}
                      className="w-full justify-between h-10 text-xs font-normal bg-background/50 border-input hover:bg-accent/50"
                    >
                      <span className="flex items-center gap-2 text-muted-foreground truncate">
                        <Search className="h-3.5 w-3.5 shrink-0 opacity-70" />
                        Search product...
                      </span>
                      <ChevronsUpDown className="ml-2 h-4 w-4 shrink-0 opacity-50" />
                    </Button>
                  </PopoverTrigger>
                  <PopoverContent className="w-[var(--radix-popover-trigger-width)] p-0" align="start">
                    <Command shouldFilter={false}>
                      <CommandInput
                        placeholder="Search product by name, code, or barcode..."
                        value={productSearch}
                        onValueChange={setProductSearch}
                      />
                      <CommandList>
                        {isProductLoading ? (
                          <div className="py-6 text-center text-xs text-muted-foreground flex items-center justify-center gap-2">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            Searching products...
                          </div>
                        ) : productSuggestions.length === 0 ? (
                          <CommandEmpty>No products found.</CommandEmpty>
                        ) : (
                          <CommandGroup>
                            {productSuggestions.map((prod) => {
                              const formattedLabel = `${prod.name}${prod.product_code ? ` (${prod.product_code})` : ""}`;

                              return (
                                <CommandItem
                                  key={prod.id}
                                  value={`${prod.name} ${prod.product_code || ""} ${prod.barcode || ""} ${prod.id}`}
                                  onSelect={() => {
                                    handleSelectProduct(prod);
                                    setOpenProductPopover(false);
                                    setProductSearch("");
                                  }}
                                  className="py-2.5 px-3 border-b last:border-b-0 hover:bg-accent/70 cursor-pointer text-xs flex items-center justify-between"
                                >
                                  {/* Single line display: Product Name (Product Code) */}
                                  <div className="truncate text-xs font-medium text-foreground min-w-0" title={formattedLabel}>
                                    {formattedLabel}
                                  </div>
                                  <span className={cn(
                                    "text-[10px] font-semibold shrink-0 ml-2",
                                    prod.current_stock > 0 ? "text-muted-foreground" : "text-amber-600 dark:text-amber-400 font-bold"
                                  )}>
                                    Stock: {prod.current_stock}
                                  </span>
                                </CommandItem>
                              );
                            })}
                          </CommandGroup>
                        )}
                      </CommandList>
                    </Command>
                  </PopoverContent>
                </Popover>
                </div>
              )}
            </CardContent>
          </Card>

          {isRemainderMode ? (
            <CashSaleRemainderPanel
              saleDate={saleDate}
              selectedCustomer={selectedCustomer}
              contextLoading={isRemainderContextLoading}
              alreadyEnteredToday={
                remainderPreview?.already_entered_today ?? remainderContext?.already_entered_today ?? []
              }
              subtractExistingToday={subtractExistingToday}
              onSubtractExistingTodayChange={setSubtractExistingToday}
              totalQuantity={remTotalQuantity}
              onTotalQuantityChange={setRemTotalQuantity}
              amountMode={remAmountMode}
              onAmountModeChange={setRemAmountMode}
              totalAmount={remTotalAmount}
              onTotalAmountChange={setRemTotalAmount}
              remainderUnitPrice={remUnitPrice}
              onRemainderUnitPriceChange={setRemUnitPrice}
              remainderProduct={remProduct}
              onRemainderProductChange={setRemProduct}
              knownItems={remKnownItems}
              onAddKnownItem={handleAddKnownItem}
              onUpdateKnownItem={handleUpdateKnownItem}
              onRemoveKnownItem={handleRemoveKnownItem}
              preview={remainderPreview}
              previewLoading={isRemainderPreviewFetching}
              previewError={remainderPreviewError}
            />
          ) : (
            /* Invoice Line Items Table */
            <Card className="glass-card overflow-hidden w-full">
            <CardHeader className="pb-3 border-b">
              <div className="flex justify-between items-center">
                <CardTitle className="text-sm font-semibold">Invoice Items ({lineItems.length})</CardTitle>
                {lineItems.length > 0 && (
                  <Button variant="ghost" size="sm" onClick={() => setLineItems([])} className="text-xs text-destructive hover:bg-destructive/10">
                    Clear All
                  </Button>
                )}
              </div>
            </CardHeader>
            {/* Desktop Table (hidden on mobile, visible on sm and up) */}
            <div className="hidden sm:block overflow-x-auto w-full">
              <table className="w-full text-left text-xs">
                <thead className="bg-muted/50 border-b font-semibold text-muted-foreground uppercase text-[11px] tracking-wider">
                  <tr>
                    <th className="px-3.5 py-2.5">Item Description</th>
                    <th className="px-3.5 py-2.5 w-24">Quantity</th>
                    <th className="px-3.5 py-2.5 w-28">Unit Price</th>
                    <th className="px-3.5 py-2.5 w-28 text-right">Total Price</th>
                    <th className="px-3.5 py-2.5 w-12 text-center">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {lineItems.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="p-8 text-center text-muted-foreground">
                        No items added yet. Search and select a product above.
                      </td>
                    </tr>
                  ) : (
                    lineItems.map((item, idx) => (
                      <tr key={`${item.product.id}-${idx}`} className="hover:bg-accent/40 transition-colors">
                        <td className="px-3.5 py-3 align-top">
                          <div className="font-bold text-foreground">{item.product.name}</div>
                          <div className="text-[11px] text-muted-foreground">
                            Code: {item.product.product_code} | Current Stock: {item.product.current_stock} {item.product.unit}
                          </div>
                          {item.error && (
                            <div className="text-[10px] font-bold text-destructive mt-1 flex items-center gap-1">
                              <AlertTriangle className="h-3 w-3" /> {item.error}
                            </div>
                          )}
                        </td>
                        <td className="px-3.5 py-3 align-top">
                          <Input
                            type="number"
                            min="0.0001"
                            step="any"
                            value={item.quantity}
                            onChange={(e) => handleUpdateItem(idx, "quantity", parseFloat(e.target.value) || 0)}
                            className="h-8 text-xs font-bold w-20"
                          />
                        </td>
                        <td className="px-3.5 py-3 align-top">
                          <Input
                            type="number"
                            step="any"
                            min="0"
                            value={item.unit_price}
                            onChange={(e) => handleUpdateItem(idx, "unit_price", parseFloat(e.target.value) || 0)}
                            className="h-8 text-xs font-bold w-24"
                          />
                        </td>
                        <td className="px-3.5 py-3 align-top">
                          <Input
                            type="number"
                            step="any"
                            min="0"
                            value={item.total_price}
                            onChange={(e) => handleUpdateItem(idx, "total_price", parseFloat(e.target.value) || 0)}
                            className="h-8 text-xs font-bold w-24 text-right"
                          />
                        </td>
                        <td className="px-3.5 py-3 align-top text-center">
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-7 w-7 text-destructive hover:bg-destructive/10"
                            onClick={() => handleRemoveItem(idx)}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </Button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>

            {/* Mobile Card Layout (visible on mobile <sm, hidden on sm and up) */}
            <div className="sm:hidden w-full">
              {lineItems.length === 0 ? (
                <div className="p-6 text-center text-xs text-muted-foreground">
                  No items added yet. Search and select a product above.
                </div>
              ) : (
                <div className="divide-y divide-border">
                  {lineItems.map((item, idx) => (
                    <div key={`mobile-${item.product.id}-${idx}`} className="p-3 space-y-2.5">
                      {/* Product Name & Delete Action */}
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0 flex-1">
                          <div className="font-bold text-foreground text-xs leading-snug break-words">
                            {item.product.name}
                          </div>
                          <div className="text-[11px] text-muted-foreground mt-0.5 break-words">
                            Code: {item.product.product_code || "N/A"}
                            {item.product.current_stock !== undefined && (
                              <span> · Stock: {item.product.current_stock} {item.product.unit || "pcs"}</span>
                            )}
                          </div>
                          {item.error && (
                            <div className="text-[10px] font-bold text-destructive mt-1 flex items-center gap-1">
                              <AlertTriangle className="h-3 w-3 shrink-0" />
                              <span className="break-words">{item.error}</span>
                            </div>
                          )}
                        </div>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          className="h-7 w-7 text-destructive hover:bg-destructive/10 shrink-0"
                          onClick={() => handleRemoveItem(idx)}
                          title="Remove item"
                          aria-label={`Remove ${item.product.name}`}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      </div>

                      {/* Quantity & Unit Price side-by-side */}
                      <div className="grid grid-cols-2 gap-2">
                        <div className="space-y-1 min-w-0">
                          <label className="text-[10px] font-semibold text-muted-foreground uppercase tracking-wider block">
                            Quantity
                          </label>
                          <Input
                            type="number"
                            min="0.0001"
                            step="any"
                            value={item.quantity}
                            onChange={(e) => handleUpdateItem(idx, "quantity", parseFloat(e.target.value) || 0)}
                            className="h-8 text-xs font-bold w-full"
                          />
                        </div>
                        <div className="space-y-1 min-w-0">
                          <label className="text-[10px] font-semibold text-muted-foreground uppercase tracking-wider block">
                            Unit Price
                          </label>
                          <Input
                            type="number"
                            step="any"
                            min="0"
                            value={item.unit_price}
                            onChange={(e) => handleUpdateItem(idx, "unit_price", parseFloat(e.target.value) || 0)}
                            className="h-8 text-xs font-bold w-full"
                          />
                        </div>
                      </div>

                      {/* Total Price */}
                      <div className="space-y-1 min-w-0">
                        <label className="text-[10px] font-semibold text-muted-foreground uppercase tracking-wider block">
                          Total Price
                        </label>
                        <Input
                          type="number"
                          step="any"
                          min="0"
                          value={item.total_price}
                          onChange={(e) => handleUpdateItem(idx, "total_price", parseFloat(e.target.value) || 0)}
                          className="h-8 text-xs font-bold w-full"
                        />
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </Card>
          )}
        </div>

        {/* Right Column: Order Financial Summary (Span 1) */}
        <div className="space-y-6 lg:col-span-1 w-full">
          <Card className="glass-card sticky top-6">
            <CardHeader className="pb-3 border-b">
              <CardTitle className="text-sm font-semibold flex items-center justify-between">
                <span>Order Summary</span>
                <Badge
                  variant="outline"
                  className={cn(
                    "text-[10px] font-semibold uppercase",
                    isRemainderMode && "border-emerald-500/40 text-emerald-600 dark:text-emerald-400"
                  )}
                >
                  {isRemainderMode ? "Auto Remainder" : "Standard"}
                </Badge>
              </CardTitle>
            </CardHeader>
            <CardContent className="p-4 space-y-4 text-xs">
              {isRemainderMode ? (
                <>
                  {(() => {
                    const targetTotal = (remainderPreview?.target_day_totals || []).reduce(
                      (acc, item) => acc + item.total_price,
                      0
                    );
                    const matchedIds = new Set(
                      (remainderPreview?.target_day_totals || []).map((item) => item.product_id)
                    );
                    const enteredMatchedTotal = subtractExistingToday
                      ? (remainderPreview?.already_entered_today || [])
                          .filter((item) => matchedIds.has(item.product_id))
                          .reduce((acc, item) => acc + item.total_price, 0)
                      : 0;
                    const remainderNewTotal = remainderPreview?.new_sale_grand_total ?? 0;

                    return (
                      <>
                        <div className="space-y-2 border-b pb-3">
                          <div className="flex justify-between text-muted-foreground">
                            <span>Day Target Total:</span>
                            <span className="font-semibold text-foreground">{formatCurrency(targetTotal)}</span>
                          </div>
                          {subtractExistingToday && (
                            <div className="flex justify-between text-muted-foreground">
                              <span>Already Entered (-):</span>
                              <span className="font-semibold text-foreground">
                                {formatCurrency(enteredMatchedTotal)}
                              </span>
                            </div>
                          )}
                          <div className="flex justify-between pt-2 text-sm font-extrabold border-t text-foreground">
                            <span>Remaining Invoice Total:</span>
                            <span className="text-primary">{formatCurrency(remainderNewTotal)}</span>
                          </div>
                        </div>

                        <div className="space-y-2 border-b pb-3">
                          <div className="flex justify-between text-xs font-semibold">
                            <span className="text-foreground">Paid Amount (100% Cash):</span>
                            <span className="font-extrabold text-emerald-500">
                              {formatCurrency(remainderNewTotal)}
                            </span>
                          </div>
                          <div className="flex justify-between text-xs font-semibold">
                            <span className="text-muted-foreground">Outstanding Due:</span>
                            <span className="text-emerald-500">{formatCurrency(0)}</span>
                          </div>
                        </div>
                      </>
                    );
                  })()}
                </>
              ) : (
                <>
                  {/* Financial Calculation Breakdown */}
                  <div className="space-y-2 border-b pb-3">
                    <div className="flex justify-between text-muted-foreground">
                      <span>Items Subtotal:</span>
                      <span className="font-semibold text-foreground">{formatCurrency(subtotal)}</span>
                    </div>

                    <div className="flex justify-between items-center">
                      <span className="text-muted-foreground">Order Discount ($):</span>
                      <Input
                        type="number"
                        step="any"
                        min="0"
                        value={orderDiscount}
                        onChange={(e) => setOrderDiscount(parseFloat(e.target.value) || 0)}
                        className="h-7 text-xs font-bold w-28 text-right"
                      />
                    </div>

                    <div className="flex justify-between items-center">
                      <span className="text-muted-foreground">Tax Amount ($):</span>
                      <Input
                        type="number"
                        step="any"
                        min="0"
                        value={taxAmount}
                        onChange={(e) => setTaxAmount(parseFloat(e.target.value) || 0)}
                        className="h-7 text-xs font-bold w-28 text-right"
                      />
                    </div>

                    <div className="flex justify-between pt-2 text-sm font-extrabold border-t text-foreground">
                      <span>Grand Total:</span>
                      <span className="text-primary">{formatCurrency(grandTotal)}</span>
                    </div>
                  </div>

                  {/* Payment Input */}
                  <div className="space-y-3 border-b pb-3">
                    <div className="flex justify-between items-center">
                      <span className="font-semibold text-foreground">Paid Amount ($):</span>
                      <Input
                        type="number"
                        step="any"
                        min="0"
                        value={paidAmount}
                        onChange={(e) => setPaidAmount(parseFloat(e.target.value) || 0)}
                        className="h-8 text-sm font-extrabold w-32 text-right text-emerald-500"
                      />
                    </div>

                    <div className="flex justify-between text-xs font-semibold">
                      <span className="text-muted-foreground">Outstanding Due:</span>
                      <span className={dueAmount > 0 ? "text-amber-500 font-bold" : "text-emerald-500"}>
                        {formatCurrency(dueAmount)}
                      </span>
                    </div>
                  </div>
                </>
              )}

              {/* Customer Account Impact */}
              {selectedCustomer && (
                <div className="p-3 rounded-xl bg-accent/40 border space-y-1 text-[11px]">
                  <div className="flex justify-between text-muted-foreground">
                    <span>Existing Balance:</span>
                    <span>{formatCurrency(selectedCustomer.current_balance)}</span>
                  </div>
                  <div className="flex justify-between font-bold border-t pt-1 text-foreground">
                    <span>New Account Due:</span>
                    {(() => {
                      const effDue = isRemainderMode ? selectedCustomer.current_balance : projectedCustomerDue;
                      return (
                        <span className={effDue > 0 ? "text-amber-500" : "text-emerald-500"}>
                          {formatCurrency(effDue)}
                        </span>
                      );
                    })()}
                  </div>
                </div>
              )}

              {/* Note */}
              <div className="space-y-1">
                <label className="text-xs font-semibold text-foreground block">Note (Optional)</label>
                <textarea
                  rows={2}
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Enter remarks, delivery requests, or sale notes..."
                  className="w-full rounded-md border border-input bg-background/50 p-2 text-xs"
                />
              </div>

              {/* Action Buttons */}
              <div className="space-y-2 pt-2">
                <Button
                  className="w-full h-10 text-xs font-bold"
                  disabled={isSubmitting}
                  onClick={() => handleSubmit(false)}
                >
                  {isSubmitting ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Save className="mr-2 h-4 w-4" />}
                  Save Sales Invoice
                </Button>

                <Button
                  variant="secondary"
                  className="w-full h-10 text-xs font-bold"
                  disabled={isSubmitting}
                  onClick={() => handleSubmit(true)}
                >
                  {isSubmitting ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Printer className="mr-2 h-4 w-4" />}
                  Save & Print Receipt
                </Button>
              </div>
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
