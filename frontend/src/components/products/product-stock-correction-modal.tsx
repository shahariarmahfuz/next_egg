import { useState, useEffect } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { productService } from "@/services/api";
import { ProductItem } from "@/types";
import { useAuth } from "@/providers/auth-provider";
import { formatNumber } from "@/utils/formatters";
import { cn } from "@/lib/utils";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { toast } from "sonner";

interface ProductStockCorrectionModalProps {
  product: ProductItem | null;
  isOpen: boolean;
  onClose: () => void;
}

export function ProductStockCorrectionModal({
  product,
  isOpen,
  onClose,
}: ProductStockCorrectionModalProps) {
  const queryClient = useQueryClient();
  const { hasPermission } = useAuth();

  const canTracked = hasPermission("product.stock.adjust");
  const canDirect = hasPermission("product.stock.direct_adjust");

  const [actualStock, setActualStock] = useState<string>("");
  const [adjustmentType, setAdjustmentType] = useState<"tracked" | "direct">(
    canTracked ? "tracked" : "direct"
  );
  const [reason, setReason] = useState<string>("");

  useEffect(() => {
    if (product && isOpen) {
      setActualStock(product.current_stock.toString());
      setReason("");
      setAdjustmentType(canTracked ? "tracked" : "direct");
    }
  }, [product, isOpen, canTracked]);

  const mutation = useMutation({
    mutationFn: (payload: {
      actual_stock: number;
      adjustment_type: "tracked" | "direct";
      reason?: string;
    }) => productService.correctStock(product!.id, payload),
    onSuccess: () => {
      toast.success("Stock updated successfully.");
      queryClient.invalidateQueries({ queryKey: ["products"] });
      queryClient.invalidateQueries({ queryKey: ["dashboardSummary"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      queryClient.invalidateQueries({ queryKey: ["cash-book"] });
      queryClient.invalidateQueries({ queryKey: ["daily-stock-report"] });
      queryClient.invalidateQueries({ queryKey: ["stock-report-products"] });
      onClose();
    },
    onError: (err: unknown) => {
      const e = err as {
        response?: { data?: { error?: { message?: string }; detail?: string } };
        message?: string;
      };
      const msg =
        e?.response?.data?.error?.message ||
        e?.response?.data?.detail ||
        e?.message ||
        "Failed to update stock.";
      toast.error(msg);
    },
  });

  const handleSave = () => {
    if (!product) return;
    const stockValue = parseFloat(actualStock);
    if (isNaN(stockValue) || stockValue < 0) {
      toast.error("Please enter a valid non-negative number.");
      return;
    }
    const effectiveType: "tracked" | "direct" =
      canTracked && canDirect
        ? adjustmentType
        : canDirect
        ? "direct"
        : "tracked";

    mutation.mutate({
      actual_stock: stockValue,
      adjustment_type: effectiveType,
      reason: reason.trim() || undefined,
    });
  };

  if (!product) return null;

  const parsedStock = parseFloat(actualStock);
  const hasValidDiff = !isNaN(parsedStock) && parsedStock >= 0;
  const diff = hasValidDiff ? parsedStock - product.current_stock : 0;

  return (
    <Dialog open={isOpen} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-[460px]">
        <DialogHeader>
          <DialogTitle>Correct Stock</DialogTitle>
          <DialogDescription>
            Directly update the current physical stock for this product without altering previous stock.
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-4">
          <div className="grid grid-cols-4 items-center gap-4">
            <Label className="text-right">Product</Label>
            <div className="col-span-3 font-medium">{product.name}</div>
          </div>

          <div className="grid grid-cols-4 items-center gap-4">
            <Label className="text-right">Current Stock</Label>
            <div className="col-span-3 font-mono font-semibold">
              {formatNumber(product.current_stock)} {product.unit}
            </div>
          </div>

          <div className="grid grid-cols-4 items-center gap-4">
            <Label htmlFor="actualStock" className="text-right">
              Actual Stock
            </Label>
            <div className="col-span-3 space-y-1">
              <Input
                id="actualStock"
                type="number"
                min="0"
                step="any"
                value={actualStock}
                onChange={(e) => setActualStock(e.target.value)}
              />
              {hasValidDiff && Math.abs(diff) > 1e-6 && (
                <div
                  className={cn(
                    "text-xs font-medium",
                    diff > 0
                      ? "text-emerald-600 dark:text-emerald-400"
                      : "text-amber-600 dark:text-amber-400"
                  )}
                >
                  Adjustment: {diff > 0 ? `+${formatNumber(diff)}` : formatNumber(diff)} {product.unit}
                </div>
              )}
            </div>
          </div>

          {canTracked && canDirect && (
            <div className="grid grid-cols-4 items-start gap-4">
              <Label className="text-right pt-2">Mode</Label>
              <div className="col-span-3 grid grid-cols-1 gap-2">
                <button
                  type="button"
                  onClick={() => setAdjustmentType("tracked")}
                  className={cn(
                    "text-left rounded-lg border p-2.5 transition-colors",
                    adjustmentType === "tracked"
                      ? "border-primary bg-primary/5 ring-1 ring-primary"
                      : "border-border hover:bg-muted/50"
                  )}
                >
                  <div className="text-xs font-semibold text-foreground">
                    Normal Adjustment (Show Adjust Row)
                  </div>
                  <div className="text-[11px] text-muted-foreground mt-0.5">
                    Keeps Previous Stock unchanged and shows an Adjust (+/-) line in Cash Book Print &amp; Stock Report.
                  </div>
                </button>

                <button
                  type="button"
                  onClick={() => setAdjustmentType("direct")}
                  className={cn(
                    "text-left rounded-lg border p-2.5 transition-colors",
                    adjustmentType === "direct"
                      ? "border-amber-500 bg-amber-500/5 ring-1 ring-amber-500"
                      : "border-border hover:bg-muted/50"
                  )}
                >
                  <div className="text-xs font-semibold text-foreground">
                    Direct Adjustment (Silent)
                  </div>
                  <div className="text-[11px] text-muted-foreground mt-0.5">
                    Keeps Previous Stock unchanged and updates Closing Stock directly without showing an Adjust row.
                  </div>
                </button>
              </div>
            </div>
          )}

          <div className="grid grid-cols-4 items-center gap-4">
            <Label htmlFor="adjustReason" className="text-right">
              Reason
            </Label>
            <Input
              id="adjustReason"
              type="text"
              placeholder="Optional (e.g. Damaged, Count check)"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              className="col-span-3"
              maxLength={200}
            />
          </div>
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={mutation.isPending}>
            Cancel
          </Button>
          <Button
            onClick={handleSave}
            disabled={mutation.isPending || (!canTracked && !canDirect)}
          >
            {mutation.isPending ? "Saving..." : "Save"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
