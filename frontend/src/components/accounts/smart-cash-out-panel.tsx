"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  Banknote,
  Calendar,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Loader2,
  Search,
  Sparkles,
  Trash2,
  UserCheck,
} from "lucide-react";
import { cashOutService } from "@/services/api";
import { useSettingsStore } from "@/store/settings";
import {
  SmartCashOutCustomerRow,
  SmartCashOutItemInput,
  SmartCashOutReasonStyle,
} from "@/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";
import { businessDateToISO } from "@/utils/business-date";
import { formatCurrency } from "@/utils/formatters";
import { sanitizeNumericInput } from "@/utils/numeric-sanitizer";

interface StagedSmartItem {
  key: string;
  source_type: "customer_collection" | "cash_sale";
  customer_id?: string;
  label: string;
  amountStr: string;
  reason: string;
  reasonEditedManually: boolean;
}

interface SmartCashOutPanelProps {
  date: string;
  onDateChange: (nextDate: string) => void;
}

function formatAmountText(amountStr: string): string {
  const num = parseFloat(amountStr);
  if (!Number.isFinite(num) || num <= 0) return "";
  const rounded = Math.round(num * 100) / 100;
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(2);
}

function buildSmartReason(
  sourceType: "customer_collection" | "cash_sale",
  label: string,
  amountStr: string,
  style: SmartCashOutReasonStyle
): string {
  const amtText = formatAmountText(amountStr);
  if (sourceType === "cash_sale") {
    if (style === "with_amount" && amtText) {
      return `নগদ বিক্রি এর ${amtText} টাকা জমা`;
    }
    return "নগদ বিক্রি এর টাকা জমা";
  }
  if (style === "short" || !amtText) {
    return `${label} এর টাকা জমা`;
  }
  return `${label} এর ${amtText} টাকা জমা`;
}

export function SmartCashOutPanel({ date, onDateChange }: SmartCashOutPanelProps) {
  const { settings } = useSettingsStore();
  const currencySymbol = settings.currency?.symbol || "৳";
  const queryClient = useQueryClient();

  const [searchQuery, setSearchQuery] = useState("");
  const [reasonStyle, setReasonStyle] = useState<SmartCashOutReasonStyle>("with_amount");
  const [stagedItems, setStagedItems] = useState<StagedSmartItem[]>([]);
  const [showDoneList, setShowDoneList] = useState(true);

  const { data: statusRes, isLoading, isFetching, error: statusError } = useQuery({
    queryKey: ["smart-cash-out-status", date],
    queryFn: () => cashOutService.getSmartCashOutStatus({ date }),
  });

  const statusData = statusRes?.data;
  const stagedKeys = useMemo(() => new Set(stagedItems.map((it) => it.key)), [stagedItems]);

  const filterRow = (row: SmartCashOutCustomerRow) => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return true;
    return (
      row.customer_name.toLowerCase().includes(q) ||
      (row.physical_page_number || "").toLowerCase().includes(q)
    );
  };

  const pendingRows = useMemo(() => {
    if (!statusData) return [];
    return [...statusData.not_cashed_out, ...statusData.partially_cashed_out].filter(filterRow);
  }, [statusData, searchQuery]);

  const doneRows = useMemo(() => {
    if (!statusData) return [];
    return statusData.cashed_out.filter(filterRow);
  }, [statusData, searchQuery]);

  const handleReasonStyleChange = (nextStyle: SmartCashOutReasonStyle) => {
    setReasonStyle(nextStyle);
    setStagedItems((prev) =>
      prev.map((item) =>
        item.reasonEditedManually
          ? item
          : {
              ...item,
              reason: buildSmartReason(item.source_type, item.label, item.amountStr, nextStyle),
            }
      )
    );
  };

  const toggleCustomerRow = (row: SmartCashOutCustomerRow) => {
    const key = `customer:${row.customer_id}`;
    if (stagedKeys.has(key)) {
      setStagedItems((prev) => prev.filter((it) => it.key !== key));
      return;
    }
    const defaultAmt = row.cash_pending_amount > 0 ? row.cash_pending_amount : row.pending_amount;
    const amountStr = defaultAmt > 0 ? formatAmountText(String(defaultAmt)) : "";
    setStagedItems((prev) => [
      ...prev,
      {
        key,
        source_type: "customer_collection",
        customer_id: row.customer_id,
        label: row.customer_name,
        amountStr,
        reason: buildSmartReason("customer_collection", row.customer_name, amountStr, reasonStyle),
        reasonEditedManually: false,
      },
    ]);
  };

  const toggleCashSaleRow = () => {
    const key = "cash_sale";
    if (stagedKeys.has(key)) {
      setStagedItems((prev) => prev.filter((it) => it.key !== key));
      return;
    }
    const pendingCashSale = statusData?.cash_sale_summary?.pending_amount || 0;
    const amountStr = pendingCashSale > 0 ? formatAmountText(String(pendingCashSale)) : "";
    setStagedItems((prev) => [
      ...prev,
      {
        key,
        source_type: "cash_sale",
        label: "নগদ বিক্রি",
        amountStr,
        reason: buildSmartReason("cash_sale", "নগদ বিক্রি", amountStr, reasonStyle),
        reasonEditedManually: false,
      },
    ]);
  };

  const handleSelectAllPending = () => {
    const nextItems: StagedSmartItem[] = [];
    const existingMap = new Map(stagedItems.map((it) => [it.key, it]));
    for (const row of pendingRows) {
      const key = `customer:${row.customer_id}`;
      const existing = existingMap.get(key);
      if (existing) {
        nextItems.push(existing);
        continue;
      }
      const defaultAmt = row.cash_pending_amount > 0 ? row.cash_pending_amount : row.pending_amount;
      if (defaultAmt <= 0) continue;
      const amountStr = formatAmountText(String(defaultAmt));
      nextItems.push({
        key,
        source_type: "customer_collection",
        customer_id: row.customer_id,
        label: row.customer_name,
        amountStr,
        reason: buildSmartReason("customer_collection", row.customer_name, amountStr, reasonStyle),
        reasonEditedManually: false,
      });
    }
    // Preserve cash_sale if user already selected it
    const csExisting = existingMap.get("cash_sale");
    if (csExisting) nextItems.push(csExisting);
    setStagedItems(nextItems);
  };

  const updateStagedAmount = (key: string, rawVal: string) => {
    const sanitized = sanitizeNumericInput(rawVal, false);
    setStagedItems((prev) =>
      prev.map((item) => {
        if (item.key !== key) return item;
        return {
          ...item,
          amountStr: sanitized,
          reason: item.reasonEditedManually
            ? item.reason
            : buildSmartReason(item.source_type, item.label, sanitized, reasonStyle),
        };
      })
    );
  };

  const updateStagedReason = (key: string, val: string) => {
    setStagedItems((prev) =>
      prev.map((item) =>
        item.key === key ? { ...item, reason: val, reasonEditedManually: true } : item
      )
    );
  };

  const applyPresetReasonToRow = (key: string, style: SmartCashOutReasonStyle) => {
    setStagedItems((prev) =>
      prev.map((item) =>
        item.key === key
          ? {
              ...item,
              reason: buildSmartReason(item.source_type, item.label, item.amountStr, style),
              reasonEditedManually: false,
            }
          : item
      )
    );
  };

  const smartMutation = useMutation({
    mutationFn: (items: SmartCashOutItemInput[]) =>
      cashOutService.createSmartCashOut({
        date,
        cash_out_date: businessDateToISO(date),
        reason_style: reasonStyle,
        items,
      }),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["smart-cash-out-status"] });
      queryClient.invalidateQueries({ queryKey: ["cash-book"] });
      queryClient.invalidateQueries({ queryKey: ["cash-outs-manage"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      queryClient.invalidateQueries({ queryKey: ["cash-out-report"] });

      const count = res?.data?.created_count || 0;
      const voucherNos = (res?.data?.items || []).map((i) => i.cash_out.cash_out_no).join(", ");
      toast.success(
        count > 1
          ? `Recorded ${count} cash-out vouchers (${voucherNos})`
          : `Cash Out ${voucherNos} recorded successfully!`
      );
      setStagedItems([]);
    },
    onError: (err: any) => {
      const msg = err?.message || "Failed to save smart cash out.";
      toast.error(msg);
    },
  });

  const handleSaveSelected = () => {
    if (stagedItems.length === 0) return;

    const payloadItems: SmartCashOutItemInput[] = [];
    for (const item of stagedItems) {
      const num = parseFloat(item.amountStr);
      if (!Number.isFinite(num) || num <= 0) {
        toast.error(`Enter a valid amount (> 0) for '${item.label}'.`);
        return;
      }
      if (!item.reason.trim()) {
        toast.error(`Enter a reason for '${item.label}'.`);
        return;
      }
      payloadItems.push({
        source_type: item.source_type,
        customer_id: item.customer_id || undefined,
        amount: num,
        reason: item.reason.trim(),
      });
    }
    smartMutation.mutate(payloadItems);
  };

  const stagedTotal = stagedItems.reduce((acc, it) => {
    const n = parseFloat(it.amountStr);
    return acc + (Number.isFinite(n) && n > 0 ? n : 0);
  }, 0);

  return (
    <div className="space-y-4">
      {/* Controls & Daily Summary */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div className="space-y-1">
          <Label htmlFor="smart-co-date" className="text-xs font-semibold flex items-center gap-1.5">
            <Calendar className="h-3.5 w-3.5 text-muted-foreground" />
            <span>Date</span>
          </Label>
          <Input
            id="smart-co-date"
            type="date"
            value={date}
            onChange={(e) => {
              onDateChange(e.target.value);
              setStagedItems([]);
            }}
            className="h-9 text-xs"
          />
        </div>

        <div className="space-y-1">
          <Label htmlFor="smart-co-search" className="text-xs font-semibold flex items-center gap-1.5">
            <Search className="h-3.5 w-3.5 text-muted-foreground" />
            <span>Search Customer / Page #</span>
          </Label>
          <Input
            id="smart-co-search"
            type="text"
            placeholder="Filter by name or page #..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="h-9 text-xs"
          />
        </div>
      </div>

      {/* Reason Style Switch & Summary Pills */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
          <Badge variant="outline" className="font-semibold">
            Collected: {formatCurrency(statusData?.summary.total_collected || 0)}
          </Badge>
          <Badge variant="outline" className="font-semibold text-emerald-600 dark:text-emerald-400">
            Cashed Out: {formatCurrency(statusData?.summary.total_cashed_out_from_collections || 0)}
          </Badge>
          <Badge variant="outline" className="font-semibold text-amber-600 dark:text-amber-400">
            Pending: {formatCurrency(statusData?.summary.total_pending_cash_out || 0)}
          </Badge>
        </div>

        <div className="inline-flex rounded-md border bg-muted/40 p-0.5 text-[11px]">
          <button
            type="button"
            onClick={() => handleReasonStyleChange("with_amount")}
            className={cn(
              "px-2 py-1 rounded font-medium transition-colors cursor-pointer",
              reasonStyle === "with_amount"
                ? "bg-background text-foreground shadow-sm"
                : "text-muted-foreground hover:text-foreground"
            )}
          >
            Name + Amount
          </button>
          <button
            type="button"
            onClick={() => handleReasonStyleChange("short")}
            className={cn(
              "px-2 py-1 rounded font-medium transition-colors cursor-pointer",
              reasonStyle === "short"
                ? "bg-background text-foreground shadow-sm"
                : "text-muted-foreground hover:text-foreground"
            )}
          >
            Short Reason
          </button>
        </div>
      </div>

      {isLoading ? (
        <div className="py-8 text-center text-xs text-muted-foreground flex items-center justify-center gap-2">
          <Loader2 className="h-4 w-4 animate-spin" />
          Loading today&apos;s collections and cash-outs...
        </div>
      ) : statusError ? (
        <div className="p-3 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive text-xs">
          {(statusError as Error).message || "Failed to load smart cash out status."}
        </div>
      ) : (
        <>
          {/* Today's Cash Sale Quick Handover Card */}
          {statusData && (
            <div
              onClick={toggleCashSaleRow}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  toggleCashSaleRow();
                }
              }}
              className={cn(
                "p-3 rounded-xl border transition-colors cursor-pointer flex items-center justify-between gap-3 text-xs",
                stagedKeys.has("cash_sale")
                  ? "border-emerald-500/50 bg-emerald-500/10"
                  : "border-border bg-muted/20 hover:bg-accent/40"
              )}
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <div
                  className={cn(
                    "h-4 w-4 rounded border flex items-center justify-center shrink-0",
                    stagedKeys.has("cash_sale")
                      ? "bg-emerald-600 border-emerald-600 text-white"
                      : "border-muted-foreground/40 bg-background"
                  )}
                >
                  {stagedKeys.has("cash_sale") && <Check className="h-3 w-3" />}
                </div>
                <div className="min-w-0">
                  <div className="font-semibold text-foreground flex items-center gap-1.5">
                    <Banknote className="h-3.5 w-3.5 text-emerald-600 shrink-0" />
                    <span>আজকের নগদ বিক্রি (Cash Sales)</span>
                  </div>
                  <div className="text-[11px] text-muted-foreground mt-0.5">
                    Sales: {formatCurrency(statusData.cash_sale_summary.total_cash_sales)} · Out:{" "}
                    {formatCurrency(statusData.cash_sale_summary.cashed_out_amount)}
                  </div>
                </div>
              </div>
              <div className="text-right shrink-0">
                <div className="font-bold text-foreground">
                  {formatCurrency(statusData.cash_sale_summary.pending_amount)}
                </div>
                <div className="text-[10px] text-muted-foreground">Pending</div>
              </div>
            </div>
          )}

          {/* Pending Customer Collections List */}
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <div className="text-xs font-semibold text-foreground flex items-center gap-1.5">
                <Sparkles className="h-3.5 w-3.5 text-primary" />
                <span>Pending Collections ({pendingRows.length})</span>
                {isFetching && <Loader2 className="h-3 w-3 animate-spin text-muted-foreground" />}
              </div>
              <div className="flex items-center gap-1.5">
                {pendingRows.length > 0 && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={handleSelectAllPending}
                    className="h-7 px-2.5 text-[11px]"
                  >
                    Select All Pending
                  </Button>
                )}
                {stagedItems.length > 0 && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => setStagedItems([])}
                    className="h-7 px-2 text-[11px] text-muted-foreground"
                  >
                    Clear
                  </Button>
                )}
              </div>
            </div>

            {pendingRows.length === 0 ? (
              <div className="p-4 rounded-xl border border-dashed text-center text-xs text-muted-foreground">
                No pending customer collections on {date}.
              </div>
            ) : (
              <div className="space-y-2 max-h-64 overflow-y-auto pr-0.5">
                {pendingRows.map((row) => {
                  const key = `customer:${row.customer_id}`;
                  const selected = stagedKeys.has(key);
                  const isPartial = row.cashed_out_amount > 0;
                  return (
                    <div
                      key={row.customer_id}
                      onClick={() => toggleCustomerRow(row)}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          toggleCustomerRow(row);
                        }
                      }}
                      className={cn(
                        "p-3 rounded-xl border transition-colors cursor-pointer flex items-center justify-between gap-3 text-xs",
                        selected
                          ? "border-primary bg-primary/10"
                          : "border-border bg-background/50 hover:bg-accent/40"
                      )}
                    >
                      <div className="flex items-start gap-2.5 min-w-0">
                        <div
                          className={cn(
                            "mt-0.5 h-4 w-4 rounded border flex items-center justify-center shrink-0",
                            selected
                              ? "bg-primary border-primary text-primary-foreground"
                              : "border-muted-foreground/40 bg-background"
                          )}
                        >
                          {selected && <Check className="h-3 w-3" />}
                        </div>
                        <div className="min-w-0">
                          <div className="font-semibold text-foreground flex flex-wrap items-center gap-1.5">
                            <span className="truncate">{row.customer_name}</span>
                            {row.physical_page_number && (
                              <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                                Page {row.physical_page_number}
                              </Badge>
                            )}
                            {isPartial && (
                              <Badge variant="warning" className="text-[10px] px-1.5 py-0">
                                Partial
                              </Badge>
                            )}
                          </div>
                          <div className="text-[11px] text-muted-foreground mt-0.5">
                            Collected: {formatCurrency(row.collected_amount)}
                            {row.cashed_out_amount > 0 && ` · Out: ${formatCurrency(row.cashed_out_amount)}`}
                            {row.non_cash_collected > 0 && ` · Non-Cash: ${formatCurrency(row.non_cash_collected)}`}
                          </div>
                        </div>
                      </div>

                      <div className="text-right shrink-0">
                        <div className="font-bold text-amber-600 dark:text-amber-400">
                          {formatCurrency(
                            row.cash_pending_amount > 0 ? row.cash_pending_amount : row.pending_amount
                          )}
                        </div>
                        <div className="text-[10px] text-muted-foreground">Pending</div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Staged / Selected Handover Entries (1 or Batch) */}
          {stagedItems.length > 0 && (
            <Card className="border-primary/30 bg-primary/5">
              <CardHeader className="py-2.5 px-3.5 border-b">
                <div className="flex items-center justify-between gap-2">
                  <CardTitle className="text-xs font-bold flex items-center gap-1.5">
                    <UserCheck className="h-3.5 w-3.5 text-primary" />
                    <span>Selected for Cash Out ({stagedItems.length})</span>
                  </CardTitle>
                  <span className="text-xs font-bold text-primary">
                    Total: {formatCurrency(stagedTotal)}
                  </span>
                </div>
              </CardHeader>
              <CardContent className="p-3 space-y-3">
                {stagedItems.map((item) => (
                  <div
                    key={item.key}
                    className="p-2.5 rounded-lg border bg-background space-y-2 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-foreground truncate">{item.label}</span>
                      <div className="flex items-center gap-1.5 shrink-0">
                        {item.source_type === "customer_collection" && (
                          <>
                            <button
                              type="button"
                              onClick={() => applyPresetReasonToRow(item.key, "with_amount")}
                              className="text-[10px] px-1.5 py-0.5 rounded border bg-muted/40 hover:bg-accent cursor-pointer"
                            >
                              +Amount
                            </button>
                            <button
                              type="button"
                              onClick={() => applyPresetReasonToRow(item.key, "short")}
                              className="text-[10px] px-1.5 py-0.5 rounded border bg-muted/40 hover:bg-accent cursor-pointer"
                            >
                              Short
                            </button>
                          </>
                        )}
                        <button
                          type="button"
                          onClick={() =>
                            setStagedItems((prev) => prev.filter((it) => it.key !== item.key))
                          }
                          className="text-destructive hover:bg-destructive/10 p-1 rounded cursor-pointer"
                          aria-label={`Remove ${item.label}`}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-12 gap-2">
                      <div className="sm:col-span-4 space-y-1">
                        <Label className="text-[10px] uppercase text-muted-foreground">
                          Amount ({currencySymbol})
                        </Label>
                        <Input
                          type="text"
                          inputMode="decimal"
                          value={item.amountStr}
                          onChange={(e) => updateStagedAmount(item.key, e.target.value)}
                          placeholder="0.00"
                          className="h-8 text-xs font-bold"
                        />
                      </div>
                      <div className="sm:col-span-8 space-y-1">
                        <Label className="text-[10px] uppercase text-muted-foreground">
                          Reason
                        </Label>
                        <Input
                          type="text"
                          value={item.reason}
                          onChange={(e) => updateStagedReason(item.key, e.target.value)}
                          className="h-8 text-xs"
                        />
                      </div>
                    </div>
                  </div>
                ))}

                <Button
                  type="button"
                  disabled={smartMutation.isPending}
                  onClick={handleSaveSelected}
                  className="w-full h-10 text-xs font-bold gap-2"
                >
                  {smartMutation.isPending ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin" />
                      <span>Saving Cash Out...</span>
                    </>
                  ) : (
                    <>
                      <CheckCircle2 className="h-4 w-4" />
                      <span>
                        {stagedItems.length === 1
                          ? `Save Cash Out (${formatCurrency(stagedTotal)})`
                          : `Save ${stagedItems.length} Cash Outs (${formatCurrency(stagedTotal)})`}
                      </span>
                    </>
                  )}
                </Button>
              </CardContent>
            </Card>
          )}

          {/* Already Cashed Out List */}
          {doneRows.length > 0 && (
            <div className="pt-1">
              <button
                type="button"
                onClick={() => setShowDoneList((prev) => !prev)}
                className="w-full flex items-center justify-between text-xs font-semibold text-emerald-600 dark:text-emerald-400 py-1 cursor-pointer"
              >
                <span className="flex items-center gap-1.5">
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  <span>Already Cashed Out ({doneRows.length})</span>
                </span>
                {showDoneList ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
              </button>

              {showDoneList && (
                <div className="space-y-1.5 mt-1.5">
                  {doneRows.map((row) => (
                    <div
                      key={row.customer_id}
                      className="px-3 py-2 rounded-lg border border-emerald-500/20 bg-emerald-500/5 flex items-center justify-between gap-2 text-xs"
                    >
                      <div className="min-w-0">
                        <span className="font-medium text-foreground">{row.customer_name}</span>
                        {row.cash_outs.length > 0 && (
                          <span className="text-[11px] text-muted-foreground ml-2">
                            ({row.cash_outs.map((c) => c.cash_out_no).join(", ")})
                          </span>
                        )}
                      </div>
                      <span className="font-semibold text-emerald-600 dark:text-emerald-400 shrink-0">
                        {formatCurrency(row.cashed_out_amount)}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
