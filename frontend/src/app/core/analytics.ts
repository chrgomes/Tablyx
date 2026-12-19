/** Types for Phase 7a analytics: KPI cards, the Today dashboard and the reports (mirror of backend/app/modules/analytics). */
type Uuid = string;

export type KpiUnit = 'cents' | 'count' | 'percent' | 'minutes' | 'hours';
export interface KpiCard {
  key: string; label: string; unit: KpiUnit; better: 'up' | 'down' | null; value: number | null; previous: number | null;
  change_percent: number | null; trend: 'up' | 'down' | 'flat' | null; status: 'good' | 'bad' | 'neutral' | null;
  target: number | null; available: boolean; tracked: boolean; explanation: string; completeness_percent: number | null;
  note: string | null; drill: string | null;
}
export interface KpiDefinition { key: string; label: string; unit: KpiUnit; better: string | null; explanation: string; }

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
export interface SalesReport extends ReportMeta {
  totals: KpiCard[]; daily: DailyRow[]; hourly: HourRow[]; channels: ChannelRow[]; categories: CategoryRow[];
  sales_classes: ClassRow[]; products: ProductRow[]; payments: PaymentRow[]; employees?: EmployeeRow[]; by_location?: LocationRow[];
}
export interface FinancialReport extends ReportMeta {
  totals: KpiCard[]; notes: string[]; labour_by_department?: { department: string; label: string; hours: number; cost_cents: number }[];
}

export interface Attention { kind: string; severity: 'critical' | 'warning' | 'info'; text: string; link: string; }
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
