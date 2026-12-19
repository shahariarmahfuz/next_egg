"use client";

import { useState } from "react";
import { X, RotateCcw, User, Calendar, ShoppingBag, FileText, Printer, Loader2 } from "lucide-react";
import { ProductReturnItem } from "@/types";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { formatCurrency, formatDate, formatNumber } from "@/utils/formatters";
import { printProductReturnVoucher } from "./product-return-export-utils";

interface ProductReturnViewModalProps {
  productReturn: ProductReturnItem | null;
  isOpen: boolean;
  onClose: () => void;
}

export function ProductReturnViewModal({ productReturn, isOpen, onClose }: ProductReturnViewModalProps) {
  const [isPrinting, setIsPrinting] = useState(false);

  if (!isOpen || !productReturn) return null;

  const grandTotal = Number(productReturn.grand_total || 0);
  const refundReceived = Number(productReturn.refund_received || 0);
  const netDebtReduction = Math.max(0, grandTotal - refundReceived);

  const isFullyRefunded = grandTotal > 0 && refundReceived >= grandTotal;
  const isPartialRefund = refundReceived > 0 && refundReceived < grandTotal;
  const noteText = productReturn.notes || productReturn.note || productReturn.reason;
  const poReference = productReturn.purchase?.purchase_no || productReturn.purchase?.invoice_no;

  const handlePrint = async () => {
    try {
      setIsPrinting(true);
      await printProductReturnVoucher(productReturn);
    } catch (err) {
      console.error("Failed to print product return voucher:", err);
    } finally {
      setIsPrinting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-2 sm:p-4">
      {/* Backdrop */}
      <div
        className="fixed inset-0 bg-background/80 backdrop-blur-sm animate-in fade-in-0"
        onClick={onClose}
      />

      {/* Modal Dialog (Receipt Look) */}
      <div className="relative w-full max-w-lg bg-card border rounded-2xl shadow-2xl z-50 animate-in zoom-in-95 duration-200 flex flex-col max-h-[92vh] overflow-hidden">
        {/* 1. Fixed Header */}
        <div className="flex items-center justify-between p-4 sm:p-5 border-b shrink-0 bg-card">
          <div className="flex items-center space-x-3 min-w-0 flex-1">
            <div className="h-10 w-10 rounded-xl bg-blue-500/10 text-blue-600 dark:text-blue-400 border border-blue-500/20 flex items-center justify-center shrink-0">
              <RotateCcw className="h-5 w-5" />
            </div>
            <div className="min-w-0 flex-1 space-y-1">
              <h2 className="text-base sm:text-lg font-bold text-foreground leading-tight">
                Product Return Details
              </h2>
              <div className="flex items-center gap-2 text-xs text-muted-foreground flex-wrap">
                <span className="font-mono bg-muted/80 border px-2 py-0.5 rounded text-[11px] font-medium text-foreground">
                  #{productReturn.return_no}
                </span>
              </div>
            </div>
          </div>
          <div className="flex items-center gap-2 shrink-0 ml-2">
            {isFullyRefunded ? (
              <Badge className="bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30 text-[11px] font-semibold py-0.5 px-2.5">
                Refunded
              </Badge>
            ) : isPartialRefund ? (
              <Badge className="bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30 text-[11px] font-semibold py-0.5 px-2.5">
                Partial Refund
              </Badge>
            ) : (
              <Badge className="bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/30 text-[11px] font-semibold py-0.5 px-2.5">
                Due Reduced
              </Badge>
            )}
            <Button
              variant="ghost"
              size="icon"
              onClick={onClose}
              className="h-8 w-8 sm:h-9 sm:w-9 rounded-full"
              aria-label="Close"
            >
              <X className="h-4 w-4" />
            </Button>
          </div>
        </div>

        {/* Scrollable Content Area */}
        <div className="p-4 sm:p-5 overflow-y-auto space-y-4 flex-1">
          {/* 2. Combined 2-Column Info Box */}
          <div className="bg-muted/40 dark:bg-muted/20 border rounded-xl p-3 sm:p-3.5 space-y-3 text-xs">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-0.5 min-w-0 pr-2 border-r border-border/60">
                <span className="text-muted-foreground flex items-center gap-1 text-[11px] font-medium">
                  <User className="h-3 w-3 text-primary shrink-0" /> Supplier
                </span>
                <div
                  className="font-semibold text-foreground truncate text-xs sm:text-sm"
                  title={productReturn.supplier?.name || "Walk-in Vendor"}
                >
                  {productReturn.supplier?.name || "Walk-in Vendor"}
                </div>
                {productReturn.supplier?.phone && (
                  <div className="text-[10px] text-muted-foreground truncate">
                    {productReturn.supplier.phone}
                  </div>
                )}
              </div>

              <div className="space-y-0.5 min-w-0 pl-1">
                <span className="text-muted-foreground flex items-center gap-1 text-[11px] font-medium">
                  <Calendar className="h-3 w-3 text-primary shrink-0" /> Return Date
                </span>
                <div className="font-semibold text-foreground text-xs sm:text-sm">
                  {formatDate(productReturn.return_date)}
                </div>
              </div>
            </div>

            <div className="pt-2.5 border-t border-border/60 flex items-center justify-between gap-3">
              <div className="flex items-center gap-1.5 min-w-0">
                <ShoppingBag className="h-3.5 w-3.5 text-primary shrink-0" />
                <span className="text-muted-foreground text-[11px] shrink-0">Purchase Order:</span>
                <span className="font-mono font-semibold text-primary text-xs truncate">
                  {poReference ? `#${poReference}` : "N/A"}
                </span>
              </div>
              <div className="text-[11px] text-muted-foreground truncate shrink-0 max-w-[45%]">
                By:{" "}
                <span className="font-medium text-foreground">
                  {productReturn.user?.full_name || productReturn.user?.username || "System"}
                </span>
              </div>
            </div>
          </div>

          {/* 3. Compact Returned Items List (no horizontal overflow on mobile) */}
          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-semibold text-muted-foreground uppercase tracking-wider text-[11px]">
                Returned Items ({productReturn.items?.length || 0})
              </span>
            </div>

            <div className="border rounded-xl divide-y divide-dashed divide-border/80 bg-card max-h-[230px] sm:max-h-[260px] overflow-y-auto">
              {!productReturn.items || productReturn.items.length === 0 ? (
                <div className="p-4 text-center text-xs text-muted-foreground">
                  No items recorded in this return voucher.
                </div>
              ) : (
                productReturn.items.map((item) => (
                  <div
                    key={item.id}
                    className="p-3 flex items-center justify-between gap-3 hover:bg-muted/20 transition-colors"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="font-semibold text-foreground text-xs sm:text-sm leading-snug break-words">
                        {item.product?.name || "Product"}
                      </div>
                      <div className="text-[11px] text-muted-foreground">
                        <span className="font-medium text-foreground/85">
                          {formatNumber(item.quantity)} {item.product?.unit || "pcs"} × {formatCurrency(item.unit_price)}
                        </span>
                      </div>
                    </div>

                    <div className="text-right shrink-0">
                      <div className="text-sm sm:text-base font-bold text-foreground">
                        {formatCurrency(item.total_price)}
                      </div>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>

          {/* 4. Financial Summary */}
          <div className="p-3.5 sm:p-4 rounded-xl bg-muted/25 border space-y-2.5 text-xs">
            <div className="flex justify-between items-center text-xs sm:text-sm font-semibold text-foreground">
              <span>Total Return Value:</span>
              <span className="text-sm sm:text-base font-bold">{formatCurrency(grandTotal)}</span>
            </div>

            <div className="flex justify-between items-center text-xs text-muted-foreground">
              <span>Cash Refund Received:</span>
              <span className="font-medium text-foreground">{formatCurrency(refundReceived)}</span>
            </div>

            {/* Highlighted Net Due Reduction Box */}
            <div className="p-2.5 rounded-lg border flex justify-between items-center gap-2 text-xs sm:text-sm font-bold bg-blue-500/10 dark:bg-blue-950/40 border-blue-500/30 text-blue-700 dark:text-blue-400">
              <span>Net Due Reduction:</span>
              <span className="text-sm sm:text-base shrink-0">
                {formatCurrency(netDebtReduction)}
              </span>
            </div>
          </div>

          {/* Optional Reason / Notes */}
          {Boolean(noteText) && (
            <div className="p-3 rounded-xl bg-muted/20 border text-xs space-y-1">
              <span className="font-semibold text-foreground flex items-center gap-1.5 text-[11px]">
                <FileText className="h-3 w-3 text-primary shrink-0" /> Return Reason & Note
              </span>
              <p className="text-muted-foreground whitespace-pre-wrap leading-relaxed break-words text-[11px]">
                {noteText}
              </p>
            </div>
          )}
        </div>

        {/* 5. Fixed Sticky Footer */}
        <div className="p-3.5 sm:p-4 border-t bg-muted/15 shrink-0 flex items-center justify-between gap-2">
          <div className="text-[11px] text-muted-foreground truncate">
            Return Created: {formatDate(productReturn.created_at)}
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <Button
              variant="outline"
              size="sm"
              onClick={handlePrint}
              disabled={isPrinting}
              className="gap-1.5 h-8 px-2.5 sm:px-3 text-xs"
            >
              {isPrinting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Printer className="h-3.5 w-3.5 text-muted-foreground" />
              )}
              <span>Print</span>
            </Button>
            <Button
              variant="default"
              size="sm"
              onClick={onClose}
              className="h-8 px-3 text-xs"
            >
              Close
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
