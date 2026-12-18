import { DatePipe } from '@angular/common';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { Api } from '../core/api';
import { LiveEvents } from '../core/live-events';
import { PosSession } from '../core/pos-session';
import { OnlineOrder, fulfillmentBadge } from '../core/models';
import { Modal } from '../shared/modal';
import { MoneyPipe } from '../shared/money';
import { Toasts } from '../shared/toast';

type View = 'active' | 'scheduled' | 'done';
const COURIER: Record<string, string> = { own: 'Own driver', uber_direct: 'Uber Direct', doordash_drive: 'DoorDash' };

/** Incoming customer orders (web, phone, delivery): accept or reject, follow deliveries. */
@Component({
  selector: 'app-pos-online',
  imports: [DatePipe, MoneyPipe, FormsModule, Modal],
  template: `
    <div class="h-100 d-flex flex-column">
      <div class="d-flex align-items-center gap-2 p-2 border-bottom bg-body-tertiary">
        <div class="btn-group">
          @for (v of views; track v.key) {
            <button class="btn" [class]="view() === v.key ? 'btn-primary' : 'btn-outline-primary'" (click)="setView(v.key)" [attr.data-test]="'online-' + v.key">{{ v.label }}</button>
          }
        </div>
        <span class="me-auto"></span>
        <button class="btn btn-outline-warning" (click)="pause()" data-test="pause-online"><i class="bi bi-pause-circle me-1"></i>Pause 30 min</button>
        <button class="btn btn-outline-secondary" (click)="resume()">Resume</button>
        <button class="btn btn-outline-secondary" (click)="load()" aria-label="Refresh"><i class="bi bi-arrow-clockwise"></i></button>
      </div>
      <div class="flex-grow-1 overflow-auto p-2">
        <div class="row g-2">
          @for (o of orders(); track o.id) {
            <div class="col-md-6 col-xl-4">
              <div class="card h-100" [class.border-danger]="o.online_state === 'received'" [class.border-3]="o.online_state === 'received'" [attr.data-test]="'online-order-' + o.order_number">
                <div class="card-body">
                  <div class="d-flex align-items-start mb-1">
                    <div class="me-auto"><span class="fw-bold fs-5">#{{ o.order_number }}</span>
                      <span class="badge ms-1" [class]="o.fulfillment_type === 'delivery' ? 'text-bg-info' : 'text-bg-secondary'">{{ o.fulfillment_type === 'delivery' ? 'Delivery' : 'Pickup' }}</span>
                      @if (o.online_state === 'received') { <span class="badge text-bg-danger ms-1">New</span> }
                      @if (o.online_state === 'accepted') { @if (fb(o); as f) { <span class="badge ms-1" [class]="f.cls">{{ f.label }}</span> } @else if (o.fire_at) { <span class="badge text-bg-light ms-1">Scheduled</span> } }
                      @if (o.online_state === 'rejected') { <span class="badge text-bg-dark ms-1">Rejected</span> }
                      @if (o.online_state === 'canceled') { <span class="badge text-bg-dark ms-1">Cancelled</span> }</div>
                    <div class="text-end"><div class="fw-semibold">{{ o.total_cents | money }}</div>
                      <div class="small" [class]="o.payment_status === 'paid' ? 'text-success' : 'text-warning'">{{ o.payment_status === 'paid' ? 'Paid online' : 'Pay ' + (o.fulfillment_type === 'delivery' ? 'driver' : 'at pickup') }}</div></div>
                  </div>
                  <div>{{ o.customer_name }} @if (o.customer_phone) { · <a [href]="'tel:' + o.customer_phone">{{ o.customer_phone }}</a> }</div>
                  <div class="small text-secondary">{{ o.item_count }} item(s) ·
                    {{ o.scheduled_for ? 'For ' : 'ASAP · ' }}{{ (o.promised_at || o.scheduled_for) | date: 'EEE h:mm a' }}
                    @if (o.fire_at) { · kitchen at {{ o.fire_at | date: 'h:mm a' }} }</div>
                  @if (o.delivery_address; as a) { <div class="small"><i class="bi bi-geo-alt me-1"></i>{{ a['line1'] }}@if (a['line2']) {, {{ a['line2'] }}}, {{ a['city'] }} {{ a['postal_code'] }}
                    @if (a['instructions']) { <div class="text-secondary">{{ a['instructions'] }}</div> }</div> }
                  @if (o.delivery; as d) {
                    <div class="small mt-1 p-1 rounded bg-body-tertiary"><i class="bi bi-truck me-1"></i>{{ courier(d.provider) }}: <strong>{{ d.status.replace('_', ' ') }}</strong>
                      @if (d.courier_name) { · {{ d.courier_name }} } @if (d.pickup_eta) { · pickup {{ d.pickup_eta | date: 'h:mm a' }} }
                      @if (d.failure_reason) { <div class="text-danger">{{ d.failure_reason }}</div> }</div>
                  }
                </div>
                <div class="card-footer d-flex flex-wrap gap-1">
                  <button class="btn btn-sm btn-outline-secondary" (click)="open(o)">Open</button>
                  @if (o.online_state === 'received') {
                    <button class="btn btn-success" (click)="acceptOpen.set(o)" data-test="accept">Accept</button>
                    <button class="btn btn-outline-danger" (click)="rejecting.set(o); reason = ''" data-test="reject">Reject</button>
                  }
                  @if (o.online_state === 'accepted' && o.fire_at) { <button class="btn btn-sm btn-outline-primary" (click)="act(o, 'fire-now')">Start now</button> }
                  @if (o.online_state === 'accepted' && o.delivery; as d) {
                    @if (d.provider === 'own') {
                      @if (d.status === 'pending') { <button class="btn btn-sm btn-primary" (click)="act(o, 'delivery/status', { status: 'picked_up' })" data-test="out-for-delivery">Out for delivery</button> }
                      @if (d.status === 'picked_up') { <button class="btn btn-sm btn-success" (click)="act(o, 'delivery/status', { status: 'delivered' })" data-test="delivered">Delivered</button> }
                    } @else {
                      @if (d.status === 'failed' || d.status === 'canceled') {
                        <button class="btn btn-sm btn-primary" (click)="act(o, 'delivery/retry')">Request courier again</button>
                        <button class="btn btn-sm btn-outline-secondary" (click)="act(o, 'delivery/own')">Deliver ourselves</button>
                      } @else if (d.status !== 'delivered') {
                        <button class="btn btn-sm btn-outline-secondary" (click)="act(o, 'delivery/sync')">Refresh</button>
                        @if (d.status !== 'picked_up') { <button class="btn btn-sm btn-outline-danger" (click)="act(o, 'delivery/cancel')">Cancel courier</button> }
                      }
                      @if (d.tracking_url) { <a class="btn btn-sm btn-link" [href]="d.tracking_url" target="_blank" rel="noopener">Track</a> }
                    }
                  }
                </div>
              </div>
            </div>
          } @empty { <p class="text-secondary p-3">{{ view() === 'active' ? 'No online orders right now.' : 'Nothing here.' }}</p> }
        </div>
      </div>
    </div>
    @if (acceptOpen(); as o) {
      <app-modal [title]="'Accept #' + o.order_number" size="sm" (closed)="acceptOpen.set(null)">
        @if (o.scheduled_for) { <p>Scheduled for {{ o.scheduled_for | date: 'EEE h:mm a' }}. It goes to the kitchen in time.</p>
          <button class="btn btn-success btn-lg w-100" (click)="accept(o, null)" data-test="accept-confirm">Accept</button>
        } @else {
          <p class="mb-2">Ready in how many minutes?</p>
          <div class="d-grid gap-2" style="grid-template-columns: repeat(3, 1fr)">
            @for (m of [10, 15, 20, 30, 45, 60]; track m) { <button class="btn btn-outline-success btn-lg" (click)="accept(o, m)" [attr.data-test]="'accept-' + m">{{ m }}</button> }
          </div>
        }
      </app-modal>
    }
    @if (rejecting(); as o) {
      <app-modal [title]="'Reject #' + o.order_number" size="sm" (closed)="rejecting.set(null)">
        <p class="small">The customer is told, and any online payment is refunded in full.</p>
        <div class="d-grid gap-1 mb-2">
          @for (r of reasons; track r) { <button class="btn btn-outline-secondary" (click)="reason = r">{{ r }}</button> }
        </div>
        <input class="form-control" [(ngModel)]="reason" placeholder="Reason" maxlength="200" data-test="reject-reason">
        <div footer><button class="btn btn-secondary" (click)="rejecting.set(null)">Back</button>
          <button class="btn btn-danger ms-2" [disabled]="reason.trim().length < 2" (click)="reject(o)" data-test="reject-confirm">Reject order</button></div>
      </app-modal>
    }`,
})
export class PosOnlineOrders {
  private api = inject(Api).pos;
  private toasts = inject(Toasts);
  private router = inject(Router);
  views: { key: View; label: string }[] = [{ key: 'active', label: 'Active' }, { key: 'scheduled', label: 'Scheduled' }, { key: 'done', label: 'Done today' }];
  reasons = ['Too busy right now', 'Item unavailable', 'Closing soon', 'Outside delivery area'];
  view = signal<View>('active');
  orders = signal<OnlineOrder[]>([]);
  acceptOpen = signal<OnlineOrder | null>(null);
  rejecting = signal<OnlineOrder | null>(null);
  reason = '';

  constructor() { inject(LiveEvents).on('orders', () => this.load(), inject(DestroyRef), 20_000); }
  ngOnInit() { this.load(); }

  setView(v: View) { this.view.set(v); this.load(); }
  courier(p: string) { return COURIER[p] ?? p; }
  fb(o: OnlineOrder) { return fulfillmentBadge(o.fulfillment_status); }

  async load() {
    try { this.orders.set(await this.api.get<OnlineOrder[]>('/online-orders', { view: this.view() })); }
    catch (e) { this.toasts.error(e); }
  }

  open(o: OnlineOrder) { this.router.navigate(['/pos/order', o.id]); }

  async accept(o: OnlineOrder, minutes: number | null) {
    this.acceptOpen.set(null);
    try { await this.api.post(`/online-orders/${o.id}/accept`, { prep_minutes: minutes }); this.toasts.success(`#${o.order_number} accepted`); }
    catch (e) { this.toasts.error(e); }
    this.load();
  }

  async reject(o: OnlineOrder) {
    this.rejecting.set(null);
    try { await this.api.post(`/online-orders/${o.id}/reject`, { reason: this.reason.trim() }); this.toasts.show(`#${o.order_number} rejected`, 'warning'); }
    catch (e) { this.toasts.error(e); }
    this.load();
  }

  async act(o: OnlineOrder, path: string, body: unknown = {}) {
    try { await this.api.post(`/online-orders/${o.id}/${path}`, body); }
    catch (e) { this.toasts.error(e); }
    this.load();
  }

  async pause() {
    const until = new Date(Date.now() + 30 * 60_000).toISOString();
    try { await this.api.post(`/locations/${this.locationId()}/storefront/pause?until=${encodeURIComponent(until)}`); this.toasts.show('Online orders paused for 30 minutes', 'warning'); }
    catch (e) { this.toasts.error(e); }
  }

  async resume() {
    try { await this.api.post(`/locations/${this.locationId()}/storefront/pause`); this.toasts.success('Taking online orders'); }
    catch (e) { this.toasts.error(e); }
  }

  private session = inject(PosSession);
  private locationId() { return this.session.device()?.device.location_id ?? ''; }
}
