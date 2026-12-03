import { CustomerItem } from "./customer";
import { ProductItem } from "./product";

export interface SaleItemLine {
  id: string;
  sale_id: string;
  product_id: string;
  quantity: number;
  unit_price: number;
  discount: number;
  total_price: number;
  pricing_mode?: "unit_price" | "total_price";
  created_at: string;
  updated_at: string;
  product?: ProductItem;
}

export interface SaleItem {
  id: string;
  invoice_no: string;
  customer_id: string;
  user_id: string;
  sale_date: string;
  subtotal: number;
  discount_amount: number;
  tax_amount: number;
  grand_total: number;
  paid_amount: number;
  due_amount: number;
  payment_status: "paid" | "partial" | "unpaid";
  notes?: string | null;
  note?: string | null;
  created_at: string;
  updated_at: string;
  customer?: CustomerItem;
  items: SaleItemLine[];
}

export interface SaleItemCreatePayload {
  product_id: string;
  quantity: number;
  unit_price: number;
  discount: number;
  total_price?: number;
  pricing_mode?: "unit_price" | "total_price";
}

export interface SaleCreatePayload {
  customer_id: string;
  invoice_no?: string;
  sale_date?: string;
  discount_amount?: number;
  tax_amount?: number;
  paid_amount?: number;
  notes?: string | null;
  note?: string | null;
  items: SaleItemCreatePayload[];
}

export interface SaleUpdatePayload {
  customer_id?: string;
  sale_date?: string;
  discount_amount?: number;
  tax_amount?: number;
  paid_amount?: number;
  notes?: string | null;
  note?: string | null;
  items?: SaleItemCreatePayload[];
}

export interface SaleReportSummaryData {
  total_sales: number;
  total_sale_amount: number;
  total_discount: number;
  total_paid: number;
  total_due: number;
  total_items_sold: number;
  total_revenue?: number;
  sales_count?: number;
  total_amount?: number;
  paid_amount?: number;
  due_amount?: number;
  total_units?: number;
  total_invoices?: number;
  total_return_amount?: number;
  total_refund_amount?: number;
  total_return_units?: number;
  net_sale_amount?: number;
  net_units_sold?: number;
}

export interface CashSaleKnownItemPayload {
  product_id: string;
  quantity: number;
  total_price?: number;
  unit_price?: number;
}

export interface CashSaleRemainderPayload {
  total_quantity: number;
  total_amount?: number;
  known_items: CashSaleKnownItemPayload[];
  remainder_product_id: string;
  remainder_unit_price?: number;
  customer_id?: string;
  date?: string;
  subtract_existing_today: boolean;
  dry_run: boolean;
  invoice_no?: string;
  notes?: string | null;
}

export interface CashSaleRemainderLineSummary {
  product_id: string;
  product_name: string;
  quantity: number;
  total_price: number;
}

export interface CashSaleRemainderDeltaItem {
  product_id: string;
  product_name: string;
  unit: string;
  quantity: number;
  total_price: number;
  computed_unit_price: number;
}

export interface CashSaleRemainderSaleSummary {
  id: string;
  invoice_no: string;
  grand_total: number;
  paid_amount: number;
  due_amount: number;
  payment_status: string;
  sale_date: string;
}

export interface CashSaleRemainderContextData {
  date: string;
  customer?: CustomerItem | null;
  already_entered_today: CashSaleRemainderLineSummary[];
}

export interface CashSaleRemainderResponseData {
  needs_clarification: boolean;
  already_up_to_date: boolean;
  dry_run: boolean;
  committed: boolean;
  ready_to_commit: boolean;
  missing?: string | null;
  date: string;
  customer_id: string;
  customer_name: string;
  subtract_existing_today: boolean;
  computed_remainder_product?: string | null;
  computed_remainder_quantity?: number | null;
  known_items_summary: CashSaleRemainderLineSummary[];
  target_day_totals: CashSaleRemainderLineSummary[];
  already_entered_today: CashSaleRemainderLineSummary[];
  new_items_to_add: CashSaleRemainderDeltaItem[];
  new_items_added: CashSaleRemainderDeltaItem[];
  new_sale_grand_total?: number | null;
  sale?: CashSaleRemainderSaleSummary | null;
  message?: string | null;
}

