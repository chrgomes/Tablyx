import { DatePipe } from '@angular/common';
import { Component, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { Order, OrderStatus, OrderSummary, Page } from '../../core/models';
import { Modal } from '../../shared/modal';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';
import { OrderDetail } from '../../shared/order-detail';

@Component({
  selector: 'app-orders',
  imports: [FormsModule, Modal, MoneyPipe, DatePipe, OrderDetail],
  template: `
    <div class="d-flex align-items-center mb-3 gap-2 flex-wrap">
      <h1 class="h3 me-auto mb-0">Orders <small class="text-secondary fs-6">{{ ctx.location()?.name }}</small></h1>
      <input class="form-control w-auto" placeholder="Order # or customer" [(ngModel)]="q" (keyup.enter)="reload()" name="q">
      <select class="form-select w-auto" [(ngModel)]="status" (change)="reload()" name="status" aria-label="Status">
        <option value="">All statuses</option>@for (s of statuses; track s) { <option [value]="s">{{ s }}</option> }</select>
      <input class="form-control w-auto" type="date" [(ngModel)]="day" (change)="reload()" name="day" aria-label="Date">
    </div>
    <div class="card"><div class="table-responsive">
      <table class="table table-hover align-middle mb-0">
        <thead><tr><th>#</th><th>Opened</th><th>Channel</th><th>Customer / table</th><th>Items</th><th>Status</th><th class="text-end">Total</th></tr></thead>
        <tbody>
          @for (o of page().items; track o.id) {
            <tr role="button" (click)="open(o)">
              <td class="fw-semibold">{{ o.order_number }}</td><td class="small">{{ o.opened_at | date: 'short' }}</td>
              <td>{{ o.channel === 'dine_in' ? 'Dine-in' : 'Takeout' }}</td><td>{{ o.customer_name ?? '' }}</td><td>{{ o.item_count }}</td>
              <td><span class="badge" [class]="badge(o.status)">{{ o.status }}</span></td><td class="text-end">{{ o.total_cents | money }}</td>
            </tr>
          } @empty { <tr><td colspan="7" class="text-center text-secondary py-4">No orders</td></tr> }
        </tbody>
      </table>
    </div></div>
    <div class="d-flex align-items-center mt-2">
      <span class="small text-secondary me-auto">{{ page().total }} orders</span>
      <button class="btn btn-sm btn-outline-secondary me-1" [disabled]="offset === 0" (click)="offset = offset - limit; load()">Previous</button>
      <button class="btn btn-sm btn-outline-secondary" [disabled]="offset + limit >= page().total" (click)="offset = offset + limit; load()">Next</button>
    </div>
    @if (detail(); as d) {
      <app-modal [title]="'Order #' + d.order_number" size="lg" (closed)="detail.set(null)">
        <app-order-detail [order]="d" />
      </app-modal>
    }`,
})
export class OrdersPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  ctx = inject(AdminContext);
  statuses: OrderStatus[] = ['open', 'held', 'closed', 'voided'];
  page = signal<Page<OrderSummary>>({ items: [], total: 0 });
  detail = signal<Order | null>(null);
  q = ''; status = ''; day = ''; offset = 0; limit = 50;

  constructor() { effect(() => { if (this.ctx.location()) this.reload(); }); }

  badge(s: OrderStatus) { return { open: 'text-bg-primary', held: 'text-bg-warning', closed: 'text-bg-success', voided: 'text-bg-secondary' }[s]; }
  reload() { this.offset = 0; this.load(); }
  async load() {
    const loc = this.ctx.location(); if (!loc) return;
    let since: string | undefined, until: string | undefined;
    if (this.day) { const d = new Date(this.day + 'T00:00:00'); since = d.toISOString(); until = new Date(d.getTime() + 86400000).toISOString(); }
    try {
      this.page.set(await this.api.get<Page<OrderSummary>>('/orders', { location_id: loc.id, status: this.status ? [this.status] : undefined, q: this.q,
        since, until, limit: this.limit, offset: this.offset }));
    } catch (e) { this.toasts.error(e); }
  }
  async open(o: OrderSummary) {
    try { this.detail.set(await this.api.get<Order>(`/orders/${o.id}`)); } catch (e) { this.toasts.error(e); }
  }
}
