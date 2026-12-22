// API contracts (mirror of backend Pydantic schemas). Money is integer cents.
export type Uuid = string;
export type Scope = 'admin' | 'pos' | 'platform';

export interface TokenOut { access_token: string; token_type: 'bearer'; expires_at: string; scope: Scope; }

export interface Me {
  employee_id: Uuid | null; first_name: string; last_name: string; display_name: string | null; email: string | null;
  role_id: Uuid | null; role_name: string; permissions: string[]; all_locations: boolean; location_ids: Uuid[];
  scope: Scope | 'support'; tenant_id: Uuid; tenant_name: string; tenant_status: string;
  location_id: Uuid | null; device_id: Uuid | null;
  /** Phase 8a: the tenant's plan and the features it includes (areas outside the plan are hidden). */
  plan_code: string; plan_name: string; features: string[];
  /** Phase 8a.1: a beta tester, free until this date (shows the Send feedback button). */
  beta_until?: string | null;
  /** Phase 8b: trial days left, past due or read-only (new orders refused); null before billing applies. */
  billing?: BillingSummary | null;
  /** Phase 8c: set only in a support view (Tablyx support, read-only, under the owner's grant). */
  support?: { grant_id: Uuid; until: string; staff_name: string } | null;
}

export type BillingState = 'beta' | 'trialing' | 'active' | 'past_due' | 'read_only';
export interface BillingSummary {
  state: BillingState; reason: string | null; days_left: number | null; trial_ends_at: string | null;
  grace_ends_at: string | null; read_only: boolean; message: string | null;
}

export interface ApiErrorBody { error: { code: string; message: string; details: unknown } }

export interface Tenant { id: Uuid; name: string; slug: string; status: string; plan_code: string; country: string; currency: string; timezone: string; }

export interface Restaurant {
  id: Uuid; name: string; legal_name: string | null; gst_hst_number: string | null; qst_number: string | null;
  phone: string | null; email: string | null; website: string | null; is_active: boolean;
}

export type Location = {
  id: Uuid; restaurant_id: Uuid; name: string; address_line1: string | null; address_line2: string | null;
  city: string | null; province: string; postal_code: string | null; phone: string | null; timezone: string; is_active: boolean;
  business_hours: BusinessHours;
} & ServiceSettings & { business_type: BusinessType };

/** Quick service: what kind of business a location is. The type only picks starting values for its service settings. */
export type BusinessType = 'restaurant' | 'quick_service' | 'food_truck' | 'food_cart';
export interface ServiceSettings { counter_mode: boolean; fire_after_payment: boolean; ask_customer_name: boolean; show_floor: boolean;
  /** Cash-only offline mode on one tablet (counter service only). */
  offline_cash: boolean;
  /** Sells from truck stops: online ordering, menus and reports follow the current stop. */
  truck_stops: boolean; }

/** Quick service part 2: where and when a truck sells. */
export interface TruckStop {
  id: Uuid; location_id: Uuid; place_name: string; address: string | null; notes: string | null; starts_at: string; ends_at: string;
  menu_id: Uuid | null; menu_name: string | null; status: 'upcoming' | 'current' | 'ended'; orders: number;
  prices?: StopPrice[];
}
/** An item's price at a truck stop (or one size's). */
export interface StopPrice { product_id: Uuid; variant_id: Uuid | null; price_cents: number; product_name?: string;
  variant_name?: string | null; usual_cents?: number; }
export interface PosStops { enabled: boolean; current: TruckStop | null; upcoming: TruckStop[]; menus: { id: Uuid; name: string }[]; }
export const BUSINESS_TYPES: { value: BusinessType; label: string; icon: string; hint: string }[] = [
  { value: 'restaurant', label: 'Restaurant', icon: 'bi-shop', hint: 'Tables, servers, courses' },
  { value: 'quick_service', label: 'Quick service', icon: 'bi-cup-straw', hint: 'Order and pay at the counter' },
  { value: 'food_truck', label: 'Food truck', icon: 'bi-truck', hint: 'Counter service on the move' },
  { value: 'food_cart', label: 'Cart or stand', icon: 'bi-basket', hint: 'One device, cash friendly' },
];
export const BUSINESS_TYPE_DEFAULTS: Record<BusinessType, ServiceSettings> = {
  restaurant: { counter_mode: false, fire_after_payment: false, ask_customer_name: false, show_floor: true, offline_cash: false, truck_stops: false },
  quick_service: { counter_mode: true, fire_after_payment: true, ask_customer_name: true, show_floor: false, offline_cash: false, truck_stops: false },
  food_truck: { counter_mode: true, fire_after_payment: true, ask_customer_name: true, show_floor: false, offline_cash: false, truck_stops: true },
  food_cart: { counter_mode: true, fire_after_payment: true, ask_customer_name: true, show_floor: false, offline_cash: true, truck_stops: false },
};
/** Weekday "0" (Monday) … "6" (Sunday) -> [open, close] in HH:MM ("24:00" = midnight; a close before the open runs past midnight), or null when closed. */
export type BusinessHours = Record<string, [string, string] | null>;
export type SalesClass = 'food' | 'beverage' | 'alcohol' | 'other';
export type Department = 'front_of_house' | 'back_of_house' | 'management';

export interface TaxCategory { id: Uuid; code: string; name: string; description: string | null; }
export interface TaxRate {
  id: Uuid; location_id: Uuid; name: string; rate_percent: string; sort_order: number; is_active: boolean;
  needs_review: boolean; tax_category_ids: Uuid[];
}

export interface Permission { code: string; description: string; }
export interface Role { id: Uuid; name: string; description: string | null; permissions: string[]; all_locations: boolean; is_system: boolean; employee_count: number; department: Department | null; }
export interface RoleTemplate { name: string; description: string; permissions: string[]; all_locations: boolean; department: Department; }

export interface Employee {
  id: Uuid; first_name: string; last_name: string; display_name: string | null; email: string | null; phone: string | null;
  role_id: Uuid; location_ids: Uuid[]; is_active: boolean; has_pin: boolean; has_password: boolean; last_login_at: string | null;
  hourly_rate_cents: number | null; hired_on?: string | null; ended_on?: string | null;
}

export type DeviceRole = 'pos' | 'kds' | 'expo' | 'takeout' | 'display' | 'customer_display';
export type DeviceCategory = 'phone' | 'tablet' | 'desktop' | 'laptop' | 'unknown';
export interface Capabilities {
  category: DeviceCategory; os_name: string | null; os_version: string | null; browser_name: string | null;
  browser_version: string | null; app_version: string | null; user_agent: string | null; is_native_shell: boolean;
  nfc_available: boolean; payment_sdk_available: boolean; reader_compatible: boolean; printer_compatible: boolean;
}
export interface Device extends Capabilities {
  id: Uuid; name: string; location_id: Uuid; role: DeviceRole; status: 'active' | 'disabled' | 'revoked';
  default_reader_id?: Uuid | null; offline_enabled?: boolean; paired_pos_id?: Uuid | null; last_seen_at: string | null; registered_by_employee_id: Uuid | null; created_at: string;
}
export interface CurrentDevice { device: Device; location_name: string; restaurant_name: string; tenant_id: Uuid; location: ServiceSettings & { business_type: BusinessType }; }

export interface MenuCategory { id: Uuid; menu_id: Uuid; name: string; description: string | null; color: string | null; sort_order: number; is_active: boolean; product_ids: Uuid[]; sales_class: SalesClass; }
export interface Menu { id: Uuid; restaurant_id: Uuid; name: string; description: string | null; is_active: boolean; sort_order: number; location_ids: Uuid[]; categories: MenuCategory[]; }

export interface Variant { id?: Uuid; name: string; price_cents: number; is_default: boolean; is_active: boolean; sort_order?: number; }
export interface LocationOverride { location_id: Uuid; price_cents: number | null; is_available: boolean; }
export interface Product {
  id: Uuid; restaurant_id: Uuid; tax_category_id: Uuid; name: string; short_name: string | null; description: string | null;
  sku: string | null; base_price_cents: number; image_url: string | null; color: string | null; is_active: boolean;
  is_quick_access: boolean; allergens: string[]; dietary_tags: string[]; sort_order: number; variants: Variant[];
  modifier_group_ids: Uuid[]; location_overrides: LocationOverride[]; category_ids: Uuid[];
  sales_class: SalesClass | null;
}
export interface Modifier {
  id?: Uuid; name: string; price_delta_cents: number; is_default: boolean; is_active: boolean;
  product_id?: Uuid | null;  // meal deals: the item this choice makes
}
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
  status: ItemStatus; sent_at: string | null; voided_at: string | null; void_reason: string | null; void_code?: string | null; created_at: string;
  modifiers: { id: Uuid; modifier_id: Uuid | null; group_name: string; name: string; price_delta_cents: number }[];
  gift_card_id?: Uuid | null;
}
export type FulfillmentStatus = 'none' | 'in_kitchen' | 'ready' | 'picked_up';
export interface Order {
  id: Uuid; location_id: Uuid; order_number: number; client_order_id: string | null; channel: OrderChannel; status: OrderStatus;
  payment_status: string; table_id: Uuid | null; server_employee_id: Uuid | null; created_by_employee_id: Uuid | null;
  customer_name: string | null; customer_phone: string | null; guest_count: number | null; notes: string | null;
  dine_option?: 'here' | 'to_go' | null;
  discount_type: 'percent' | 'amount' | null; discount_value: string | null; discount_reason: string | null;
  subtotal_cents: number; discount_cents: number; tax_cents: number; total_cents: number; paid_cents: number; tip_cents: number;
  refunded_cents: number; balance_due_cents: number; gift_card_cents?: number;
  fulfillment_status: FulfillmentStatus; is_rush: boolean; ready_at: string | null; picked_up_at: string | null;
  customer_id?: Uuid | null; loyalty_reward?: boolean; promo_code_id?: Uuid | null;
  opened_at: string; closed_at: string | null; voided_at: string | null; void_reason: string | null; version: number; updated_at: string;
  items: OrderItem[]; taxes: { tax_rate_id: Uuid | null; name: string; rate_percent: string; taxable_cents: number; amount_cents: number }[];
}
export interface OrderSummary {
  id: Uuid; location_id: Uuid; order_number: number; channel: OrderChannel; status: OrderStatus; payment_status: string;
  table_id: Uuid | null; server_employee_id: Uuid | null; customer_name: string | null; guest_count: number | null;
  total_cents: number; paid_cents: number; tip_cents: number; item_count: number;
  fulfillment_status: FulfillmentStatus; is_rush: boolean; ready_at: string | null; opened_at: string; closed_at: string | null; updated_at: string;
}
export interface Page<T> { items: T[]; total: number; }
export interface AuditEntry { id: Uuid; actor_employee_id: Uuid | null; actor_device_id: Uuid | null; location_id: Uuid | null; action: string; entity_type: string | null; entity_id: Uuid | null; data: Record<string, unknown> | null; ip_address: string | null; created_at: string; }

export const PROVINCES: Record<string, string> = {
  AB: 'Alberta', BC: 'British Columbia', MB: 'Manitoba', NB: 'New Brunswick', NL: 'Newfoundland and Labrador',
  NS: 'Nova Scotia', NT: 'Northwest Territories', NU: 'Nunavut', ON: 'Ontario', PE: 'Prince Edward Island',
  QC: 'Quebec', SK: 'Saskatchewan', YT: 'Yukon',
};

// ---------- payments (Phase 2) ----------
export type PaymentMethod = 'cash' | 'card_present' | 'card_online' | 'gift_card';
export type PaymentState = 'pending' | 'processing' | 'succeeded' | 'failed' | 'canceled';
export interface Refund {
  id: Uuid; payment_id: Uuid; amount_cents: number; state: 'pending' | 'succeeded' | 'failed' | 'canceled'; reason: string;
  provider_ref: string | null; failure_code: string | null; failure_message: string | null; employee_id: Uuid | null;
  approved_by_employee_id: Uuid | null; created_at: string; succeeded_at: string | null;
}
export interface Payment {
  id: Uuid; order_id: Uuid; location_id: Uuid; method: PaymentMethod; state: PaymentState; currency: string;
  amount_cents: number; tip_cents: number; refunded_cents: number; tendered_cents: number | null; change_cents: number | null; rounding_cents?: number; cash_cents?: number | null;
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
  order: { id: Uuid; number: number; channel: OrderChannel; status: OrderStatus; opened_at: string; closed_at: string | null; guest_count: number | null; table_id: Uuid | null; customer_name?: string | null; dine_option?: 'here' | 'to_go' | null };
  items: { name: string; variant_name: string | null; quantity: number; modifiers: string[]; line_total_cents: number }[];
  subtotal_cents: number; discount_cents: number; discount_reason: string | null;
  taxes: { name: string; rate_percent: string; amount_cents: number }[];
  total_cents: number; tip_cents: number; paid_cents: number; refunded_cents: number; balance_due_cents: number;
  payments: { method: PaymentMethod; amount_cents: number; tip_cents: number; tendered_cents: number | null; change_cents: number | null; rounding_cents?: number; cash_cents?: number | null;
    card_brand: string | null; card_last4: string | null; card_network: string | null; wallet: string | null; entry_mode: string | null;
    receipt: Record<string, string> | null; refunded_cents: number; split_label: string | null; at: string }[];
}

export function paymentLabel(p: { method: PaymentMethod; card_brand: string | null; card_last4: string | null; card_network?: string | null; wallet?: string | null }): string {
  if (p.method === 'cash') return 'Cash';
  if (p.method === 'gift_card') return `Gift card ···${p.card_last4 ?? ''}`;
  const brand = p.card_network === 'interac' ? 'Interac' : (p.card_brand ?? 'Card');
  const nice = brand.charAt(0).toUpperCase() + brand.slice(1);
  const wallet = p.wallet ? ` (${p.wallet.replace('_', ' ')})` : '';
  return p.card_last4 ? `${nice} •••• ${p.card_last4}${wallet}` : `${nice}${wallet}`;
}

// ---------- kitchen (Phase 3) ----------
export type StationKind = 'grill' | 'fryer' | 'pantry' | 'beverage' | 'dessert' | 'general';
export const STATION_KINDS: { value: StationKind; label: string; icon: string }[] = [
  { value: 'grill', label: 'Grill', icon: 'bi-fire' }, { value: 'fryer', label: 'Fryer', icon: 'bi-droplet-half' },
  { value: 'pantry', label: 'Pantry / cold', icon: 'bi-snow' }, { value: 'beverage', label: 'Beverage', icon: 'bi-cup-straw' },
  { value: 'dessert', label: 'Dessert', icon: 'bi-cake2' }, { value: 'general', label: 'General preparation', icon: 'bi-egg-fried' },
];
export interface KitchenStation {
  id: Uuid; location_id: Uuid; name: string; kind: StationKind; color: string | null; sort_order: number; is_active: boolean;
  is_default: boolean; printer_id: Uuid | null; label_printer_id?: Uuid | null;  // cup labels (cafés)
}
export interface KitchenSettings {
  location_id: Uuid; warn_after_minutes: number; late_after_minutes: number; board_show_names: boolean; board_clear_minutes: number;
  /** Bump bar layout shared by all kitchen screens at the location; null: built-in default. */
  bump_keys?: Record<string, string[]> | null; bump_keys_updated_at?: string | null; bump_keys_updated_by?: string | null;
}
export interface KitchenRoute { product_id: Uuid | null; category_id: Uuid | null; station_id: Uuid | null; }
export type TicketStatus = 'new' | 'preparing' | 'done' | 'voided';
export interface TicketItem {
  id: Uuid; order_item_id: Uuid | null; name: string; variant_name: string | null; quantity: number; modifiers: string[];
  notes: string | null; seat: number | null; course: number | null; status: 'new' | 'ready' | 'voided'; ready_at: string | null; voided_at: string | null;
}
export interface KitchenTicket {
  id: Uuid; order_id: Uuid; station_id: Uuid | null; station_name: string; order_number: number; fire_number: number;
  channel: OrderChannel; table_label: string | null; customer_name: string | null; dine_option?: 'here' | 'to_go' | null; server_name: string | null; order_notes: string | null;
  status: TicketStatus; priority: boolean; fired_at: string; started_at: string | null; done_at: string | null; voided_at: string | null;
  recall_count: number; items: TicketItem[];
}
/** One order on the expo screen with every station's ticket for it. */
export interface ExpoOrder {
  order_id: Uuid; order_number: number; channel: OrderChannel; table_label: string | null; customer_name: string | null; dine_option?: 'here' | 'to_go' | null;
  server_name: string | null; order_notes: string | null; is_rush: boolean; fulfillment_status: FulfillmentStatus;
  first_fired_at: string; ready_at: string | null; picked_up_at: string | null; tickets: KitchenTicket[];
}
/** Takeout screen lanes: takeout rung in at the POS, online pickup, delivery. */
export type TakeoutLane = 'counter' | 'online' | 'delivery' | 'catering';
export interface TakeoutOrder extends ExpoOrder {
  lane: TakeoutLane; fulfillment_type: 'pickup' | 'delivery' | 'table' | null; scheduled_for: string | null; promised_at: string | null;
  balance_due_cents: number;
  delivery: { provider: 'own' | 'uber_direct' | 'doordash_drive'; status: string; courier_name: string | null; pickup_eta: string | null } | null;
}
export interface UpcomingOrder {
  order_id: Uuid; order_number: number; lane: TakeoutLane; customer_name: string | null; fire_at: string | null;
  promised_at: string | null; item_count: number;
}
export interface TakeoutBoardData { orders: TakeoutOrder[]; upcoming: UpcomingOrder[]; }
export interface KdsConfig {
  device_id: Uuid; device_name: string; device_role: 'kds' | 'expo' | 'takeout'; location_id: Uuid; location_name: string; timezone: string;
  stations: KitchenStation[]; settings: KitchenSettings; server_time: string;
}
export interface BoardEntry { order_number: number; name: string | null; ready_at: string | null; }
export interface ReadyOrder { order_id: Uuid; order_number: number; channel: OrderChannel; customer_name: string | null; table_id: Uuid | null; ready_at: string | null; }
export interface Board { location_name: string; preparing: BoardEntry[]; ready: BoardEntry[]; server_time: string; }
export type PrinterProtocol = 'star_cloudprnt' | 'epson_sdp' | 'terminal';
export type PrinterCommandSet = 'escpos' | 'starprnt';
export interface KitchenPrinter {
  id: Uuid; location_id: Uuid; name: string; protocol: PrinterProtocol; paper_width_mm: number; is_active: boolean;
  last_poll_at: string | null; last_status: string | null; device_mac: string | null; online: boolean; queued_jobs: number; created_at: string;
  /** Terminal printers only: the POS or kitchen screen the printer is plugged into or paired with. */
  relay_device_id: Uuid | null; command_set: PrinterCommandSet;
}
/** Connection details; the credential fields are null for terminal printers, which have none. */
export interface PrinterSetup {
  printer: KitchenPrinter; server_url: string | null; username: string | null; password: string | null; poll_interval_seconds: number | null;
}
export interface PrintJob { id: Uuid; printer_id: Uuid; ticket_id: Uuid | null; kind: 'ticket' | 'void' | 'reprint' | 'test'; status: 'queued' | 'printing' | 'done' | 'failed'; attempts: number; created_at: string; claimed_at: string | null; finished_at: string | null; result: string | null; }
export interface PerfRow { key: string; label: string; tickets: number; items: number; avg_seconds: number | null; p90_seconds: number | null; late: number; }
export interface KitchenPerformance {
  location_id: Uuid; since: string; until: string; late_after_minutes: number; total: PerfRow; stations: PerfRow[]; hours: PerfRow[];
  products: PerfRow[]; open_tickets: number; open_late: number;
}

export const CHANNEL_LABEL: Record<OrderChannel, string> = {
  dine_in: 'Dine-in', takeout: 'Takeout', delivery: 'Delivery', online: 'Online', qr: 'QR', catering: 'Catering',
};
export function fulfillmentBadge(s: FulfillmentStatus): { label: string; cls: string } | null {
  return {
    none: null, in_kitchen: { label: 'In kitchen', cls: 'text-bg-info' }, ready: { label: 'Ready', cls: 'text-bg-success' },
    picked_up: { label: 'Picked up', cls: 'text-bg-light border' },
  }[s];
}
export function minutesSeconds(totalSeconds: number | null): string {
  if (totalSeconds === null || totalSeconds === undefined) return '—';
  const s = Math.max(0, Math.round(totalSeconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

// ---------- online ordering (Phase 4) ----------
export interface OnlineDelivery {
  id: Uuid; order_id: Uuid; provider: 'own' | 'uber_direct' | 'doordash_drive'; status: 'pending' | 'requested' | 'assigned' | 'picked_up' | 'delivered' | 'canceled' | 'failed';
  provider_status: string | null; fee_cents: number | null; tracking_url: string | null; courier_name: string | null; courier_phone: string | null;
  pickup_eta: string | null; dropoff_eta: string | null; failure_reason: string | null; updated_at: string;
}
export interface OnlineOrder extends OrderSummary {
  online_state: 'awaiting_payment' | 'received' | 'accepted' | 'rejected' | 'canceled' | null; fulfillment_type: 'pickup' | 'delivery' | 'table' | null;
  scheduled_for: string | null; promised_at: string | null; fire_at: string | null; customer_email: string | null; customer_phone: string | null;
  payment_choice: string | null; reject_reason: string | null; delivery_address: Record<string, string> | null; delivery: OnlineDelivery | null;
}
export interface AssistanceRequest { id: Uuid; table_id: Uuid; table_label: string; kind: 'server' | 'bill' | 'other'; note: string | null; status: 'open' | 'done'; created_at: string; }

// ---------- gift cards (cafés) ----------
export interface GiftCard {
  id: Uuid; last4: string; status: 'active' | 'disabled' | 'pending'; initial_cents: number; balance_cents: number;
  location_id: Uuid; location_name: string | null; order_id: Uuid | null; created_at: string; activated_at: string | null; note: string | null;
}
export interface GiftCardEvent {
  id: Uuid; kind: string; amount_cents: number; balance_after_cents: number; location_id: Uuid | null; order_id: Uuid | null;
  payment_id: Uuid | null; note: string | null; created_at: string;
}
export interface GiftCardList { cards: GiftCard[]; outstanding_cents: number; active_count: number; sold_cents: number; redeemed_cents: number; }
