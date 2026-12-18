// API contracts (mirror of backend Pydantic schemas). Money is integer cents.
export type Uuid = string;
export type Scope = 'admin' | 'pos';

export interface TokenOut { access_token: string; token_type: 'bearer'; expires_at: string; scope: Scope; }

export interface Me {
  employee_id: Uuid; first_name: string; last_name: string; display_name: string | null; email: string | null;
  role_id: Uuid; role_name: string; permissions: string[]; all_locations: boolean; location_ids: Uuid[];
  scope: Scope; tenant_id: Uuid; tenant_name: string; tenant_status: string;
  location_id: Uuid | null; device_id: Uuid | null;
}

export interface ApiErrorBody { error: { code: string; message: string; details: unknown } }

export interface Tenant { id: Uuid; name: string; slug: string; status: string; plan_code: string; country: string; currency: string; timezone: string; }

export interface Restaurant {
  id: Uuid; name: string; legal_name: string | null; gst_hst_number: string | null; qst_number: string | null;
  phone: string | null; email: string | null; website: string | null; is_active: boolean;
}

export interface Location {
  id: Uuid; restaurant_id: Uuid; name: string; address_line1: string | null; address_line2: string | null;
  city: string | null; province: string; postal_code: string | null; phone: string | null; timezone: string; is_active: boolean;
}

export interface TaxCategory { id: Uuid; code: string; name: string; description: string | null; }
export interface TaxRate {
  id: Uuid; location_id: Uuid; name: string; rate_percent: string; sort_order: number; is_active: boolean;
  needs_review: boolean; tax_category_ids: Uuid[];
}

export interface Permission { code: string; description: string; }
export interface Role { id: Uuid; name: string; description: string | null; permissions: string[]; all_locations: boolean; is_system: boolean; employee_count: number; }

export interface Employee {
  id: Uuid; first_name: string; last_name: string; display_name: string | null; email: string | null; phone: string | null;
  role_id: Uuid; location_ids: Uuid[]; is_active: boolean; has_pin: boolean; has_password: boolean; last_login_at: string | null;
}

export type DeviceCategory = 'phone' | 'tablet' | 'desktop' | 'laptop' | 'unknown';
export interface Capabilities {
  category: DeviceCategory; os_name: string | null; os_version: string | null; browser_name: string | null;
  browser_version: string | null; app_version: string | null; user_agent: string | null; is_native_shell: boolean;
  nfc_available: boolean; payment_sdk_available: boolean; reader_compatible: boolean; printer_compatible: boolean;
}
export interface Device extends Capabilities {
  id: Uuid; name: string; location_id: Uuid; role: 'pos' | 'kds'; status: 'active' | 'disabled' | 'revoked';
  default_reader_id?: Uuid | null; last_seen_at: string | null; registered_by_employee_id: Uuid | null; created_at: string;
}
export interface CurrentDevice { device: Device; location_name: string; restaurant_name: string; tenant_id: Uuid; }

export interface MenuCategory { id: Uuid; menu_id: Uuid; name: string; description: string | null; color: string | null; sort_order: number; is_active: boolean; product_ids: Uuid[]; }
export interface Menu { id: Uuid; restaurant_id: Uuid; name: string; description: string | null; is_active: boolean; sort_order: number; location_ids: Uuid[]; categories: MenuCategory[]; }

export interface Variant { id?: Uuid; name: string; price_cents: number; is_default: boolean; is_active: boolean; sort_order?: number; }
export interface LocationOverride { location_id: Uuid; price_cents: number | null; is_available: boolean; }
export interface Product {
  id: Uuid; restaurant_id: Uuid; tax_category_id: Uuid; name: string; short_name: string | null; description: string | null;
  sku: string | null; base_price_cents: number; image_url: string | null; color: string | null; is_active: boolean;
  is_quick_access: boolean; allergens: string[]; dietary_tags: string[]; sort_order: number; variants: Variant[];
  modifier_group_ids: Uuid[]; location_overrides: LocationOverride[]; category_ids: Uuid[];
}
export interface Modifier { id?: Uuid; name: string; price_delta_cents: number; is_default: boolean; is_active: boolean; }
export interface ModifierGroup {
  id: Uuid; restaurant_id: Uuid; name: string; display_name: string | null; min_select: number; max_select: number | null;
  is_active: boolean; modifiers: Modifier[];
}

export interface FloorArea { id: Uuid; location_id: Uuid; name: string; sort_order: number; is_active: boolean; }
export type TableShape = 'square' | 'round' | 'rectangle';
export interface DiningTable {
  id: Uuid; location_id: Uuid; area_id: Uuid | null; label: string; seats: number; shape: TableShape;
  pos_x: number; pos_y: number; width: number; height: number; is_active: boolean; out_of_service: boolean;
}
export interface OpenOrderSummary { id: Uuid; order_number: number; status: OrderStatus; total_cents: number; guest_count: number | null; opened_at: string; server_employee_id: Uuid | null; server_name: string | null; }
export interface TableStatus extends DiningTable { status: 'available' | 'occupied' | 'out_of_service'; open_orders: OpenOrderSummary[]; seated_since: string | null; }

// POS catalog payload
export interface PosProduct {
  id: Uuid; name: string; short_name: string | null; description: string | null; sku: string | null; price_cents: number;
  image_url: string | null; color: string | null; is_quick_access: boolean; allergens: string[]; dietary_tags: string[];
  tax_category_id: Uuid; variants: { id: Uuid; name: string; price_cents: number; is_default: boolean }[]; modifier_group_ids: Uuid[];
}
export interface PosModifierGroup { id: Uuid; name: string; display_name: string | null; min_select: number; max_select: number | null; modifiers: { id: Uuid; name: string; price_delta_cents: number; is_default: boolean }[]; }
export interface PosMenu { menus: { id: Uuid; name: string; categories: { id: Uuid; name: string; color: string | null; product_ids: Uuid[] }[] }[]; products: PosProduct[]; modifier_groups: PosModifierGroup[]; }

export type OrderChannel = 'dine_in' | 'takeout' | 'delivery' | 'online' | 'qr' | 'catering';
export type OrderStatus = 'open' | 'held' | 'closed' | 'voided';
export type ItemStatus = 'pending' | 'sent' | 'voided';
export interface OrderItem {
  id: Uuid; product_id: Uuid | null; variant_id: Uuid | null; name: string; variant_name: string | null; unit_price_cents: number;
  modifiers_cents: number; quantity: number; line_total_cents: number; notes: string | null; seat: number | null; course: number | null;
  status: ItemStatus; sent_at: string | null; voided_at: string | null; void_reason: string | null; created_at: string;
  modifiers: { id: Uuid; modifier_id: Uuid | null; group_name: string; name: string; price_delta_cents: number }[];
}
export interface Order {
  id: Uuid; location_id: Uuid; order_number: number; client_order_id: string | null; channel: OrderChannel; status: OrderStatus;
  payment_status: string; table_id: Uuid | null; server_employee_id: Uuid | null; created_by_employee_id: Uuid | null;
  customer_name: string | null; customer_phone: string | null; guest_count: number | null; notes: string | null;
  discount_type: 'percent' | 'amount' | null; discount_value: string | null; discount_reason: string | null;
  subtotal_cents: number; discount_cents: number; tax_cents: number; total_cents: number; paid_cents: number; tip_cents: number;
  refunded_cents: number; balance_due_cents: number;
  opened_at: string; closed_at: string | null; voided_at: string | null; void_reason: string | null; version: number; updated_at: string;
  items: OrderItem[]; taxes: { tax_rate_id: Uuid | null; name: string; rate_percent: string; taxable_cents: number; amount_cents: number }[];
}
export interface OrderSummary {
  id: Uuid; location_id: Uuid; order_number: number; channel: OrderChannel; status: OrderStatus; payment_status: string;
  table_id: Uuid | null; server_employee_id: Uuid | null; customer_name: string | null; guest_count: number | null;
  total_cents: number; paid_cents: number; tip_cents: number; item_count: number; opened_at: string; closed_at: string | null; updated_at: string;
}
export interface Page<T> { items: T[]; total: number; }
export interface AuditEntry { id: Uuid; actor_employee_id: Uuid | null; actor_device_id: Uuid | null; location_id: Uuid | null; action: string; entity_type: string | null; entity_id: Uuid | null; data: Record<string, unknown> | null; ip_address: string | null; created_at: string; }

export const PROVINCES: Record<string, string> = {
  AB: 'Alberta', BC: 'British Columbia', MB: 'Manitoba', NB: 'New Brunswick', NL: 'Newfoundland and Labrador',
  NS: 'Nova Scotia', NT: 'Northwest Territories', NU: 'Nunavut', ON: 'Ontario', PE: 'Prince Edward Island',
  QC: 'Quebec', SK: 'Saskatchewan', YT: 'Yukon',
};

// ---------- payments (Phase 2) ----------
export type PaymentMethod = 'cash' | 'card_present' | 'card_online';
export type PaymentState = 'pending' | 'processing' | 'succeeded' | 'failed' | 'canceled';
export interface Refund {
  id: Uuid; payment_id: Uuid; amount_cents: number; state: 'pending' | 'succeeded' | 'failed' | 'canceled'; reason: string;
  provider_ref: string | null; failure_code: string | null; failure_message: string | null; employee_id: Uuid | null;
  approved_by_employee_id: Uuid | null; created_at: string; succeeded_at: string | null;
}
export interface Payment {
  id: Uuid; order_id: Uuid; location_id: Uuid; method: PaymentMethod; state: PaymentState; currency: string;
  amount_cents: number; tip_cents: number; refunded_cents: number; tendered_cents: number | null; change_cents: number | null;
  split_label: string | null; provider: string | null; provider_ref: string | null; reader_id: Uuid | null; livemode: boolean | null;
  failure_code: string | null; failure_message: string | null; card_brand: string | null; card_last4: string | null;
  card_funding: string | null; card_network: string | null; wallet: string | null; entry_mode: string | null;
  employee_id: Uuid | null; device_id: Uuid | null; created_at: string; succeeded_at: string | null; refunds: Refund[];
}
export interface Transaction extends Payment { order_number: number; employee_name: string | null; }
export interface TransactionPage { items: Transaction[]; total: number; totals: { amount_cents: number; tip_cents: number; refunded_cents: number }; }
export interface PaymentResult { payment: Payment; order: Order; refund?: Refund; }
export interface Reader {
  id: Uuid; location_id: Uuid; provider_reader_id: string; label: string; device_type: string | null; serial_number: string | null;
  status: 'online' | 'offline' | 'unknown'; is_simulated: boolean; is_active: boolean; last_seen_at: string | null; synced_at: string | null;
}
export interface PosPaymentConfig {
  cash_enabled: boolean; card_enabled: boolean; card_unavailable_reason: string | null; tips_enabled: boolean;
  tip_percentages: number[]; tip_custom_allowed: boolean; test_mode: boolean; readers: Reader[]; default_reader_id: Uuid | null;
  can_refund: boolean;
}
export interface MerchantAccount {
  id: Uuid; restaurant_id: Uuid; provider: string; provider_account_id: string; livemode: boolean;
  status: 'onboarding' | 'restricted' | 'active' | 'disabled'; charges_enabled: boolean; payouts_enabled: boolean;
  details_submitted: boolean; requirements_due: string[]; disabled_reason: string | null; platform_fee_bps: number;
  platform_fee_fixed_cents: number; synced_at: string | null;
}
export interface PaymentsStatus { card_provider_configured: boolean; test_mode: boolean; merchant_account: MerchantAccount | null; }
export interface PaymentSettings {
  location_id: Uuid; cash_enabled: boolean; card_enabled: boolean; tips_enabled: boolean; tip_percentages: number[];
  tip_custom_allowed: boolean; receipt_header: string | null; receipt_footer: string | null;
}
export interface SplitShare { label: string; amount_cents: number; item_ids: Uuid[]; }
export interface PaymentEventEntry { kind: string; state_from: string | null; state_to: string | null; amount_cents: number | null; source: string; employee_id: Uuid | null; data: Record<string, unknown> | null; created_at: string; }
export interface Receipt {
  business: { name: string; legal_name: string | null; gst_hst_number: string | null; qst_number: string | null; phone: string | null; address: string[] };
  header: string | null; footer: string | null;
  order: { id: Uuid; number: number; channel: OrderChannel; status: OrderStatus; opened_at: string; closed_at: string | null; guest_count: number | null; table_id: Uuid | null };
  items: { name: string; variant_name: string | null; quantity: number; modifiers: string[]; line_total_cents: number }[];
  subtotal_cents: number; discount_cents: number; discount_reason: string | null;
  taxes: { name: string; rate_percent: string; amount_cents: number }[];
  total_cents: number; tip_cents: number; paid_cents: number; refunded_cents: number; balance_due_cents: number;
  payments: { method: PaymentMethod; amount_cents: number; tip_cents: number; tendered_cents: number | null; change_cents: number | null;
    card_brand: string | null; card_last4: string | null; card_network: string | null; wallet: string | null; entry_mode: string | null;
    receipt: Record<string, string> | null; refunded_cents: number; split_label: string | null; at: string }[];
}

export function paymentLabel(p: { method: PaymentMethod; card_brand: string | null; card_last4: string | null; card_network?: string | null; wallet?: string | null }): string {
  if (p.method === 'cash') return 'Cash';
  const brand = p.card_network === 'interac' ? 'Interac' : (p.card_brand ?? 'Card');
  const nice = brand.charAt(0).toUpperCase() + brand.slice(1);
  const wallet = p.wallet ? ` (${p.wallet.replace('_', ' ')})` : '';
  return p.card_last4 ? `${nice} •••• ${p.card_last4}${wallet}` : `${nice}${wallet}`;
}
