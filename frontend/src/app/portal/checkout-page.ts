import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { toApiError } from '../core/api';
import { MoneyPipe, toCents } from '../shared/money';
import { CheckoutResult, PortalApi, PortalStore, Quote, Slots } from './portal-api';
import { StripePay } from './stripe-pay';

const PROVINCES = ['AB', 'BC', 'MB', 'NB', 'NL', 'NS', 'NT', 'NU', 'ON', 'PE', 'QC', 'SK', 'YT'];

/** Checkout: when, who, where, promo, tip and how to pay. Prices always come from the server's quote. */
@Component({
  selector: 'app-portal-checkout',
  imports: [FormsModule, MoneyPipe, RouterLink, DatePipe, StripePay],
  template: `
    @let s = p.store()!;
    <div class="container py-3" style="max-width: 960px">
      <a [routerLink]="['/order', s.slug]" class="small"><i class="bi bi-chevron-left"></i>Back to menu</a>
      <h1 class="h3 my-2">Checkout</h1>
      @if (!p.count() && !placed()) {
        <p class="text-secondary">Your order is empty. <a [routerLink]="['/order', s.slug]">Browse the menu</a></p>
      } @else if (placed(); as r) {
        <div class="row justify-content-center"><div class="col-md-7">
          <div class="card shadow-sm"><div class="card-body">
            <h2 class="h5">Pay for order #{{ r.order.order_number }}</h2>
            <p class="small text-secondary">Your order is saved. It goes to the restaurant once the payment is done.</p>
            <app-stripe-pay [payment]="r.payment!" [returnUrl]="trackUrl(r.tracking_token)" [email]="email" (paid)="toTracking(r.tracking_token)" />
            <a class="btn btn-link w-100 mt-2" [routerLink]="['/order', s.slug, 'track', r.tracking_token]">Pay later from the order page</a>
          </div></div>
        </div></div>
      } @else {
        <div class="row g-4">
          <div class="col-md-7">
            <section class="card mb-3"><div class="card-body">
              <h2 class="h6">How</h2>
              <div class="btn-group mb-3">
                @if (s.pickup_enabled) { <button class="btn" [class]="p.fulfillment() === 'pickup' ? 'btn-brand' : 'btn-outline-secondary'" (click)="setMode('pickup')">Pickup</button> }
                @if (s.delivery_enabled) { <button class="btn" [class]="p.fulfillment() === 'delivery' ? 'btn-brand' : 'btn-outline-secondary'" (click)="setMode('delivery')" data-test="co-delivery">Delivery</button> }
              </div>
              @if (s.stops_mode && p.fulfillment() === 'pickup') {
                <p class="small mb-3" data-test="co-stop"><i class="bi bi-geo-alt me-1"></i>@if (p.stop(); as st) { For our stop at <strong>{{ st.place_name }}</strong>@if (st.address) {, {{ st.address }}}: choose a time while we're there. }
                  @else if (s.current_stop) { Pick up at <strong>{{ s.pickup_address }}</strong>. An order for a later time is picked up at the stop we're at then. }
                  @else { We're not parked right now: choose a time at one of our next stops. An order is picked up at the stop we're at then. }</p>
              }
              <h2 class="h6">When</h2>
              <select class="form-select" [(ngModel)]="when" name="when" data-test="when" aria-label="Pickup or delivery time">
                @if (slots()?.asap) { <option value="">As soon as possible (about {{ slots()!.asap | date: 'shortTime' }})</option> }
                @for (d of slots()?.days ?? []; track d.date) {
                  <optgroup [label]="(d.date | date: 'EEEE, MMM d') ?? ''">
                    @for (t of d.times; track t) { <option [value]="t">{{ t | date: 'shortTime' }}</option> }
                  </optgroup>
                }
              </select>
              @if (slots() && !slots()!.asap && !slotCount()) { <div class="text-danger small mt-1">No times are available right now.</div> }
            </div></section>

            <section class="card mb-3"><div class="card-body">
              <h2 class="h6">Your details</h2>
              <div class="row g-2">
                <div class="col-sm-6"><label class="form-label small" for="cn">Name</label><input id="cn" class="form-control" [(ngModel)]="name" name="name" autocomplete="name" data-test="co-name"></div>
                <div class="col-sm-6"><label class="form-label small" for="ce">Email</label><input id="ce" type="email" class="form-control" [(ngModel)]="email" name="email" autocomplete="email" data-test="co-email"></div>
                <div class="col-sm-6"><label class="form-label small" for="cp">Phone @if (p.fulfillment() !== 'delivery') { <span class="text-secondary">(optional)</span> }</label>
                  <input id="cp" type="tel" class="form-control" [(ngModel)]="phone" name="phone" autocomplete="tel" data-test="co-phone"></div>
                <div class="col-sm-6 d-flex align-items-end"><div class="form-check">
                  <input id="sms" type="checkbox" class="form-check-input" [(ngModel)]="sms" name="sms" [disabled]="!phone.trim()">
                  <label for="sms" class="form-check-label small">Text me order updates</label></div></div>
              </div>
            </div></section>

            @if (p.fulfillment() === 'delivery') {
              <section class="card mb-3"><div class="card-body">
                <h2 class="h6">Delivery address</h2>
                <div class="row g-2">
                  <div class="col-12"><input class="form-control" placeholder="Street address" [(ngModel)]="addr.line1" name="l1" autocomplete="address-line1" data-test="co-line1"></div>
                  <div class="col-12"><input class="form-control" placeholder="Apartment, suite, buzzer (optional)" [(ngModel)]="addr.line2" name="l2" autocomplete="address-line2"></div>
                  <div class="col-sm-5"><input class="form-control" placeholder="City" [(ngModel)]="addr.city" name="city" autocomplete="address-level2" data-test="co-city"></div>
                  <div class="col-sm-3"><select class="form-select" [(ngModel)]="addr.province" name="prov" aria-label="Province">
                    @for (pr of provinces; track pr) { <option [value]="pr">{{ pr }}</option> }</select></div>
                  <div class="col-sm-4"><input class="form-control" placeholder="Postal code" [(ngModel)]="addr.postal_code" name="pc" (change)="requote()" autocomplete="postal-code" data-test="co-postal"></div>
                  <div class="col-12"><input class="form-control" placeholder="Instructions for the driver (optional)" [(ngModel)]="addr.instructions" name="ins"></div>
                </div>
              </div></section>
            }

            <section class="card mb-3"><div class="card-body">
              <h2 class="h6">Note for the restaurant <span class="text-secondary small">(optional)</span></h2>
              <textarea class="form-control" rows="2" [(ngModel)]="notes" name="notes" maxlength="500"></textarea>
            </div></section>
          </div>

          <div class="col-md-5">
            <section class="card shadow-sm"><div class="card-body">
              <h2 class="h6">Order summary</h2>
              @if (quote(); as q) {
                @for (l of q.lines; track $index) {
                  <div class="d-flex small mb-1"><span class="me-2">{{ l.quantity }}×</span>
                    <span class="me-auto">{{ l.name }}@if (l.variant_name) { ({{ l.variant_name }}) }@if (l.modifiers.length) { <span class="text-secondary"> · {{ l.modifiers.join(', ') }}</span> }</span>
                    <span>{{ l.line_total_cents | money }}</span></div>
                }
                <hr>
                <div class="input-group input-group-sm mb-2">
                  <input class="form-control" placeholder="Promo code" [(ngModel)]="promo" name="promo" (keydown.enter)="requote()" data-test="co-promo">
                  <button class="btn btn-outline-secondary" (click)="requote()">Apply</button></div>
                @if (q.promo_error) { <div class="small text-danger mb-2">{{ q.promo_error }}</div> }
                @if (q.loyalty; as l) {
                  <div class="border rounded p-2 mb-2 small" data-test="co-loyalty">
                    <div class="d-flex align-items-center"><i class="bi bi-gift me-2 text-primary"></i><span class="me-auto fw-semibold">{{ l.name }}</span>
                      <span class="text-secondary">{{ l.stamps }} / {{ l.stamps_required }} stamps</span></div>
                    @if (l.rewards_available) {
                      <div class="form-check form-switch mt-1"><input id="co-rw" class="form-check-input" type="checkbox" [(ngModel)]="useReward" name="rw" (change)="requote()" data-test="co-use-reward">
                        <label class="form-check-label" for="co-rw">Use my {{ l.reward_label }} ({{ l.rewards_available }} available)</label></div>
                    } @else { <div class="text-secondary">Earn a stamp with every paid order.</div> }
                    @if (q.reward_error) { <div class="text-danger">{{ q.reward_error }}</div> }
                  </div>
                }
                <div class="d-flex small"><span class="me-auto">Subtotal</span><span>{{ q.subtotal_cents | money }}</span></div>
                @if (q.discount_cents) { <div class="d-flex small text-success"><span class="me-auto">{{ q.discount_label || 'Discount' }}</span><span>−{{ q.discount_cents | money }}</span></div> }
                @if (q.delivery_fee_cents) { <div class="d-flex small"><span class="me-auto">Delivery</span><span>{{ q.delivery_fee_cents | money }}</span></div> }
                @for (t of q.taxes; track t.name) { <div class="d-flex small"><span class="me-auto">{{ t.name }}</span><span>{{ t.amount_cents | money }}</span></div> }
                @if (payment === 'online' && tipsOn()) {
                  <div class="my-2"><div class="small mb-1">Tip</div>
                    <div class="btn-group btn-group-sm flex-wrap">
                      <button class="btn" [class]="tipPct() === 0 && !customTip ? 'btn-secondary' : 'btn-outline-secondary'" (click)="setTip(0)">None</button>
                      @for (pct of s.tip_percentages; track pct) {
                        <button class="btn" [class]="tipPct() === pct ? 'btn-secondary' : 'btn-outline-secondary'" (click)="setTip(pct)">{{ pct }}%</button>
                      }
                      <input class="form-control form-control-sm" style="max-width: 90px" type="number" min="0" step="0.5" placeholder="$" [(ngModel)]="customTip" (ngModelChange)="tipPct.set(-1)" name="ct" aria-label="Custom tip"></div>
                  </div>
                  @if (tipCents()) { <div class="d-flex small"><span class="me-auto">Tip</span><span>{{ tipCents() | money }}</span></div> }
                }
                <div class="d-flex fw-bold fs-5 mt-2"><span class="me-auto">Total</span><span data-test="co-total">{{ q.total_cents + (payment === 'online' ? tipCents() : 0) | money }}</span></div>
                @if (q.delivery_error) { <div class="alert alert-warning small py-2 mt-2 mb-0">{{ q.delivery_error }}</div> }
              } @else { <div class="text-center py-3"><span class="spinner-border spinner-border-sm"></span></div> }
              <hr>
              <h2 class="h6">Payment</h2>
              @if (s.pay_online) {
                <div class="form-check"><input class="form-check-input" type="radio" id="po" name="pay" value="online" [(ngModel)]="payment" data-test="pay-online">
                  <label class="form-check-label" for="po">Pay now by card / Apple Pay / Google Pay</label></div>
              }
              @if (inStoreAllowed()) {
                <div class="form-check"><input class="form-check-input" type="radio" id="pi" name="pay" value="in_store" [(ngModel)]="payment" data-test="pay-in-store">
                  <label class="form-check-label" for="pi">Pay {{ p.fulfillment() === 'delivery' ? 'the driver' : 'at pickup' }}</label></div>
              }
              @if (!s.pay_online && !inStoreAllowed()) { <div class="small text-danger">Online payment is not available right now.</div> }
              @if (error()) { <div class="alert alert-danger small py-2 mt-2 mb-0" role="alert">{{ error() }}</div> }
              <button class="btn btn-brand btn-lg w-100 mt-3" [disabled]="busy() || !canPlace()" (click)="place()" data-test="place-order">
                @if (busy()) { <span class="spinner-border spinner-border-sm me-2"></span> }{{ payment === 'online' ? 'Continue to payment' : 'Place order' }}</button>
              @if (!p.customer()) { <p class="small text-secondary mt-2 mb-0 text-center">Ordering as a guest · <a [routerLink]="['/order', s.slug, 'account']">sign in</a> to save your details</p> }
            </div></section>
          </div>
        </div>
      }
    </div>`,
})
export class PortalCheckout {
  p = inject(PortalStore);
  private api = inject(PortalApi);
  private router = inject(Router);
  provinces = PROVINCES;
  slots = signal<Slots | null>(null);
  quote = signal<Quote | null>(null);
  placed = signal<CheckoutResult | null>(null);
  busy = signal(false);
  error = signal<string | null>(null);
  tipPct = signal(0);
  when = '';
  name = ''; email = ''; phone = ''; sms = false; notes = ''; promo = ''; useReward = false; customTip: number | null = null;
  payment: 'online' | 'in_store' = 'in_store';
  addr = { line1: '', line2: '', city: '', province: 'ON', postal_code: '', instructions: '' };
  private orderKey = crypto.randomUUID();

  slotCount = computed(() => (this.slots()?.days ?? []).reduce((n, d) => n + d.times.length, 0));
  tipsOn = computed(() => !!this.p.store()?.tips_online);
  tipCents = () => this.tipPct() === -1 ? toCents(this.customTip) : Math.round((this.quote()?.subtotal_cents ?? 0) * Math.max(this.tipPct(), 0) / 100);
  inStoreAllowed = () => {
    const s = this.p.store()!;
    // courier deliveries are paid online; the restaurant's own driver can collect payment
    return s.pay_in_store && !(this.p.fulfillment() === 'delivery' && s.courier_delivery);
  };

  constructor() {
    effect(() => { if (this.p.store()) this.init(); });
  }

  private initialised = false;
  private init() {
    if (this.initialised) return;
    this.initialised = true;
    const s = this.p.store()!, c = this.p.customer();
    this.payment = s.pay_online ? 'online' : 'in_store';
    if (c) {
      this.name = [c.first_name, c.last_name].filter(Boolean).join(' ');
      this.email = c.email; this.phone = c.phone ?? '';
      if (c.default_address) this.addr = { ...this.addr, ...c.default_address };
    }
    this.addr.province = this.addr.province || 'ON';
    this.loadSlots();
    this.requote();
  }

  setMode(m: 'pickup' | 'delivery') {
    this.p.setFulfillment(m); this.when = '';
    if (!this.inStoreAllowed() && this.p.store()!.pay_online) this.payment = 'online';
    this.loadSlots(); this.requote();
  }
  setTip(pct: number) { this.tipPct.set(pct); this.customTip = null; }

  async loadSlots() {
    try { this.slots.set(await this.api.get<Slots>(`/stores/${this.p.slug()}/slots`, undefined,
      { fulfillment: this.p.fulfillment(), ...(this.p.stopId() ? { stop_id: this.p.stopId()! } : {}) })); }
    catch (e) { this.error.set(toApiError(e).message); }
  }

  async requote() {
    if (!this.p.count()) return;
    try {
      this.quote.set(await this.api.post<Quote>(`/stores/${this.p.slug()}/quote`, {
        items: this.p.cartPayload(), fulfillment: this.p.fulfillment(), promo_code: this.promo.trim() || null, use_reward: this.useReward,
        stop_id: this.p.stopId(),
        postal_code: this.p.fulfillment() === 'delivery' && this.addr.postal_code.trim() ? this.addr.postal_code.trim() : null,
      }, this.p.auth()));
    } catch (e) { this.error.set(toApiError(e).message); }
  }

  canPlace() {
    const q = this.quote();
    if (!q || q.delivery_error || (this.useReward && q.reward_error) || !this.name.trim() || !this.email.includes('@')) return false;
    if (!this.slots()?.asap && !this.when) return false;
    if (this.p.fulfillment() === 'delivery' && (!this.phone.trim() || !this.addr.line1.trim() || !this.addr.city.trim() || !this.addr.postal_code.trim())) return false;
    return this.payment === 'online' ? !!this.p.store()!.pay_online : this.inStoreAllowed();
  }

  async place() {
    this.busy.set(true);
    this.error.set(null);
    const delivery = this.p.fulfillment() === 'delivery';
    try {
      const r = await this.api.post<CheckoutResult>(`/stores/${this.p.slug()}/checkout`, {
        client_order_id: this.orderKey, items: this.p.cartPayload(), fulfillment: this.p.fulfillment(),
        promo_code: this.promo.trim() || null, use_reward: this.useReward && !!this.quote()?.reward_applied, tip_cents: this.payment === 'online' ? this.tipCents() : 0,
        scheduled_for: this.when || null, payment: this.payment, notes: this.notes.trim() || null, stop_id: this.p.stopId(),
        contact: { name: this.name.trim(), email: this.email.trim(), phone: this.phone.trim() || null, sms_updates: this.sms && !!this.phone.trim() },
        address: delivery ? { ...this.addr, line2: this.addr.line2 || null, instructions: this.addr.instructions || null } : null,
        postal_code: delivery ? this.addr.postal_code.trim() : null,
      }, this.p.auth());
      this.p.clear();
      if (r.payment) this.placed.set(r);
      else this.toTracking(r.tracking_token);
    } catch (e) {
      const err = toApiError(e);
      this.error.set(err.message);
      if (err.code === 'pay_online_required' && this.p.store()!.pay_online) this.payment = 'online';
      if (['time_unavailable', 'time_full', 'closed_now'].includes(err.code)) this.loadSlots();
    } finally {
      this.busy.set(false);
    }
  }

  trackUrl(token: string) { return `${location.origin}/order/${this.p.slug()}/track/${token}`; }
  toTracking(token: string) { this.router.navigate(['/order', this.p.slug(), 'track', token]); }
}
