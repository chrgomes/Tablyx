/** Types for Phase 6: inventory and food cost, customers and loyalty, staff time, tips and cash drawers. */
type Uuid = string;

// ---------- inventory ----------
export type StockUnit = 'g' | 'kg' | 'lb' | 'oz' | 'ml' | 'l' | 'fl_oz' | 'each';
export const STOCK_UNITS: StockUnit[] = ['g', 'kg', 'lb', 'oz', 'ml', 'l', 'fl_oz', 'each'];
export const UNIT_LABEL: Record<StockUnit, string> = { g: 'g', kg: 'kg', lb: 'lb', oz: 'oz', ml: 'mL', l: 'L', fl_oz: 'fl oz', each: 'each' };
const FAMILY: Record<StockUnit, string> = { g: 'm', kg: 'm', lb: 'm', oz: 'm', ml: 'v', l: 'v', fl_oz: 'v', each: 'c' };
export const compatibleUnits = (u: StockUnit) => STOCK_UNITS.filter((x) => FAMILY[x] === FAMILY[u]);

export type MovementKind = 'sale' | 'sale_return' | 'waste' | 'adjustment' | 'receive' | 'count';
export const MOVEMENT_LABEL: Record<MovementKind, string> = {
  sale: 'Sold', sale_return: 'Void restock', waste: 'Waste', adjustment: 'Adjustment', receive: 'Received', count: 'Count',
};

export interface InventoryItem {
  id: Uuid; name: string; sku: string | null; category: string | null; unit: StockUnit; purchase_unit: string | null;
  units_per_purchase: string; cost_cents: string; default_supplier_id: Uuid | null; is_active: boolean;
  on_hand: string; reorder_point: string | null; par_level: string | null; low: boolean; value_cents: number;
  last_counted_at: string | null;
}
export interface StockMovement {
  id: Uuid; location_id: Uuid; item_id: Uuid; item_name: string | null; unit: StockUnit | null; kind: MovementKind;
  quantity: string; unit_cost_cents: string; value_cents: number; on_hand_after: string; reason: string | null;
  order_id: Uuid | null; order_number: number | null; purchase_order_id: Uuid | null; employee_name: string | null; created_at: string;
}
export interface Supplier {
  id: Uuid; name: string; contact_name: string | null; email: string | null; phone: string | null; address: string | null;
  account_number: string | null; lead_days: number | null; notes: string | null; is_active: boolean;
}
export type POStatus = 'draft' | 'sent' | 'partial' | 'received' | 'cancelled';
export interface POLine {
  id: Uuid; item_id: Uuid; item_name: string; purchase_unit: string | null; unit: StockUnit | null; units_per_purchase: string;
  quantity: string; unit_cost_cents: number; received_quantity: string; line_total_cents: number;
}
export interface PurchaseOrder {
  id: Uuid; location_id: Uuid; supplier_id: Uuid; supplier_name: string; number: number; status: POStatus;
  expected_on: string | null; notes: string | null; sent_at: string | null; received_at: string | null; created_at: string;
  total_cents: number; lines: POLine[];
}
export interface SuggestLine { item_id: Uuid; item_name: string; on_hand: string; par_level: string | null; reorder_point: string | null; quantity: string; unit_cost_cents: number; }
export interface RecipeLine { id?: Uuid; item_id: Uuid; item_name?: string; variant_id: Uuid | null; quantity: string; unit: StockUnit; cost_cents?: string; }
export interface Recipe { product_id: Uuid | null; modifier_id: Uuid | null; lines: RecipeLine[]; cost_cents: number; }
export interface ProductCost {
  product_id: Uuid; variant_id: Uuid | null; name: string; variant_name: string | null; price_cents: number; cost_cents: number;
  food_cost_percent: number | null; has_recipe: boolean;
}
export interface FoodCostSummary {
  net_sales_cents: number; usage_cents: number; waste_cents: number; received_cents: number; adjustment_cents: number;
  count_variance_cents: number; food_cost_percent: number | null; actual_food_cost_percent: number | null;
}
export interface Valuation { location_id: Uuid; total_cents: number; by_category: { category: string | null; items: number; value_cents: number }[]; }

/** "12.5000" -> "12.5" */
export const qty = (v: string | number | null | undefined) => (v === null || v === undefined ? '' : String(Number(v)));

// ---------- customers ----------
export interface LoyaltyCard { stamps: number; stamps_required: number; rewards_available: number; lifetime_stamps: number; rewards_redeemed: number; }
export interface CustomerRow {
  id: Uuid; first_name: string; last_name: string | null; email: string | null; phone: string | null; marketing_opt_in: boolean;
  has_account: boolean; tags: string[]; source: string; visit_count: number; total_spent_cents: number; last_visit_at: string | null;
  created_at: string; rewards_available: number;
}
export interface CustomerAddress { id?: Uuid; label: string | null; line1: string; line2: string | null; city: string; province: string; postal_code: string; instructions: string | null; is_default: boolean; }
export interface CustomerNote { id: Uuid; body: string; pinned: boolean; employee_name: string | null; created_at: string; }
export interface CustomerDetail extends CustomerRow {
  birthday: string | null; dietary_tags: string[]; preferences: string | null; is_active: boolean;
  marketing_consent_at: string | null; marketing_consent_source: string | null;
  stats: { visit_count: number; total_spent_cents: number; average_order_cents: number; visits_per_month: number | null; first_visit_at: string | null; last_visit_at: string | null };
  loyalty: LoyaltyCard | null; addresses: CustomerAddress[]; notes: CustomerNote[];
}
export interface CustomerOrder { id: Uuid; order_number: number; location_id: Uuid; channel: string; status: string; payment_status: string; total_cents: number; paid_cents: number; item_count: number; opened_at: string; loyalty_reward: boolean; }
export interface LoyaltyEvent { id: Uuid; kind: 'earn' | 'redeem' | 'release' | 'reverse' | 'adjust'; stamps: number; rewards: number; order_id: Uuid | null; note: string | null; created_at: string; }
export type RewardType = 'free_item' | 'amount' | 'percent';
export interface LoyaltyProgram {
  enabled: boolean; name: string; stamps_required: number; min_spend_cents: number; reward_type: RewardType;
  reward_product_ids: Uuid[]; reward_value: number; reward_label: string; channels: ('pos' | 'online')[];
}
export interface Segment { key: string; label: string; count: number; }
export interface PosCustomer {
  id: Uuid; first_name: string; last_name: string | null; phone: string | null; email: string | null; visit_count: number;
  last_visit_at: string | null; dietary_tags: string[]; preferences: string | null; pinned_notes: string[];
  loyalty: LoyaltyCard | null; reward_label: string | null;
}
export const DIETARY = ['vegetarian', 'vegan', 'gluten_free', 'dairy_free', 'nut_free', 'halal', 'kosher'];
export const customerName = (c: { first_name: string; last_name: string | null }) => `${c.first_name} ${c.last_name ?? ''}`.trim();

// ---------- staff ----------
export interface StaffSettings {
  location_id: Uuid; require_clock_in: boolean; require_cash_drawer: boolean; default_float_cents: number; tip_pooling: boolean;
  tip_role_weights: Record<string, number>; pay_period_days: number; pay_period_anchor: string; max_shift_hours: number;
}
export interface TimeBreak { id: Uuid; started_at: string; ended_at: string | null; paid: boolean; }
export interface TimeEntry {
  id: Uuid; employee_id: Uuid; employee_name: string; location_id: Uuid; role_name: string | null; clock_in_at: string;
  clock_out_at: string | null; declared_cash_tips_cents: number; note: string | null; edited_at: string | null;
  breaks: TimeBreak[]; worked_minutes: number; overlong: boolean;
}
export interface Shift { id: Uuid; employee_id: Uuid; employee_name: string; location_id: Uuid; starts_at: string; ends_at: string; position: string | null; notes: string | null; published: boolean; }
export interface ClockStatus { clocked_in: boolean; entry: TimeEntry | null; on_break: boolean; elsewhere: boolean; required: boolean; next_shift: Shift | null; }
export interface TimesheetRow { employee_id: Uuid; name: string; role: string | null; entries: number; hours: number; scheduled_hours: number; open_entries: number; labour_cost_cents: number | null; }
export interface Timesheet { start: string; end: string; rows: TimesheetRow[]; entries: TimeEntry[]; }
export interface TipRow { employee_id: Uuid; name: string; hours: number; card_tips_cents: number; cash_tips_cents: number; declared_cash_cents: number; pool_in_cents: number; pool_out_cents: number; tips_payable_cents: number; }
export interface TipReport { location_id: Uuid; start: string; end: string; pooling: boolean; total_tips_cents: number; unassigned_cents: number; employees: TipRow[]; days: { date: string; pool_cents: number; shared: boolean }[]; }
export interface PerformanceRow {
  employee_id: Uuid; name: string; orders: number; net_sales_cents: number; average_check_cents: number; guests: number; items_sold: number;
  discounts_cents: number; voids: number; tips_cents: number; hours: number; sales_per_hour_cents: number | null; labour_cost_cents: number | null;
}
export type DrawerKind = 'cash_sale' | 'cash_refund' | 'pay_in' | 'pay_out' | 'tip_out';
export const DRAWER_LABEL: Record<DrawerKind, string> = { cash_sale: 'Cash sale', cash_refund: 'Cash refund', pay_in: 'Pay in', pay_out: 'Pay out', tip_out: 'Tip out' };
export interface DrawerMovement { id: Uuid; kind: DrawerKind; amount_cents: number; reason: string | null; employee_name: string | null; created_at: string; }
export interface Drawer {
  id: Uuid; location_id: Uuid; device_id: Uuid; device_name: string; status: 'open' | 'closed'; opened_by_name: string | null; opened_at: string;
  opening_float_cents: number; closed_by_name: string | null; closed_at: string | null; counted_cents: number | null; notes: string | null;
  expected_cents: number | null; over_short_cents: number | null; totals: Record<string, number> | null; movements: DrawerMovement[];
}
export interface OverShortRow { employee_id: Uuid | null; name: string; sessions: number; over_short_cents: number; }
/** Canadian denominations, in cents. */
export const DENOMS: { key: string; label: string; cents: number }[] = [
  { key: '10000', label: '$100', cents: 10000 }, { key: '5000', label: '$50', cents: 5000 }, { key: '2000', label: '$20', cents: 2000 },
  { key: '1000', label: '$10', cents: 1000 }, { key: '500', label: '$5', cents: 500 }, { key: '200', label: '$2', cents: 200 },
  { key: '100', label: '$1', cents: 100 }, { key: '25', label: '25¢', cents: 25 }, { key: '10', label: '10¢', cents: 10 }, { key: '5', label: '5¢', cents: 5 },
];
export const hours = (minutes: number) => `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, '0')}m`;
