// Catering types (mirror backend app/modules/catering/schemas.py) and shared helpers.
import { formatCents } from '../shared/money';

export type CateringStatus = 'draft' | 'quoted' | 'accepted' | 'confirmed' | 'cancelled' | 'declined' | 'expired';
export type Keep = 'none' | 'deposit' | 'all' | 'percent';
export interface PolicyTier { min_hours: number; keep: Keep; percent: number | null; }
export interface CateringSettings {
  location_id: string; enabled: boolean; accept_requests: boolean; min_notice_hours: number; max_days_ahead: number; min_guests: number;
  deposit_percent: number; balance_due_days: number; quote_valid_days: number; production_lead_minutes: number;
  delivery_enabled: boolean; delivery_fee_cents: number; delivery_minutes: number; cancellation_policy: PolicyTier[];
  terms: string | null; notify_email: string | null; request_url: string | null; email_configured: boolean;
}
export interface PackageItem { id?: string; product_id: string | null; name: string | null; quantity: string | number; }
export interface CateringPackage {
  id: string; restaurant_id: string; name: string; description: string | null; pricing: 'per_person' | 'per_package';
  price_cents: number; serves: number | null; min_quantity: number; tax_category_id: string; dietary_tags: string[];
  image_url: string | null; is_active: boolean; sort_order: number; items: PackageItem[];
}
export type LineKind = 'package' | 'product' | 'custom';
export interface LineIn {
  kind: LineKind; package_id?: string | null; product_id?: string | null; variant_id?: string | null;
  modifiers?: { modifier_id: string }[]; name?: string | null; unit_price_cents?: number | null; tax_category_id?: string | null;
  quantity: number; notes?: string | null;
}
export interface LineOut {
  id: string; kind: LineKind; package_id: string | null; product_id: string | null; variant_id: string | null; modifier_ids: string[];
  tax_category_id: string | null; name: string; variant_name: string | null;
  modifiers: string[]; unit_price_cents: number; modifiers_cents: number; quantity: number; line_total_cents: number;
  notes: string | null; components: { product_id: string | null; name: string; quantity: number }[]; status: string;
}
export interface Address { line1: string; line2?: string | null; city: string; province: string; postal_code: string; instructions?: string | null; }
export interface Dietary { counts: Record<string, number>; notes: string | null; }
export interface CateringPaymentLine {
  id: string; method: string; state: string; amount_cents: number; tip_cents: number; refunded_cents: number;
  card_brand: string | null; card_last4: string | null; created_at: string;
}
export interface EventCommon {
  order_number: number; status: CateringStatus; stage: string; event_name: string | null; event_at: string; serve_at: string;
  guest_count: number; fulfillment: 'pickup' | 'delivery'; address: Address | null; contact_name: string; contact_email: string | null;
  contact_phone: string | null; company: string | null; event_instructions: string | null; dietary: Dietary; lines: LineOut[];
  subtotal_cents: number; discount_cents: number; delivery_fee_cents: number; taxes: { name: string; amount_cents: number }[];
  tax_cents: number; total_cents: number; paid_cents: number; balance_cents: number; deposit_percent: number; deposit_cents: number;
  deposit_due_cents: number; balance_due_at: string | null; quote_version: number; quote_expires_at: string | null;
  accepted_at: string | null; accepted_by: string | null; policy: PolicyTier[]; terms: string | null; cancelled_at: string | null;
  kept_cents: number | null; payments: CateringPaymentLine[];
}
export interface CateringEvent extends EventCommon {
  id: string; location_id: string; location_name: string; order_id: string; source: 'staff' | 'online'; ready_at: string | null;
  fire_at: string | null; internal_notes: string | null; discount_type: 'percent' | 'amount' | null; discount_value: string | null;
  tip_cents: number; deposit_paid: boolean; overdue: boolean; payment_status: string; order_status: string; fulfillment_status: string;
  quote_sent_at: string | null; confirmed_at: string | null; cancelled_by: string | null; cancel_reason: string | null;
  refund_owed_cents: number; customer_url: string | null; created_at: string;
}
export interface CateringSummary {
  id: string; location_id: string; order_id: string; order_number: number; status: CateringStatus; stage: string; source: string;
  event_name: string | null; event_at: string; serve_at: string; guest_count: number; fulfillment: 'pickup' | 'delivery';
  contact_name: string; company: string | null; total_cents: number; paid_cents: number; balance_cents: number; deposit_cents: number;
  deposit_paid: boolean; deposit_due_cents: number; balance_due_at: string | null; overdue: boolean; quote_expires_at: string | null;
  contact_phone: string | null; created_at: string;
}
export interface CancelPreview {
  hours_notice: number; tier: PolicyTier | null; total_cents: number; paid_cents: number; keep_cents: number; refund_cents: number;
  online_refund_cents: number; in_person_refund_cents: number; owed_cents: number;
}
export interface ProductionEvent {
  id: string; order_id: string; order_number: number; stage: string; event_name: string | null; contact_name: string; company: string | null;
  guest_count: number; fulfillment: 'pickup' | 'delivery'; serve_at: string; ready_at: string | null; fire_at: string | null;
  address: Address | null; dietary: Dietary; event_instructions: string | null; balance_cents: number; lines: LineOut[];
}
export interface Production {
  date: string; timezone: string; events: ProductionEvent[];
  prep: { product_id: string | null; name: string; quantity: number; station: string | null; events: number[] }[];
}
// customer side
export interface PublicPackage {
  id: string; name: string; description: string | null; pricing: 'per_person' | 'per_package'; price_cents: number; serves: number | null;
  min_quantity: number; dietary_tags: string[]; image_url: string | null; includes: string[];
}
export interface PublicCatering {
  store_name: string; accepting: boolean; min_notice_hours: number; max_days_ahead: number; min_guests: number; deposit_percent: number;
  delivery_enabled: boolean; delivery_fee_cents: number; policy: PolicyTier[]; terms: string | null; packages: PublicPackage[]; dietary_tags: string[];
}
export interface PublicEvent extends EventCommon {
  store_name: string; store_phone: string | null; store_address: string; brand_color: string | null; logo_url: string | null;
  can_accept: boolean; can_pay: boolean; can_cancel: boolean; pay_online: boolean; timezone: string;
}

export const DIETARY_LABEL: Record<string, string> = {
  vegetarian: 'Vegetarian', vegan: 'Vegan', gluten_free: 'Gluten-free', dairy_free: 'Dairy-free', nut_free: 'Nut-free',
  halal: 'Halal', kosher: 'Kosher',
};
export const DIETARY_TAGS = Object.keys(DIETARY_LABEL);

export const STAGE: Record<string, { label: string; cls: string }> = {
  draft: { label: 'Draft', cls: 'text-bg-secondary' }, quoted: { label: 'Quote sent', cls: 'text-bg-info' },
  accepted: { label: 'Accepted · deposit due', cls: 'text-bg-warning' }, confirmed: { label: 'Confirmed', cls: 'text-bg-primary' },
  in_production: { label: 'In production', cls: 'text-bg-danger' }, ready: { label: 'Ready', cls: 'text-bg-success' },
  completed: { label: 'Completed', cls: 'text-bg-success' }, cancelled: { label: 'Cancelled', cls: 'text-bg-dark' },
  declined: { label: 'Declined', cls: 'text-bg-dark' }, expired: { label: 'Quote expired', cls: 'text-bg-light border' },
};
export function stageBadge(s: string) { return STAGE[s] ?? { label: s, cls: 'text-bg-secondary' }; }

export function tierText(t: PolicyTier): string {
  const keep = { none: 'full refund', deposit: 'the deposit is kept', all: 'the full amount is due', percent: `${t.percent ?? 0}% of the total is due` }[t.keep];
  if (t.min_hours === 0) return `Less notice: ${keep}`;
  const span = t.min_hours % 24 === 0 ? `${t.min_hours / 24} days` : `${t.min_hours} hours`;
  return `Cancelled ${span} or more before the event: ${keep}`;
}
export function dietaryText(d: Dietary): string {
  return Object.entries(d.counts).filter(([, n]) => n > 0).map(([k, n]) => `${n} ${DIETARY_LABEL[k] ?? k}`).join(', ');
}
export function priceText(p: { pricing: string; price_cents: number; serves: number | null }): string {
  return p.pricing === 'per_person' ? `${formatCents(p.price_cents)} per person` : `${formatCents(p.price_cents)} · serves ${p.serves ?? '?'}`;
}
/** datetime-local input value (local time) <-> ISO */
export function toLocalInput(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso); const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
export function fromLocalInput(v: string): string { return new Date(v).toISOString(); }
