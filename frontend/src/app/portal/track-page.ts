import { DatePipe } from '@angular/common';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { toApiError } from '../core/api';
import { MoneyPipe } from '../shared/money';
import { Toasts } from '../shared/toast';
import { PaymentStart, PortalApi, STAGE_LABEL, Track } from './portal-api';
import { StripePay } from './stripe-pay';

const STEPS_PICKUP = ['received', 'accepted', 'preparing', 'ready', 'completed'];
const STEPS_DELIVERY = ['received', 'accepted', 'preparing', 'out_for_delivery', 'completed'];

/** The customer's private order page (link in the confirmation message). Refreshes itself. */
@Component({
  selector: 'app-portal-track',
  imports: [DatePipe, MoneyPipe, RouterLink, StripePay],
  template: `
    <div class="container py-3" style="max-width: 720px">
      @if (error()) { <div class="alert alert-danger">{{ error() }}</div> }
      @if (t(); as o) {
        <div class="text-center mb-3">
          <div class="text-secondary small">Order #{{ o.order_number }} · {{ o.store_name }}</div>
          <h1 class="h3 mb-1" data-test="track-stage">{{ label(o.stage) }}</h1>
          @if (o.stage === 'rejected' && o.reject_reason) { <p class="text-danger mb-1">{{ o.reject_reason }}</p> }
          @if (o.paid_cents && (o.stage === 'rejected' || o.stage === 'canceled')) { <p class="small text-secondary">Your payment is being refunded to your card.</p> }
          @if (o.promised_at && active(o)) {
            <p class="mb-0">{{ o.fulfillment_type === 'delivery' ? 'Delivery' : 'Pickup' }} {{ o.scheduled_for ? 'at' : 'around' }}
              <strong>{{ o.promised_at | date: (sameDay(o.promised_at) ? 'shortTime' : 'EEE MMM d, h:mm a') }}</strong></p>
          }
        </div>
        @if (active(o)) {
          <div class="steps d-flex mb-4">
            @for (st of steps(o); track st) {
              <div class="step flex-fill text-center" [class.done]="reached(o, st)">
                <div class="dot mx-auto mb-1"></div><div class="small">{{ label(st) }}</div></div>
            }
          </div>
        }
        @if (o.delivery; as d) {
          <div class="card mb-3"><div class="card-body small">
            <i class="bi bi-truck me-1"></i>
            @if (d.courier_name) { {{ d.courier_name }} is delivering your order. } @else { Delivery status: {{ d.status.replace('_', ' ') }} }
            @if (d.dropoff_eta) { Arriving around {{ d.dropoff_eta | date: 'shortTime' }}. }
            @if (d.tracking_url) { <a [href]="d.tracking_url" target="_blank" rel="noopener">Follow the courier</a> }
          </div></div>
        }
        @if (o.can_pay) {
          <div class="card mb-3 border-warning"><div class="card-body">
            <h2 class="h6">Payment needed</h2>
            @if (pay(); as ps) {
              <app-stripe-pay [payment]="ps" [returnUrl]="here()" (paid)="paid()" />
            } @else {
              <p class="small mb-2">The restaurant receives your order once it is paid.</p>
              <button class="btn btn-success" (click)="startPay()" [disabled]="busy()" data-test="track-pay">Pay {{ o.balance_due_cents | money }}</button>
            }
          </div></div>
        }
        <div class="card mb-3"><div class="card-body">
          @for (i of o.items; track $index) {
            <div class="d-flex small mb-1"><span class="me-2">{{ i.quantity }}×</span>
              <span class="me-auto">{{ i.name }}@if (i.variant_name) { ({{ i.variant_name }}) }
                @if (i.modifiers.length) { <span class="text-secondary"> · {{ i.modifiers.join(', ') }}</span> }</span>
              <span>{{ i.line_total_cents | money }}</span></div>
          }
          <hr>
          @if (o.discount_cents) { <div class="d-flex small text-success"><span class="me-auto">Discount</span><span>−{{ o.discount_cents | money }}</span></div> }
          @if (o.delivery_fee_cents) { <div class="d-flex small"><span class="me-auto">Delivery</span><span>{{ o.delivery_fee_cents | money }}</span></div> }
          <div class="d-flex small"><span class="me-auto">Tax</span><span>{{ o.tax_cents | money }}</span></div>
          @if (o.tip_cents) { <div class="d-flex small"><span class="me-auto">Tip</span><span>{{ o.tip_cents | money }}</span></div> }
          <div class="d-flex fw-bold"><span class="me-auto">Total</span><span>{{ o.total_cents + o.tip_cents | money }}</span></div>
          <div class="small text-secondary mt-1">{{ o.payment_status === 'paid' ? 'Paid' : o.payment_choice === 'in_store' ? 'Pay ' + (o.fulfillment_type === 'delivery' ? 'on delivery' : 'at pickup') : 'Not paid yet' }}</div>
        </div></div>
        @if (o.pickup_address) { <p class="small" data-test="track-pickup"><i class="bi bi-geo-alt me-1"></i>Pick up at <strong>{{ o.pickup_address }}</strong></p> }
        @if (o.delivery_address; as a) { <p class="small text-secondary"><i class="bi bi-geo-alt me-1"></i>{{ a['line1'] }}@if (a['line2']) {, {{ a['line2'] }}}, {{ a['city'] }} {{ a['postal_code'] }}</p> }
        <div class="d-flex gap-2">
          <a class="btn btn-outline-secondary" [routerLink]="['/order', o.store_slug]">Back to menu</a>
          @if (o.store_phone) { <a class="btn btn-outline-secondary" [href]="'tel:' + o.store_phone"><i class="bi bi-telephone me-1"></i>Call</a> }
          @if (o.can_cancel) { <button class="btn btn-outline-danger ms-auto" (click)="cancel()" [disabled]="busy()" data-test="track-cancel">Cancel order</button> }
        </div>
      } @else if (!error()) { <div class="text-center py-5"><span class="spinner-border"></span></div> }
    </div>`,
  styles: `.step .dot { width: 14px; height: 14px; border-radius: 50%; background: var(--bs-secondary-bg); border: 2px solid var(--bs-border-color); }
    .step.done .dot { background: var(--brand, var(--bs-success)); border-color: var(--brand, var(--bs-success)); } .step { color: var(--bs-secondary-color); } .step.done { color: var(--bs-body-color); }`,
})
export class PortalTrack {
  private api = inject(PortalApi);
  private route = inject(ActivatedRoute);
  private toasts = inject(Toasts);
  t = signal<Track | null>(null);
  pay = signal<PaymentStart | null>(null);
  error = signal<string | null>(null);
  busy = signal(false);
  private token = '';

  constructor() {
    const timer = setInterval(() => this.load(), 10_000);
    inject(DestroyRef).onDestroy(() => clearInterval(timer));
  }

  ngOnInit() {
    this.route.paramMap.subscribe((pm) => { this.token = pm.get('token')!; this.load(); });
  }

  async load() {
    if (!this.token) return;
    try { this.t.set(await this.api.get<Track>(`/track/${this.token}`)); this.error.set(null); }
    catch (e) { if (!this.t()) this.error.set(toApiError(e).status === 404 ? 'Order not found' : toApiError(e).message); }
  }

  label(s: string) { return STAGE_LABEL[s] ?? s; }
  active(o: Track) { return !['rejected', 'canceled', 'payment'].includes(o.stage); }
  steps(o: Track) { return o.fulfillment_type === 'delivery' ? STEPS_DELIVERY : STEPS_PICKUP; }
  reached(o: Track, st: string) { const s = this.steps(o); return s.indexOf(o.stage) >= s.indexOf(st); }
  sameDay(iso: string) { return new Date(iso).toDateString() === new Date().toDateString(); }
  here() { return location.href; }

  async startPay() {
    this.busy.set(true);
    try { this.pay.set(await this.api.post<PaymentStart>(`/track/${this.token}/pay`)); }
    catch (e) { this.toasts.error(e); }
    finally { this.busy.set(false); }
  }

  paid() { this.pay.set(null); this.toasts.success('Payment received'); setTimeout(() => this.load(), 800); }

  async cancel() {
    if (!confirm('Cancel this order?')) return;
    this.busy.set(true);
    try { this.t.set(await this.api.post<Track>(`/track/${this.token}/cancel`)); }
    catch (e) { this.toasts.error(e); }
    finally { this.busy.set(false); }
  }
}
