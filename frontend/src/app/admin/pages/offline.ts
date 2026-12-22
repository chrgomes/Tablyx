import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { Order } from '../../core/models';
import { Modal } from '../../shared/modal';
import { MoneyPipe } from '../../shared/money';
import { OrderDetail } from '../../shared/order-detail';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

interface SyncLog { received_at: string; events: number; saved: number; duplicates: number; rejected: number;
  details: { id: string; type: string; code: string | null; message: string | null }[] | null; }
interface Flagged { id: string; order_number: number; customer_name: string | null; total_cents: number; closed_at: string | null;
  synced_at: string | null; sync_note: string; }
interface ReceiptEmail { id: string; order_number: number | null; to_address: string; status: string; error: string | null;
  created_at: string; sent_at: string | null; }
interface OfflineStatus { device_id: string | null; device_name: string | null; kit_issued_at: string | null; kit_valid_until: string | null;
  number_start: number | null; number_end: number | null; last_sync_at: string | null; offline_orders_7d: number;
  recent_syncs: SyncLog[]; flagged_orders: Flagged[]; receipt_emails: ReceiptEmail[]; }

/** Offline cash mode, for the owner: which tablet sells offline, when it last uploaded, sales kept with a note,
 *  and the receipt emails taken while offline. */
@Component({
  selector: 'app-offline',
  imports: [FormsModule, RouterLink, DatePipe, MoneyPipe, Modal, OrderDetail],
  template: `
    <div class="d-flex align-items-center mb-3 gap-2 flex-wrap">
      <h1 class="h3 me-auto mb-0">Offline tablet <small class="text-secondary fs-6">{{ loc()?.name }}</small></h1>
      @if (ctx.locations().length > 1) {
        <select class="form-select w-auto" [ngModel]="ctx.location()?.id" (ngModelChange)="ctx.selectLocation($event)" aria-label="Location">
          @for (l of ctx.locations(); track l.id) { <option [value]="l.id">{{ l.name }}</option> }</select>
      }
      <button class="btn btn-outline-secondary" (click)="load()" aria-label="Refresh"><i class="bi bi-arrow-clockwise"></i></button>
    </div>
    @if (loc() && !(loc()!.offline_cash && loc()!.counter_mode)) {
      <div class="alert alert-info">Offline cash mode is off for {{ loc()!.name }}. Turn it on in
        <a routerLink="/admin/locations">Locations</a> (it needs the counter flow), then choose the tablet in
        <a routerLink="/admin/devices">Devices</a>.</div>
    } @else if (st(); as s) {
      <div class="row g-3 mb-3">
        <div class="col-md-4"><div class="card h-100" data-test="offline-device"><div class="card-body">
          <div class="text-secondary small">Offline tablet</div>
          @if (s.device_name) { <div class="fs-5 fw-semibold">{{ s.device_name }}</div>
            <div class="small text-secondary">Chosen in <a routerLink="/admin/devices">Devices</a></div>
          } @else { <div class="fs-6">None chosen</div><div class="small">Pick one in <a routerLink="/admin/devices">Devices</a>.</div> }
        </div></div></div>
        <div class="col-md-4"><div class="card h-100" data-test="offline-last-sync"><div class="card-body">
          <div class="text-secondary small">Last upload</div>
          <div class="fs-5 fw-semibold">{{ s.last_sync_at ? (s.last_sync_at | date: 'MMM d, h:mm a') : 'Never' }}</div>
          <div class="small text-secondary">{{ s.offline_orders_7d }} offline sale{{ s.offline_orders_7d === 1 ? '' : 's' }} in the last 7 days</div>
        </div></div></div>
        <div class="col-md-4"><div class="card h-100" [class.border-warning]="kitState() === 'expiring'" [class.border-danger]="kitState() === 'expired'" data-test="offline-kit"><div class="card-body">
          <div class="text-secondary small">Ready to sell offline until</div>
          @if (s.kit_valid_until) {
            <div class="fs-5 fw-semibold">{{ s.kit_valid_until | date: 'EEE MMM d, h:mm a' }}</div>
            <div class="small" [class.text-danger]="kitState() === 'expired'" [class.text-secondary]="kitState() !== 'expired'">
              @if (kitState() === 'expired') { Past the 72 hours: the tablet stops offline sales until a cashier signs in online. }
              @else { Order numbers #{{ s.number_start }}–#{{ s.number_end }}. Renewed each time a cashier signs in online. }</div>
          } @else { <div class="fs-6">Not yet</div><div class="small text-secondary">A cashier signs in once on the tablet while online.</div> }
        </div></div></div>
      </div>

      <h2 class="h6 mt-4">Sales kept with a note <small class="text-secondary fw-normal">last 30 days</small></h2>
      <p class="small text-secondary mb-2">A sale made offline is always kept as charged. These had something to check: a price changed while the tablet
        was offline, the number was taken and the sale was renumbered, the totals differ, or it was sold after the 72-hour limit.</p>
      <div class="table-responsive"><table class="table table-sm align-middle" data-test="offline-flagged">
        <thead><tr><th>Order</th><th>Sold</th><th>Total</th><th>Note</th></tr></thead>
        <tbody>@for (o of s.flagged_orders; track o.id) {
          <tr><td><button class="btn btn-link p-0" (click)="open(o.id)">#{{ o.order_number }}</button>@if (o.customer_name) { <span class="text-secondary small"> {{ o.customer_name }}</span> }</td>
            <td class="text-nowrap small">{{ o.closed_at | date: 'MMM d, h:mm a' }}</td><td>{{ o.total_cents | money }}</td>
            <td class="small">{{ o.sync_note }}</td></tr>
        } @empty { <tr><td colspan="4" class="text-secondary text-center py-3">Nothing to check.</td></tr> }</tbody>
      </table></div>

      <h2 class="h6 mt-4">Receipt emails</h2>
      <p class="small text-secondary mb-2">Email addresses taken on the tablet. Each receipt goes out once its sale has uploaded.</p>
      <div class="table-responsive"><table class="table table-sm align-middle" data-test="offline-receipt-emails">
        <thead><tr><th>Order</th><th>To</th><th>Status</th><th>When</th></tr></thead>
        <tbody>@for (m of s.receipt_emails; track m.id) {
          <tr><td>{{ m.order_number ? '#' + m.order_number : '' }}</td><td>{{ m.to_address }}</td>
            <td><span class="badge" [class]="badge(m.status)">{{ label(m.status) }}</span>
              @if (m.status === 'skipped') { <div class="small text-secondary">Email isn't set up for Tablyx yet, so it wasn't sent.</div> }
              @else if (m.error) { <div class="small text-secondary">{{ m.error }}</div> }</td>
            <td class="text-nowrap small">{{ (m.sent_at ?? m.created_at) | date: 'MMM d, h:mm a' }}</td></tr>
        } @empty { <tr><td colspan="4" class="text-secondary text-center py-3">No receipt emails yet.</td></tr> }</tbody>
      </table></div>

      <h2 class="h6 mt-4">Uploads</h2>
      <div class="table-responsive"><table class="table table-sm align-middle" data-test="offline-uploads">
        <thead><tr><th>When</th><th>Saved</th><th>Already had</th><th>Refused</th></tr></thead>
        <tbody>@for (u of s.recent_syncs; track u.received_at) {
          <tr><td class="text-nowrap small">{{ u.received_at | date: 'MMM d, h:mm:ss a' }}</td><td>{{ u.saved }}</td><td>{{ u.duplicates }}</td>
            <td>{{ u.rejected }}@for (d of refused(u); track d.id) { <div class="small text-danger">{{ d.type }}: {{ d.message ?? d.code }}</div> }</td></tr>
        } @empty { <tr><td colspan="4" class="text-secondary text-center py-3">No uploads yet.</td></tr> }</tbody>
      </table></div>
    } @else { <div class="text-center py-5"><span class="spinner-border"></span></div> }

    @if (detail(); as d) {
      <app-modal [title]="'Order #' + d.order_number" size="lg" (closed)="detail.set(null)"><app-order-detail [order]="d" /></app-modal>
    }`,
})
export class OfflinePage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  ctx = inject(AdminContext);
  loc = this.ctx.location;
  st = signal<OfflineStatus | null>(null);
  detail = signal<Order | null>(null);
  kitState = computed(() => {
    const until = this.st()?.kit_valid_until; if (!until) return 'none';
    const left = new Date(until).getTime() - Date.now();
    return left <= 0 ? 'expired' : left < 12 * 3600_000 ? 'expiring' : 'ok';
  });

  constructor() { effect(() => { const l = this.loc(); if (l?.offline_cash && l.counter_mode) this.load(l.id); }); }

  async load(id = this.loc()?.id) {
    if (!id) return;
    try { this.st.set(await this.api.get<OfflineStatus>(`/locations/${id}/offline`)); } catch (e) { this.toasts.error(e); }
  }
  async open(id: string) {
    try { this.detail.set(await this.api.get<Order>(`/orders/${id}`)); } catch (e) { this.toasts.error(e); }
  }
  refused(u: SyncLog) { return (u.details ?? []).filter((d) => d.code); }
  label(s: string) { return ({ queued: 'Waiting to send', sent: 'Sent', failed: 'Failed', skipped: 'Not sent' } as Record<string, string>)[s] ?? s; }
  badge(s: string) { return ({ sent: 'text-bg-success', failed: 'text-bg-danger', skipped: 'text-bg-secondary' } as Record<string, string>)[s] ?? 'text-bg-info'; }
}
