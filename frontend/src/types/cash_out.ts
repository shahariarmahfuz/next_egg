export interface CashOutItem {
  id: string;
  cash_out_no: string;
  amount: number;
  cash_out_date: string;
  reason: string;
  notes?: string | null;
  note?: string | null;
  created_by_id: string;
  created_by_name?: string | null;
  created_at: string;
  updated_at: string;
}

export interface CashOutInput {
  amount: number;
  cash_out_date: string;
  reason: string;
  notes?: string | null;
  note?: string | null;
}

export type CashOutUpdateInput = Partial<CashOutInput>;

export type SmartCashOutReasonStyle = "with_amount" | "short";

export interface SmartCashOutItemInput {
  source_type: "customer_collection" | "cash_sale" | "other";
  customer_id?: string | null;
  amount?: number;
  reason?: string | null;
  notes?: string | null;
}

export interface SmartCashOutBatchInput {
  date?: string;
  cash_out_date?: string;
  reason_style?: SmartCashOutReasonStyle;
  items: SmartCashOutItemInput[];
}

export interface SmartCashOutCreatedItem {
  cash_out: CashOutItem;
  source_type: string;
  customer_id?: string | null;
  customer_name?: string | null;
  warning?: string | null;
}

export interface SmartCashOutBatchResponseData {
  date: string;
  created_count: number;
  total_amount: number;
  items: SmartCashOutCreatedItem[];
}

export interface SmartCashOutCashSaleSummary {
  total_cash_sales: number;
  cashed_out_amount: number;
  pending_amount: number;
  cash_outs: {
    id: string;
    cash_out_no: string;
    amount: number;
    reason: string;
    notes?: string | null;
    source_type: string;
  }[];
}

export interface SmartCashOutCustomerRow {
  customer_id: string;
  customer_name: string;
  physical_page_number?: string | null;
  collected_amount: number;
  cash_collected: number;
  non_cash_collected: number;
  cashed_out_amount: number;
  pending_amount: number;
  cash_pending_amount: number;
  collections: {
    collection_no: string;
    amount: number;
    payment_method: string;
  }[];
  cash_outs: {
    id?: string;
    cash_out_no: string;
    amount: number;
    reason: string;
    match_method: string;
  }[];
}

export interface SmartCashOutStatusData {
  date: string;
  summary: {
    customers_collected_count: number;
    cashed_out_count: number;
    partially_cashed_out_count: number;
    not_cashed_out_count: number;
    total_collected: number;
    total_cash_collected: number;
    total_cashed_out_from_collections: number;
    total_pending_cash_out: number;
    total_all_cash_outs: number;
  };
  cash_sale_summary: SmartCashOutCashSaleSummary;
  cashed_out: SmartCashOutCustomerRow[];
  partially_cashed_out: SmartCashOutCustomerRow[];
  not_cashed_out: SmartCashOutCustomerRow[];
  other_cash_outs: any[];
}
