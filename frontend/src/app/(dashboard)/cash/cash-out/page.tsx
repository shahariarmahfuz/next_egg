"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  ArrowUpRight,
  Calendar,
  DollarSign,
  FileText,
  Loader2,
  BookOpen,
  CheckCircle2,
} from "lucide-react";

import { PageHeader } from "@/components/common/page-header";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { HasPermission, useAuth } from "@/providers/auth-provider";
import { useSettingsStore } from "@/store/settings";
import { cashOutService } from "@/services/api";
import { SmartCashOutPanel } from "@/components/accounts/smart-cash-out-panel";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import { sanitizeNumericInput } from "@/utils/numeric-sanitizer";
import { getTodayDateStr, businessDateToISO } from "@/utils/business-date";

// Quick suggestion chips for common withdrawal reasons
const QUICK_REASONS = [
  "Owner Withdrawal",
  "Personal Cash Withdrawal",
  "Cash Transfer",
  "Proprietor Drawings",
  "Emergency Cash Out",
];

export default function CashOutPage() {
  const { hasPermission } = useAuth();
  const { settings } = useSettingsStore();
  const queryClient = useQueryClient();

  const canUseSmartCashOut = hasPermission("cash_out.smart");
  const canUseStandardCashOut = hasPermission("accounts.cash_book.view");

  // Helper to get today's date in YYYY-MM-DD
  const getTodayISO = () => getTodayDateStr();

  const [date, setDate] = useState<string>(getTodayISO());
  const [smartToggleOn, setSmartToggleOn] = useState<boolean>(false);
  const [amount, setAmount] = useState<string>("");
  const [reason, setReason] = useState<string>("");
  const [note, setNote] = useState<string>("");
  const [errorMsg, setErrorMsg] = useState<string>("");

  const isSmartActive = canUseSmartCashOut && (smartToggleOn || !canUseStandardCashOut);

  // Create Cash Out mutation
  const createMutation = useMutation({
    mutationFn: (payload: { amount: number; cash_out_date: string; reason: string; notes?: string }) =>
      cashOutService.createCashOut(payload),
    onSuccess: (res) => {
      // Invalidate queries so Cash Book, Manage page, Smart Cash Out, and summary update immediately
      queryClient.invalidateQueries({ queryKey: ["cash-book"] });
      queryClient.invalidateQueries({ queryKey: ["cash-outs-manage"] });
      queryClient.invalidateQueries({ queryKey: ["smart-cash-out-status"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      queryClient.invalidateQueries({ queryKey: ["cash-out-report"] });

      const voucherNo = res.data.cash_out_no;
      toast.success(`Cash Out voucher ${voucherNo} recorded successfully!`);

      // Reset form fields while staying on the page (do NOT redirect)
      setAmount("");
      setReason("");
      setNote("");
      setErrorMsg("");
    },
    onError: (err: any) => {
      const msg = err?.response?.data?.message || err?.message || "Failed to record cash out transaction.";
      setErrorMsg(msg);
      toast.error(msg);
    },
  });

  const handleAmountChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    // Normalize Bengali digits and ensure positive numeric input
    const sanitized = sanitizeNumericInput(e.target.value, false);
    setAmount(sanitized);
    if (errorMsg) setErrorMsg("");
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg("");

    const numAmount = parseFloat(amount);
    if (isNaN(numAmount) || numAmount <= 0) {
      const err = "Amount must be greater than 0.";
      setErrorMsg(err);
      toast.error(err);
      return;
    }

    if (!reason.trim()) {
      const err = "Please specify a reason or description for the cash out.";
      setErrorMsg(err);
      toast.error(err);
      return;
    }

    // Prepare ISO datetime for the selected date
    const isoDateTime = businessDateToISO(date);

    createMutation.mutate({
      amount: numAmount,
      cash_out_date: isoDateTime,
      reason: reason.trim(),
      notes: note.trim() || undefined,
    });
  };

  return (
    <HasPermission
      code={["accounts.cash_book.view", "cash_out.smart"]}
      fallback={
        <div className="p-8 text-center text-destructive font-medium">
          Access Denied: You do not have permission to access the Cash Out module.
        </div>
      }
    >
      <div className="space-y-6 max-w-2xl mx-auto">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <PageHeader
            title="Cash Out"
            description="Record physical cash withdrawals that are not expenses (e.g. Owner/Personal withdrawal, cash transfers)."
          />

          <div className="flex items-center gap-2">
            {hasPermission(["cash_out.view", "accounts.cash_out.view"]) && (
              <Button asChild variant="outline" size="sm" className="h-9 gap-1.5 text-xs shadow-sm">
                <Link href="/cash/cash-out/manage">
                  <ArrowUpRight className="h-3.5 w-3.5 text-primary" />
                  <span>Cash Out Manage</span>
                </Link>
              </Button>
            )}
            {canUseStandardCashOut && (
              <Button asChild variant="outline" size="sm" className="h-9 gap-1.5 text-xs shadow-sm">
                <Link href="/cash/cash-book">
                  <BookOpen className="h-3.5 w-3.5 text-primary" />
                  <span>View Cash Book</span>
                </Link>
              </Button>
            )}
          </div>
        </div>

        {/* Cash Out Entry Form */}
        <Card className="glass-card shadow-sm">
          <CardHeader className="pb-4 border-b">
            <div className="flex items-center justify-between gap-2">
              <CardTitle className="text-sm font-bold flex items-center gap-2">
                <ArrowUpRight className="h-4 w-4 text-purple-600 dark:text-purple-400" />
                <span>Record Cash Out</span>
              </CardTitle>

              {canUseSmartCashOut && canUseStandardCashOut ? (
                <button
                  type="button"
                  role="switch"
                  aria-checked={isSmartActive}
                  aria-label="Toggle Smart Cash Out"
                  onClick={() => {
                    setSmartToggleOn((prev) => !prev);
                    setErrorMsg("");
                  }}
                  className={cn(
                    "inline-flex items-center gap-2 rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer shrink-0",
                    isSmartActive
                      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                      : "border-border bg-muted/40 text-muted-foreground hover:bg-muted/70 hover:text-foreground"
                  )}
                >
                  <span>Smart Cash Out</span>
                  <span
                    className={cn(
                      "relative inline-flex h-4 w-7 shrink-0 items-center rounded-full transition-colors",
                      isSmartActive ? "bg-emerald-600" : "bg-muted-foreground/30"
                    )}
                  >
                    <span
                      className={cn(
                        "inline-block h-3 w-3 rounded-full bg-white shadow-sm transition-transform",
                        isSmartActive ? "translate-x-3.5" : "translate-x-0.5"
                      )}
                    />
                  </span>
                </button>
              ) : canUseSmartCashOut ? (
                <Badge variant="outline" className="text-[10px] border-emerald-500/40 text-emerald-600 dark:text-emerald-400">
                  Smart Cash Out
                </Badge>
              ) : null}
            </div>
            <CardDescription className="text-xs">
              {isSmartActive
                ? "Select pending daily collections or cash sales to auto-fill amounts and Bengali handover reasons."
                : "Reduces daily Cash Book balance without affecting Expenses or Profit."}
            </CardDescription>
          </CardHeader>

          <CardContent className="pt-5">
            {isSmartActive ? (
              <SmartCashOutPanel date={date} onDateChange={setDate} />
            ) : (
            <form onSubmit={handleSubmit} className="space-y-4">
              {errorMsg && (
                <div className="p-3 bg-destructive/10 border border-destructive/20 text-destructive text-xs rounded-lg font-medium">
                  {errorMsg}
                </div>
              )}

              {/* 1. Date */}
              <div className="space-y-1.5">
                <Label htmlFor="cash-out-date" className="text-xs font-semibold flex items-center gap-1.5">
                  <Calendar className="h-3.5 w-3.5 text-muted-foreground" />
                  <span>Date</span>
                  <span className="text-destructive">*</span>
                </Label>
                <Input
                  id="cash-out-date"
                  type="date"
                  value={date}
                  onChange={(e) => setDate(e.target.value)}
                  required
                  className="h-9 text-xs"
                />
              </div>

              {/* 2. Amount */}
              <div className="space-y-1.5">
                <Label htmlFor="cash-out-amount" className="text-xs font-semibold flex items-center gap-1.5">
                  <DollarSign className="h-3.5 w-3.5 text-muted-foreground" />
                  <span>Amount ({settings.currency?.symbol || "৳"})</span>
                  <span className="text-destructive">*</span>
                </Label>
                <Input
                  id="cash-out-amount"
                  type="text"
                  inputMode="decimal"
                  placeholder="0.00"
                  value={amount}
                  onChange={handleAmountChange}
                  required
                  className="h-10 text-sm font-semibold tracking-wide"
                />
                <span className="text-[11px] text-muted-foreground">
                  Accepts English and Bengali digits. Decimals supported.
                </span>
              </div>

              {/* 3. Reason / Description */}
              <div className="space-y-1.5">
                <Label htmlFor="cash-out-reason" className="text-xs font-semibold flex items-center gap-1.5">
                  <FileText className="h-3.5 w-3.5 text-muted-foreground" />
                  <span>Reason / Description</span>
                  <span className="text-destructive">*</span>
                </Label>
                <Input
                  id="cash-out-reason"
                  type="text"
                  placeholder="e.g. Owner Withdrawal"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  required
                  className="h-9 text-xs"
                />

                {/* Suggestion Chips */}
                <div className="pt-1 flex flex-wrap gap-1.5">
                  {QUICK_REASONS.map((r) => (
                    <button
                      key={r}
                      type="button"
                      onClick={() => setReason(r)}
                      className="text-[10.5px] px-2 py-0.5 rounded-full border border-border bg-muted/40 hover:bg-accent text-muted-foreground hover:text-foreground transition-colors"
                    >
                      {r}
                    </button>
                  ))}
                </div>
              </div>

              {/* 4. Note (Optional) */}
              <div className="space-y-1.5">
                <Label htmlFor="cash-out-note" className="text-xs font-medium text-muted-foreground">
                  Note (Optional)
                </Label>
                <Textarea
                  id="cash-out-note"
                  rows={2}
                  placeholder="Additional context or remarks..."
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  className="text-xs resize-none"
                />
              </div>

              {/* 5. Save Button */}
              <Button
                type="submit"
                disabled={createMutation.isPending}
                className="w-full h-10 gap-2 text-xs font-semibold shadow-sm mt-2"
              >
                {createMutation.isPending ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    <span>Saving Cash Out...</span>
                  </>
                ) : (
                  <>
                    <CheckCircle2 className="h-4 w-4" />
                    <span>Save Cash Out</span>
                  </>
                )}
              </Button>
            </form>
            )}
          </CardContent>
        </Card>
      </div>
    </HasPermission>
  );
}
