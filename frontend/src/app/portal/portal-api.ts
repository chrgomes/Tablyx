import { HttpClient, HttpHeaders } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { API_BASE, toApiError } from '../core/api';
import { PosMenu } from '../core/models';

// ---------- types (mirror backend app/modules/online/schemas.py) ----------
export type Fulfillment = 'pickup' | 'delivery';
export interface StripeConfig { publishable_key: string; account: string; }
export interface PublicStore {
  slug: string; name: string; restaurant_name: string; description: string | null; brand_color: string | null;
  logo_url: string | null; hero_image_url: string | null; address: string; phone: string | null; timezone: string;
  hours: Record<string, string[][]>; is_open: boolean; accepting_orders: boolean; paused_until: string | null;
  pickup_enabled: boolean; delivery_enabled: boolean; delivery_fee_cents: number; delivery_min_subtotal_cents: number;
  delivery_postal_prefixes: string[]; prep_minutes: number; delivery_minutes: number; courier_delivery: boolean; pay_online: boolean;
  pay_in_store: boolean; tips_online: boolean; tip_percentages: number[]; stripe: StripeConfig | null;
  /** A food truck: ordering follows its stops (quick service part 2); the weekly hours are not used. */
  stops_mode?: boolean; current_stop?: PublicStop | null; upcoming_stops?: PublicStop[]; pickup_address?: string | null;
}
export interface PublicStop { id: string; place_name: string; address: string | null; notes: string | null; starts_at: string; ends_at: string; }
export interface CartItem {
  key: string; product_id: string; variant_id: string | null; quantity: number; notes: string | null;
  modifiers: { modifier_id: string }[]; name: string; detail: string; unit_cents: number;
}
export interface QuoteLine { product_id: string; name: string; variant_name: string | null; modifiers: string[]; quantity: number; unit_price_cents: number; line_total_cents: number; }
export interface Quote {
  lines: QuoteLine[]; subtotal_cents: number; discount_cents: number; discount_label: string | null; delivery_fee_cents: number;
  tax_cents: number; taxes: { name: string; amount_cents: number }[]; tip_cents: number; total_cents: number; charge_cents: number;
  promo_error: string | null; delivery_error: string | null;
  reward_error?: string | null; reward_applied?: boolean;
  loyalty?: { name: string; stamps: number; stamps_required: number; rewards_available: number; reward_label: string } | null;
}
export interface Slots { asap: string | null; days: { date: string; times: string[] }[]; }
export interface TrackItem { name: string; variant_name: string | null; quantity: number; modifiers: string[]; notes: string | null; line_total_cents: number; }
export interface Track {
  order_number: number; store_slug: string; store_name: string; store_phone: string | null; fulfillment_type: Fulfillment | 'table' | null;
  online_state: string | null; status: string; stage: string; payment_status: string; payment_choice: string | null;
  fulfillment_status: string; scheduled_for: string | null; promised_at: string | null; ready_at: string | null;
  customer_name: string | null; delivery_address: Record<string, string> | null; pickup_address?: string | null; reject_reason: string | null; items: TrackItem[];
  subtotal_cents: number; discount_cents: number; delivery_fee_cents: number; tax_cents: number; tip_cents: number; total_cents: number;
  paid_cents: number; balance_due_cents: number; created_at: string; can_cancel: boolean; can_pay: boolean;
  delivery: { provider: string; status: string; tracking_url: string | null; courier_name: string | null; dropoff_eta: string | null } | null;
}
export interface PaymentStart { client_secret: string; publishable_key: string; account: string; amount_cents: number; }
export interface CheckoutResult { tracking_token: string; order: Track; payment: PaymentStart | null; payment_error: string | null; }
export interface CustomerProfile {
  id: string; email: string; first_name: string; last_name: string | null; phone: string | null; marketing_opt_in: boolean;
  default_address: Record<string, string> | null; created_at: string;
}
export interface HistoryOrder {
  order_number: number; store_slug: string; created_at: string; fulfillment_type: string | null; stage: string; total_cents: number;
  item_summary: string; tracking_token: string; reorder: { product_id: string; variant_id: string | null; quantity: number; notes: string | null; modifiers: { modifier_id: string }[] }[];
}

export const STAGE_LABEL: Record<string, string> = {
  payment: 'Waiting for payment', received: 'Order received', accepted: 'Accepted', preparing: 'Being prepared', ready: 'Ready for pickup',
  out_for_delivery: 'Out for delivery', completed: 'Completed', rejected: 'Declined by the restaurant', canceled: 'Cancelled',
};

/** Customer-facing API: no staff session. A signed-in customer's token (per restaurant) and a QR table's
 *  session token are sent as headers when present. */
@Injectable({ providedIn: 'root' })
export class PortalApi {
  private http = inject(HttpClient);

  private headers(extra?: Record<string, string | null | undefined>): HttpHeaders {
    let h = new HttpHeaders();
    for (const [k, v] of Object.entries(extra ?? {})) if (v) h = h.set(k, v);
    return h;
  }

  async get<T>(path: string, headers?: Record<string, string | null | undefined>, params?: Record<string, string>): Promise<T> {
    try { return await firstValueFrom(this.http.get<T>(`${API_BASE}/public${path}`, { headers: this.headers(headers), params })); }
    catch (e) { throw toApiError(e); }
  }

  async post<T>(path: string, body: unknown = {}, headers?: Record<string, string | null | undefined>): Promise<T> {
    try { return await firstValueFrom(this.http.post<T>(`${API_BASE}/public${path}`, body, { headers: this.headers(headers) })); }
    catch (e) { throw toApiError(e); }
  }

  async patch<T>(path: string, body: unknown, headers?: Record<string, string | null | undefined>): Promise<T> {
    try { return await firstValueFrom(this.http.patch<T>(`${API_BASE}/public${path}`, body, { headers: this.headers(headers) })); }
    catch (e) { throw toApiError(e); }
  }
}

/** One restaurant's storefront: its details, menu, the cart (kept in this browser) and the signed-in customer. */
@Injectable({ providedIn: 'root' })
export class PortalStore {
  private api = inject(PortalApi);
  readonly slug = signal<string>('');
  readonly store = signal<PublicStore | null>(null);
  readonly menu = signal<PosMenu | null>(null);
  readonly cart = signal<CartItem[]>([]);
  readonly fulfillment = signal<Fulfillment>('pickup');
  /** A food truck: the stop the customer orders for (its menu, prices and pickup times); null: the current or next one. */
  readonly stopId = signal<string | null>(null);
  readonly stops = computed(() => { const s = this.store(); return s?.stops_mode ? [...(s.current_stop ? [s.current_stop] : []), ...(s.upcoming_stops ?? [])] : []; });
  readonly stop = computed(() => this.stops().find((x) => x.id === this.stopId()) ?? null);
  readonly customer = signal<CustomerProfile | null>(null);
  readonly token = signal<string | null>(null);
  readonly products = computed(() => new Map((this.menu()?.products ?? []).map((p) => [p.id, p])));
  readonly groups = computed(() => new Map((this.menu()?.modifier_groups ?? []).map((g) => [g.id, g])));
  readonly count = computed(() => this.cart().reduce((s, i) => s + i.quantity, 0));
  readonly subtotal = computed(() => this.cart().reduce((s, i) => s + i.unit_cents * i.quantity, 0));

  auth() { return { Authorization: this.token() ? `Bearer ${this.token()}` : null }; }

  async open(slug: string): Promise<void> {
    if (this.slug() === slug && this.store()) return;
    this.slug.set(slug);
    this.store.set(null);
    this.menu.set(null);
    this.cart.set(this.read<CartItem[]>('cart') ?? []);
    this.fulfillment.set(this.read<Fulfillment>('fulfillment') ?? 'pickup');
    this.token.set(this.read<string>('token'));
    const store = await this.api.get<PublicStore>(`/stores/${slug}`);
    this.store.set(store);
    const chosen = this.read<string>('stop');
    this.stopId.set(chosen && this.stops().some((x) => x.id === chosen) ? chosen : null);  // a stop that is over: forget it
    this.menu.set(await this.fetchMenu());
    if (!store.delivery_enabled) this.setFulfillment('pickup');
    if (!store.pickup_enabled && store.delivery_enabled) this.setFulfillment('delivery');
    // drop anything no longer on the menu
    this.cart.update((c) => c.filter((i) => this.products().has(i.product_id)));
    if (this.token()) {
      try { this.customer.set(await this.api.get<CustomerProfile>(`/stores/${slug}/account`, this.auth())); }
      catch { this.signOut(); }
    }
  }

  private key(k: string) { return `portal.${this.slug()}.${k}`; }
  private read<T>(k: string): T | null { try { return JSON.parse(localStorage.getItem(this.key(k)) ?? 'null'); } catch { return null; } }
  private write(k: string, v: unknown) { if (v === null) localStorage.removeItem(this.key(k)); else localStorage.setItem(this.key(k), JSON.stringify(v)); }

  private fetchMenu() {
    const stop = this.stopId();
    return this.api.get<PosMenu>(`/stores/${this.slug()}/menu`, undefined, stop ? { stop_id: stop } : undefined);
  }

  /** Order for another stop: its menu and prices. Cart lines are repriced; those not on its menu are removed
   *  (their names are returned). */
  async chooseStop(id: string | null): Promise<string[]> {
    this.stopId.set(id);
    this.write('stop', id);
    this.menu.set(await this.fetchMenu());
    const removed: string[] = [];
    this.setCart(this.cart().flatMap((i) => {
      const l = this.line(i);
      if (!l) { removed.push(i.name); return []; }
      return [{ ...l, key: i.key }];
    }));
    return removed;
  }

  setFulfillment(f: Fulfillment) { this.fulfillment.set(f); this.write('fulfillment', f); }
  setCart(items: CartItem[]) { this.cart.set(items); this.write('cart', items); }
  add(item: Omit<CartItem, 'key'>) { this.setCart([...this.cart(), { ...item, key: crypto.randomUUID() }]); }
  setQty(key: string, q: number) { this.setCart(this.cart().flatMap((i) => i.key !== key ? [i] : q > 0 ? [{ ...i, quantity: q }] : [])); }
  clear() { this.setCart([]); }

  /** Build a cart line's display name and unit price from the menu. */
  line(choice: { product_id: string; variant_id: string | null; quantity: number; notes: string | null; modifiers: { modifier_id: string }[] }): Omit<CartItem, 'key'> | null {
    const p = this.products().get(choice.product_id);
    if (!p) return null;
    const v = p.variants.find((x) => x.id === choice.variant_id);
    const mods = p.modifier_group_ids.flatMap((g) => this.groups().get(g)?.modifiers ?? []).filter((m) => choice.modifiers.some((c) => c.modifier_id === m.id));
    const unit = Math.max((v?.price_cents ?? p.price_cents) + mods.reduce((s, m) => s + m.price_delta_cents, 0), 0);
    return { ...choice, name: p.name, unit_cents: unit, detail: [v?.name, ...mods.map((m) => m.name), choice.notes].filter(Boolean).join(' · ') };
  }

  signIn(token: string, c: CustomerProfile) { this.token.set(token); this.customer.set(c); this.write('token', token); }
  signOut() { this.token.set(null); this.customer.set(null); this.write('token', null); }

  cartPayload() {
    return this.cart().map((i) => ({ product_id: i.product_id, variant_id: i.variant_id, quantity: i.quantity, notes: i.notes, modifiers: i.modifiers }));
  }
}
