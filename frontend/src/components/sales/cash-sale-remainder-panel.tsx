"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  Calculator,
  CheckCircle2,
  ChevronsUpDown,
  History,
  Info,
  Loader2,
  Package,
  Plus,
  Search,
  Trash2,
} from "lucide-react";
import { productService } from "@/services/api";
import {
  CashSaleRemainderLineSummary,
  CashSaleRemainderResponseData,
  CustomerItem,
  ProductItem,
} from "@/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { useDebounce } from "@/hooks/use-debounce";
import { cn } from "@/lib/utils";
import { formatCurrency } from "@/utils/formatters";

export interface KnownRemainderRow {
  id: string;
  product: ProductItem | null;
  quantity: string;
  priceMode: "total_price" | "unit_price";
  priceValue: string;
}

interface ProductPickerProps {
  selectedProduct: ProductItem | null;
  onSelect: (product: ProductItem) => void;
  placeholder: string;
  excludeProductId?: string;
}

function ProductSearchPicker({
  selectedProduct,
  onSelect,
  placeholder,
  excludeProductId,
}: ProductPickerProps) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebounce(search, 250);

  const { data, isLoading } = useQuery({
    queryKey: ["products-search-remainder", debouncedSearch],
    queryFn: () =>
      productService.getProducts({
        search: debouncedSearch,
        status: "active",
        product_type: "NORMAL",
        size: 30,
      }),
    enabled: open,
  });

  const products = (data?.data?.items || []).filter(
    (p) => !excludeProductId || p.id !== excludeProductId
  );

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="outline"
          role="combobox"
          aria-expanded={open}
          className="w-full justify-between h-10 text-xs font-normal bg-background/50 border-input hover:bg-accent/50"
        >
          {selectedProduct ? (
            <span className="truncate font-semibold text-foreground text-left">
              {selectedProduct.name}
              {selectedProduct.product_code ? ` (${selectedProduct.product_code})` : ""}
            </span>
          ) : (
            <span className="flex items-center gap-2 text-muted-foreground truncate">
              <Search className="h-3.5 w-3.5 shrink-0 opacity-70" />
              {placeholder}
            </span>
          )}
          <ChevronsUpDown className="ml-2 h-4 w-4 shrink-0 opacity-50" />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-[var(--radix-popover-trigger-width)] min-w-[260px] p-0" align="start">
        <Command shouldFilter={false}>
          <CommandInput
            placeholder="Search product by name, code, or barcode..."
            value={search}
            onValueChange={setSearch}
          />
          <CommandList>
            {isLoading ? (
              <div className="py-6 text-center text-xs text-muted-foreground flex items-center justify-center gap-2">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                Searching products...
              </div>
            ) : products.length === 0 ? (
              <CommandEmpty>No products found.</CommandEmpty>
            ) : (
              <CommandGroup>
                {products.map((prod) => {
                  const label = `${prod.name}${prod.product_code ? ` (${prod.product_code})` : ""}`;
                  return (
                    <CommandItem
                      key={prod.id}
                      value={`${label} ${prod.id}`}
                      onSelect={() => {
                        onSelect(prod);
                        setOpen(false);
                        setSearch("");
                      }}
                      className="py-2.5 px-3 border-b last:border-b-0 hover:bg-accent/70 cursor-pointer text-xs flex items-center justify-between"
                    >
                      <div className="truncate text-xs font-medium text-foreground min-w-0" title={label}>
                        {label}
                      </div>
                      <span
                        className={cn(
                          "text-[10px] font-semibold shrink-0 ml-2",
                          prod.current_stock > 0
                            ? "text-muted-foreground"
                            : "text-amber-600 dark:text-amber-400 font-bold"
                        )}
                      >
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
  );
}

interface CashSaleRemainderPanelProps {
  saleDate: string;
  selectedCustomer: CustomerItem | null;
  contextLoading: boolean;
  alreadyEnteredToday: CashSaleRemainderLineSummary[];
  subtractExistingToday: boolean;
  onSubtractExistingTodayChange: (val: boolean) => void;
  totalQuantity: string;
  onTotalQuantityChange: (val: string) => void;
  amountMode: "total_amount" | "remainder_unit_price";
  onAmountModeChange: (mode: "total_amount" | "remainder_unit_price") => void;
  totalAmount: string;
  onTotalAmountChange: (val: string) => void;
  remainderUnitPrice: string;
  onRemainderUnitPriceChange: (val: string) => void;
  remainderProduct: ProductItem | null;
  onRemainderProductChange: (prod: ProductItem | null) => void;
  knownItems: KnownRemainderRow[];
  onAddKnownItem: () => void;
  onUpdateKnownItem: (id: string, patch: Partial<KnownRemainderRow>) => void;
  onRemoveKnownItem: (id: string) => void;
  preview: CashSaleRemainderResponseData | null;
  previewLoading: boolean;
  previewError: string | null;
}

export function CashSaleRemainderPanel({
  saleDate,
  selectedCustomer,
  contextLoading,
  alreadyEnteredToday,
  subtractExistingToday,
  onSubtractExistingTodayChange,
  totalQuantity,
  onTotalQuantityChange,
  amountMode,
  onAmountModeChange,
  totalAmount,
  onTotalAmountChange,
  remainderUnitPrice,
  onRemainderUnitPriceChange,
  remainderProduct,
  onRemainderProductChange,
  knownItems,
  onAddKnownItem,
  onUpdateKnownItem,
  onRemoveKnownItem,
  preview,
  previewLoading,
  previewError,
}: CashSaleRemainderPanelProps) {
  const existingMap = new Map(alreadyEnteredToday.map((it) => [it.product_id, it]));
  const deltaMap = new Map((preview?.new_items_to_add || []).map((it) => [it.product_id, it]));

  return (
    <div className="space-y-6">
      {/* Today's Entries Card */}
      <Card className="glass-card border-primary/25 w-full">
        <CardHeader className="py-3 px-4 border-b">
          <div className="flex items-center justify-between gap-2">
            <CardTitle className="text-sm font-semibold flex items-center gap-2">
              <History className="h-4 w-4 text-primary shrink-0" />
              <span>Today&apos;s Entries</span>
            </CardTitle>
            <div className="flex items-center gap-1.5">
              {selectedCustomer && (
                <Badge variant="outline" className="text-[10px] font-semibold">
                  {selectedCustomer.name}
                </Badge>
              )}
              <Badge variant="secondary" className="text-[10px]">
                {saleDate}
              </Badge>
            </div>
          </div>
        </CardHeader>
        <CardContent className="p-4 space-y-3 text-xs">
          {contextLoading ? (
            <div className="flex items-center gap-2 text-muted-foreground py-1">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              Loading entries...
            </div>
          ) : !selectedCustomer ? (
            <div className="p-3 rounded-lg bg-amber-500/10 border border-amber-500/30 text-amber-700 dark:text-amber-300 flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>Select a customer above to check today&apos;s entries.</span>
            </div>
          ) : alreadyEnteredToday.length === 0 ? (
            <div className="text-muted-foreground">
              No sales recorded yet for <span className="font-semibold text-foreground">{selectedCustomer.name}</span> on{" "}
              <span className="font-semibold text-foreground">{saleDate}</span>.
            </div>
          ) : (
            <div className="flex flex-wrap gap-2">
              {alreadyEnteredToday.map((item) => (
                <div
                  key={item.product_id}
                  className="px-2.5 py-1.5 rounded-lg bg-muted/60 border text-xs flex items-center gap-2"
                >
                  <span className="font-semibold text-foreground">{item.product_name}:</span>
                  <span>{item.quantity} pcs</span>
                  <span className="text-muted-foreground">({formatCurrency(item.total_price)})</span>
                </div>
              ))}
            </div>
          )}

          <label className="flex items-start gap-2.5 pt-1 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={subtractExistingToday}
              onChange={(e) => onSubtractExistingTodayChange(e.target.checked)}
              className="mt-0.5 h-4 w-4 rounded border-input accent-primary cursor-pointer"
            />
            <span className="text-xs leading-snug text-foreground">
              <span className="font-semibold">Subtract today&apos;s earlier entries</span>{" "}
              <span className="text-muted-foreground block sm:inline">
                (adds only the remaining balance)
              </span>
            </span>
          </label>
        </CardContent>
      </Card>

      {/* Main Remainder Inputs Card */}
      <Card className="glass-card w-full">
        <CardHeader className="py-3 px-4 border-b">
          <div className="flex items-center justify-between gap-2">
            <CardTitle className="text-sm font-semibold flex items-center gap-2">
              <Calculator className="h-4 w-4 text-primary shrink-0" />
              <span>Day Total &amp; Remainder</span>
            </CardTitle>
            <Badge variant="secondary" className="text-[10px]">
              Full Cash Paid
            </Badge>
          </div>
        </CardHeader>
        <CardContent className="p-4 space-y-5 text-xs">
          {/* Primary Totals & Remainder Product */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-foreground block">
                Total Day Quantity *
              </label>
              <Input
                type="number"
                min="0"
                step="any"
                placeholder="e.g. 6827"
                value={totalQuantity}
                onChange={(e) => onTotalQuantityChange(e.target.value)}
                className="h-10 text-xs font-bold bg-background/50"
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-foreground block">
                Remainder Product *
              </label>
              <ProductSearchPicker
                selectedProduct={remainderProduct}
                onSelect={(prod) => onRemainderProductChange(prod)}
                placeholder="Select product..."
              />
            </div>
          </div>

          {/* Total Day Amount vs Remainder Unit Rate */}
          <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="text-xs font-semibold text-foreground">
                {amountMode === "total_amount" ? "Day Total Amount" : "Remaining Unit Price"}
              </label>
              <div className="inline-flex rounded-md border bg-muted/40 p-0.5">
                <button
                  type="button"
                  onClick={() => onAmountModeChange("total_amount")}
                  className={cn(
                    "px-2.5 py-1 rounded text-[11px] font-medium transition-colors cursor-pointer",
                    amountMode === "total_amount"
                      ? "bg-background text-foreground shadow-sm"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  Total Amount
                </button>
                <button
                  type="button"
                  onClick={() => onAmountModeChange("remainder_unit_price")}
                  className={cn(
                    "px-2.5 py-1 rounded text-[11px] font-medium transition-colors cursor-pointer",
                    amountMode === "remainder_unit_price"
                      ? "bg-background text-foreground shadow-sm"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  Unit Rate
                </button>
              </div>
            </div>

            {amountMode === "total_amount" ? (
              <Input
                type="number"
                min="0"
                step="any"
                placeholder="e.g. 68443"
                value={totalAmount}
                onChange={(e) => onTotalAmountChange(e.target.value)}
                className="h-10 text-xs font-bold bg-background/50"
              />
            ) : (
              <Input
                type="number"
                min="0"
                step="any"
                placeholder="e.g. 10.00"
                value={remainderUnitPrice}
                onChange={(e) => onRemainderUnitPriceChange(e.target.value)}
                className="h-10 text-xs font-bold bg-background/50"
              />
            )}
          </div>

          {/* Specific Items Section */}
          <div className="pt-3 border-t space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-xs font-semibold text-foreground flex items-center gap-1.5">
                  <Package className="h-3.5 w-3.5 text-primary" />
                  Specific Items <span className="text-muted-foreground font-normal">(Optional)</span>
                </h3>
                <p className="text-[11px] text-muted-foreground">
                  Products with known counts (e.g. Duck/White eggs) subtracted from total quantity.
                </p>
              </div>
              <Button type="button" variant="outline" size="sm" onClick={onAddKnownItem} className="h-8 text-xs">
                <Plus className="mr-1.5 h-3.5 w-3.5" />
                Add Item
              </Button>
            </div>

            {knownItems.length === 0 ? (
              <div className="p-4 rounded-lg border border-dashed text-center text-muted-foreground text-[11px]">
                No specific items added. Total quantity goes directly to the remainder product.
              </div>
            ) : (
              <div className="space-y-3">
                {knownItems.map((row) => (
                  <div
                    key={row.id}
                    className="p-3 rounded-xl border bg-muted/20 space-y-3 sm:space-y-0 sm:grid sm:grid-cols-12 sm:gap-3 sm:items-end"
                  >
                    <div className="sm:col-span-5 space-y-1">
                      <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block">
                        Product
                      </label>
                      <ProductSearchPicker
                        selectedProduct={row.product}
                        onSelect={(prod) => onUpdateKnownItem(row.id, { product: prod })}
                        placeholder="Select product..."
                        excludeProductId={remainderProduct?.id}
                      />
                    </div>

                    <div className="sm:col-span-2 space-y-1">
                      <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block">
                        Qty
                      </label>
                      <Input
                        type="number"
                        min="0"
                        step="any"
                        placeholder="Qty"
                        value={row.quantity}
                        onChange={(e) => onUpdateKnownItem(row.id, { quantity: e.target.value })}
                        className="h-10 text-xs font-bold bg-background/50"
                      />
                    </div>

                    <div className="sm:col-span-4 space-y-1">
                      <div className="flex items-center justify-between gap-1">
                        <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                          {row.priceMode === "total_price" ? "Total Price" : "Unit Price"}
                        </label>
                        <button
                          type="button"
                          onClick={() =>
                            onUpdateKnownItem(row.id, {
                              priceMode: row.priceMode === "total_price" ? "unit_price" : "total_price",
                            })
                          }
                          className="text-[10px] font-semibold text-primary hover:underline cursor-pointer"
                        >
                          Use {row.priceMode === "total_price" ? "Rate" : "Total"}
                        </button>
                      </div>
                      <Input
                        type="number"
                        min="0"
                        step="any"
                        placeholder={row.priceMode === "total_price" ? "Amount" : "Rate"}
                        value={row.priceValue}
                        onChange={(e) => onUpdateKnownItem(row.id, { priceValue: e.target.value })}
                        className="h-10 text-xs font-bold bg-background/50"
                      />
                    </div>

                    <div className="sm:col-span-1 flex justify-end">
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        onClick={() => onRemoveKnownItem(row.id)}
                        className="h-9 w-9 text-destructive hover:bg-destructive/10"
                        aria-label="Remove item"
                      >
                        <Trash2 className="h-4 w-4" />
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Live Preview Card */}
      <Card className="glass-card overflow-hidden w-full">
        <CardHeader className="py-3 px-4 border-b">
          <CardTitle className="text-sm font-semibold flex items-center justify-between gap-2">
            <span>Summary Preview</span>
            {previewLoading && (
              <span className="text-xs font-normal text-muted-foreground flex items-center gap-1.5">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                Calculating...
              </span>
            )}
          </CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          {previewError ? (
            <div className="p-4">
              <div className="p-3 rounded-lg bg-destructive/15 border border-destructive/30 text-destructive text-xs flex items-start gap-2">
                <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
                <span>{previewError}</span>
              </div>
            </div>
          ) : !preview ? (
            <div className="p-6 text-center text-xs text-muted-foreground">
              Enter quantity, remainder product, and amount (or rate) to see the preview.
            </div>
          ) : preview.needs_clarification ? (
            <div className="p-4 space-y-2">
              <div className="p-3 rounded-lg bg-amber-500/10 border border-amber-500/30 text-amber-700 dark:text-amber-300 text-xs flex items-start gap-2">
                <Info className="h-4 w-4 shrink-0 mt-0.5" />
                <span>{preview.message}</span>
              </div>
            </div>
          ) : preview.already_up_to_date ? (
            <div className="p-4 space-y-3">
              <div className="p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-emerald-700 dark:text-emerald-300 text-xs flex items-start gap-2">
                <CheckCircle2 className="h-4 w-4 shrink-0 mt-0.5" />
                <span>{preview.message}</span>
              </div>
            </div>
          ) : (
            <>
              {/* Desktop Table */}
              <div className="hidden sm:block overflow-x-auto w-full">
                <table className="w-full text-left text-xs">
                  <thead className="bg-muted/50 border-b font-semibold text-muted-foreground uppercase text-[11px] tracking-wider">
                    <tr>
                      <th className="px-3.5 py-2.5">Product</th>
                      <th className="px-3.5 py-2.5 text-right">Day Total</th>
                      <th className="px-3.5 py-2.5 text-right">Entered (-)</th>
                      <th className="px-3.5 py-2.5 text-right">To Add (+)</th>
                      <th className="px-3.5 py-2.5 text-right">Rate</th>
                      <th className="px-3.5 py-2.5 text-right">Amount</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {preview.target_day_totals.map((target) => {
                      const prev = subtractExistingToday ? existingMap.get(target.product_id) : undefined;
                      const delta = deltaMap.get(target.product_id);
                      return (
                        <tr key={target.product_id} className="hover:bg-accent/30">
                          <td className="px-3.5 py-3 font-semibold text-foreground">{target.product_name}</td>
                          <td className="px-3.5 py-3 text-right">
                            <div>{target.quantity}</div>
                            <div className="text-[10px] text-muted-foreground">{formatCurrency(target.total_price)}</div>
                          </td>
                          <td className="px-3.5 py-3 text-right text-muted-foreground">
                            <div>{prev ? prev.quantity : 0}</div>
                            <div className="text-[10px]">{formatCurrency(prev ? prev.total_price : 0)}</div>
                          </td>
                          <td className="px-3.5 py-3 text-right font-bold text-emerald-600 dark:text-emerald-400">
                            {delta ? `${delta.quantity} ${delta.unit}` : "0"}
                          </td>
                          <td className="px-3.5 py-3 text-right">
                            {delta ? formatCurrency(delta.computed_unit_price) : "—"}
                          </td>
                          <td className="px-3.5 py-3 text-right font-bold text-foreground">
                            {delta ? formatCurrency(delta.total_price) : formatCurrency(0)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {/* Mobile Card View */}
              <div className="sm:hidden divide-y divide-border">
                {preview.target_day_totals.map((target) => {
                  const prev = subtractExistingToday ? existingMap.get(target.product_id) : undefined;
                  const delta = deltaMap.get(target.product_id);
                  return (
                    <div key={`m-${target.product_id}`} className="p-3 space-y-1.5 text-xs">
                      <div className="flex justify-between font-bold text-foreground">
                        <span>{target.product_name}</span>
                        <span className="text-emerald-600 dark:text-emerald-400">
                          {delta ? `+${delta.quantity} ${delta.unit}` : "0"}
                        </span>
                      </div>
                      <div className="flex justify-between text-[11px] text-muted-foreground">
                        <span>Target: {target.quantity} ({formatCurrency(target.total_price)})</span>
                        <span>Entered: {prev ? prev.quantity : 0} ({formatCurrency(prev ? prev.total_price : 0)})</span>
                      </div>
                      <div className="flex justify-between text-[11px] font-semibold">
                        <span>Rate: {delta ? formatCurrency(delta.computed_unit_price) : "—"}</span>
                        <span>New Total: {delta ? formatCurrency(delta.total_price) : formatCurrency(0)}</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
