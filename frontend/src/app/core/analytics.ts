/** Types for Phase 7 analytics (7a and 7b): KPI cards, the Today dashboard and the reports (mirror of backend/app/modules/analytics). */
type Uuid = string;

export type KpiUnit = 'cents' | 'count' | 'percent' | 'minutes' | 'hours';
export interface KpiCard {
  key: string; label: string; unit: KpiUnit; better: 'up' | 'down' | null; value: number | null; previous: number | null;
  change_percent: number | null; trend: 'up' | 'down' | 'flat' | null; status: 'good' | 'bad' | 'neutral' | null;
  target: number | null; target_status: 'met' | 'missed' | null; available: boolean; tracked: boolean; explanation: string; completeness_percent: number | null;
  note: string | null; drill: string | null;
}
export interface KpiDefinition {
  key: string; label: string; default_label: string; unit: KpiUnit; better: string | null; explanation: string; permission: string | null;
  tracked: boolean; hidden: boolean; position: number | null; per_day: boolean; primary: boolean;
}

export interface ReportMeta {
  locations: { id: Uuid; name: string }[];
  period: { preset: string; start: string; end: string; days: number; partial: boolean };
  comparison: { mode: string; start: string; end: string; days: number } | null;
  filters: { channels: string[]; employee_id: Uuid | null };
  generated_at: string; permissions: string[];
}
export interface DailyRow { day: string; net_cents: number; orders: number; compare_day?: string | null; compare_net_cents?: number | null; }
export interface HourRow { hour: number; net_cents: number; orders: number; compare_net_cents?: number; }
export interface ChannelRow { channel: string; label: string; orders: number; net_cents: number; share_percent: number; compare_net_cents: number | null; }
export interface CategoryRow { category_id: Uuid | null; name: string; quantity: number; gross_cents: number; net_cents: number; share_percent: number; }
export interface ClassRow { sales_class: string; label: string; net_cents: number; share_percent: number; }
export interface ProductRow {
  product_id: Uuid | null; name: string; category: string; sales_class: string; quantity: number; gross_cents: number;
  net_cents: number; share_percent: number; has_recipe: boolean;
}
export interface PaymentRow { method: string; label: string; count: number; amount_cents: number; tips_cents: number; share_percent: number; }
export interface EmployeeRow { employee_id: Uuid; name: string; orders: number; net_cents: number; average_cents: number | null; }
export interface LocationRow { location_id: Uuid; name: string; orders: number; net_cents: number; }

export interface Dashboard extends ReportMeta {
  cards: KpiCard[]; daily: DailyRow[]; hourly: HourRow[]; channels: ChannelRow[]; categories: CategoryRow[];
  sales_classes: ClassRow[]; payments: PaymentRow[]; top_products: ProductRow[]; by_location?: LocationRow[];
}
export interface StopRow {
  stop_id: string | null; place_name: string; address: string | null; starts_at: string | null; ends_at: string | null;
  orders: number; net_cents: number; tips_cents: number; average_cents: number | null; items: number; top_items: { name: string; quantity: number }[];
  labour_hours?: number | null; labour_cents?: number | null; labour_percent?: number | null;  // with labour permission, unfiltered
}
export interface SalesReport extends ReportMeta {
  totals: KpiCard[]; daily: DailyRow[]; hourly: HourRow[]; channels: ChannelRow[]; categories: CategoryRow[];
  sales_classes: ClassRow[]; products: ProductRow[]; payments: PaymentRow[]; employees?: EmployeeRow[]; by_location?: LocationRow[];
  /** Truck stops (quick service part 2): the rows add up to the period's net sales ("No stop" last). */
  by_stop?: StopRow[];
}
export interface FinancialReport extends ReportMeta {
  totals: KpiCard[]; notes: string[]; labour_by_department?: { department: string; label: string; hours: number; cost_cents: number }[];
}

/** Operations reports (7b): kitchen, menu engineering, inventory, front of house, labour. Tables describe their columns. */
export type CellUnit = KpiUnit | 'text' | 'date';
export interface Figure { key: string; label: string; value: number | null; unit: CellUnit; note: string | null; }
export interface ReportTable {
  key: string; title: string; columns: { key: string; label: string; unit: CellUnit }[];
  rows: Record<string, string | number | null>[]; note: string | null;
}
export interface OpsReport extends ReportMeta { totals: KpiCard[]; summary: Figure[]; tables: ReportTable[]; note?: string | null; }

/** The signed-in employee's own shift (POS). */
export interface MyShift {
  business_day: string; location: string; generated_at: string; checks: number; net_sales_cents: number; guests: number;
  average_check_cents: number | null; tips_cents: number; items_sold: number; discounts_cents: number; voided_items: number;
  remakes: number; hours: number; on_clock: boolean; open_checks: number; open_balance_cents: number;
  top_items: { name: string; quantity: number }[];
}

/** Reason codes for voids and remakes (the backend's VoidCode). Error codes count against order accuracy. */
export const VOID_CODES: { value: string; label: string; error: boolean; remake: boolean }[] = [
  { value: 'customer_changed_mind', label: 'Customer changed their mind', error: false, remake: false },
  { value: 'wrong_item_entered', label: 'Wrong item entered', error: true, remake: true },
  { value: 'made_incorrectly', label: 'Made incorrectly', error: true, remake: true },
  { value: 'quality', label: 'Quality', error: true, remake: true },
  { value: 'long_wait', label: 'Long wait', error: true, remake: true },
  { value: 'out_of_stock', label: 'Out of stock', error: false, remake: false },
  { value: 'other', label: 'Other', error: false, remake: true },
];

/** A table cell as text, in its unit. */
export function cellText(v: string | number | null | undefined, unit: CellUnit): string {
  if (unit === 'text') return v === null || v === undefined ? '' : String(v);
  if (unit === 'date') return v ? String(v) : '—';
  if (unit === 'hours' && typeof v === 'number') return `${v.toFixed(2)} h`;
  if (unit === 'count' && typeof v === 'number' && !Number.isInteger(v)) return v.toLocaleString('en-CA', { maximumFractionDigits: 2 });
  return kpiText(v as number | null, unit);
}

export interface Attention {
  kind: string; severity: 'critical' | 'warning' | 'info'; text: string; link: string; alert_id?: Uuid;
  insight_id?: Uuid; detail?: string; // 7d: an unusual day-close result, with the data behind it
}
export interface Upcoming { kind: 'online' | 'catering'; at: string; title: string; detail: string; status: string; link: string; }
export interface Today {
  location: { id: Uuid; name: string; timezone: string };
  business_day: string; opens_at: string | null; closes_at: string | null; day_start: string; generated_at: string; compare_day: string;
  cards: KpiCard[]; hourly: HourRow[]; channels: ChannelRow[]; top_products: ProductRow[];
  open_checks: { count: number; total_cents: number; unpaid_cents: number };
  tables: { in_use: number; total: number };
  kitchen: { open_tickets: number; late_tickets: number; late_after_minutes: number; average_age_minutes: number | null;
    stations: { station: string; open: number; late: number; average_age_minutes: number }[] };
  staff: { on_clock: number; on_break: number; breaks?: { name: string; minutes: number }[] };
  attention: Attention[]; upcoming: Upcoming[];
}

export const PERIODS: { value: string; label: string }[] = [
  { value: 'today', label: 'Today' }, { value: 'yesterday', label: 'Yesterday' }, { value: 'this_week', label: 'This week' },
  { value: 'last_week', label: 'Last week' }, { value: 'last_7_days', label: 'Last 7 days' }, { value: 'last_14_days', label: 'Last 14 days' },
  { value: 'last_30_days', label: 'Last 30 days' }, { value: 'this_month', label: 'This month' }, { value: 'last_month', label: 'Last month' },
  { value: 'this_quarter', label: 'This quarter' }, { value: 'this_year', label: 'This year' }, { value: 'custom', label: 'Custom dates' },
];
export const COMPARES: { value: string; label: string }[] = [
  { value: 'previous', label: 'Previous period' }, { value: 'last_year', label: 'Same period last year' },
  { value: 'custom', label: 'Custom dates' }, { value: 'none', label: 'No comparison' },
];
export const CHANNELS: { value: string; label: string }[] = [
  { value: 'dine_in', label: 'Dine-in' }, { value: 'takeout', label: 'Takeout' }, { value: 'online', label: 'Online ordering' }, { value: 'qr', label: 'QR table ordering' },
  { value: 'catering', label: 'Catering' }, { value: 'delivery', label: 'Delivery' },
];

/** A KPI value as text, in its unit. */
export function kpiText(v: number | null | undefined, unit: KpiUnit): string {
  if (v === null || v === undefined) return '—';
  switch (unit) {
    case 'cents': return (v / 100).toLocaleString('en-CA', { style: 'currency', currency: 'CAD' });
    case 'percent': return `${v.toFixed(1)}%`;
    case 'minutes': return `${v.toFixed(1)} min`;
    case 'hours': return `${v.toFixed(1)} h`;
    default: return Math.round(v).toLocaleString('en-CA');
  }
}

export const dollars = (cents: number) => (cents / 100).toLocaleString('en-CA', { style: 'currency', currency: 'CAD', maximumFractionDigits: 0 });

/** Phase 7c: targets, alerts, saved views and schedules, comparison periods, marketing spend. */
export interface KpiTarget { id: Uuid; kpi_key: string; location_id: Uuid | null; value: number; unit: KpiUnit; per_day: boolean; updated_at: string; updated_by: string | null; }
export interface TargetChange { at: string; kpi_key: string; label: string; unit: KpiUnit; location_id: Uuid | null; old: number | null; new: number | null; by: string; removed: boolean; }
export interface Person { id: Uuid; name: string; email?: string; role?: string; }
export interface AlertRule {
  id: Uuid; name: string; kpi_key: string; kpi_label: string; unit: KpiUnit; location_id: Uuid | null; condition: 'below' | 'above';
  threshold: number; scope: 'day_close' | 'live'; severity: 'info' | 'warning' | 'critical'; email: boolean; recipients: Person[];
  is_active: boolean; checked_at: string | null;
}
export interface AlertEvent {
  id: Uuid; rule_id: Uuid; rule_name: string; scope: string | null; location_id: Uuid; location_name: string; business_day: string;
  kpi_key: string; kpi_label: string; unit: KpiUnit; value: number | null; last_value: number | null; threshold: number;
  severity: 'info' | 'warning' | 'critical'; message: string; fired_at: string; resolved_at: string | null;
  acknowledged_at: string | null; acknowledged_by: string | null;
}
export interface SavedQuery { location_ids: Uuid[]; preset: string; start?: string | null; end?: string | null; compare: string; channels: string[]; employee_id?: Uuid | null; }
export interface Schedule {
  id: Uuid; saved_report_id: Uuid; frequency: 'daily' | 'weekly' | 'monthly'; weekday: number | null; day_of_month: number | null;
  send_hour: number; format: 'pdf' | 'xlsx' | 'csv' | 'none'; recipients: Person[]; is_active: boolean; next_run_at: string;
  last_run_at: string | null; last_error: string | null; created_by: string;
}
export interface SavedReport { id: Uuid; name: string; report: string; query: SavedQuery; shared: boolean; owner: string; mine: boolean; updated_at: string; schedules: Schedule[]; }
export interface ComparisonPeriod { id: Uuid; name: string; start_day: string; end_day: string; }
export interface MarketingSpend { id: Uuid; location_id: Uuid; month: string; amount_cents: number; note: string | null; }
export const REPORT_NAMES: Record<string, string> = {
  dashboard: 'KPI dashboard', sales: 'Sales', financial: 'Financial', kitchen: 'Kitchen', menu: 'Menu engineering', inventory: 'Inventory',
  front_of_house: 'Front of house', labour: 'Labour', locations: 'Locations comparison', daily_summary: 'Daily summary',
  customers: 'Customer analytics',
};
export const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

/** Phase 7d: insights and forecasts. Advice only: nothing is changed automatically. */
export interface Evidence { label: string; value: number | null; unit: CellUnit | 'points'; }
export interface Insight {
  id: Uuid | null; kind: string; severity: 'critical' | 'warning' | 'info'; title: string; detail: string;
  evidence: Evidence[] | Record<string, unknown>; drill: string | null; stored: boolean; subject?: string;
  business_day?: string; location?: string | null; acknowledged_at?: string | null;
}
interface ForecastMeta { location: { id: Uuid; name: string }; today: string; generated_at: string; advice_only: string; }
export interface InsightsResponse extends ForecastMeta {
  summary: { business_day: string; parts: { text: string; permission: string | null }[]; note: string } | null;
  anomalies: Insight[]; insights: Insight[]; method: string;
}
export interface ForecastDay {
  day: string; weekday: string; open: boolean; forecast_cents: number | null; low_cents: number | null; high_cents: number | null;
  same_day_last_week_cents: number | null; basis: string;
}
export interface SalesForecast extends ForecastMeta {
  method: string; enough_history: boolean; note: string | null; history_days: number;
  backtest: { days: number; error_percent: number | null; naive_error_percent: number | null; bias_percent: number | null; beats_naive: boolean | null;
    range_low_percent: number; range_high_percent: number; rough_range: boolean };
  accuracy: { days: number; error_percent: number | null; within_range_percent: number | null; rows: { day: string; forecast_cents: number; actual_cents: number }[] };
  days: ForecastDay[]; actual: { day: string; net_cents: number }[]; profiles: Record<string, { hour: number; share_percent: number }[]>;
  summary: Figure[]; tables: ReportTable[];
}
export interface ForecastReport extends ForecastMeta { summary: Figure[]; tables: ReportTable[]; note?: string | null; day?: string; basis?: string; }
