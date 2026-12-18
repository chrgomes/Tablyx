import { DatePipe } from '@angular/common';
import { Component, DestroyRef, OnInit, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { Api } from '../core/api';
import { LiveEvents } from '../core/live-events';
import { CHANNEL_LABEL, OrderStatus, OrderSummary, Page, fulfillmentBadge } from '../core/models';
import { MoneyPipe } from '../shared/money';
import { Toasts } from '../shared/toast';

@Component({
  selector: 'app-pos-orders',
  imports: [MoneyPipe, DatePipe],
  template: `
    <div class="h-100 d-flex flex-column">
      <div class="p-2 border-bottom d-flex gap-2 bg-body">
        @for (t of tabs; track t.key) {
          <button class="btn" [class]="tab() === t.key ? 'btn-primary' : 'btn-outline-primary'" (click)="tab.set(t.key); load()">{{ t.label }}</button>
        }
        <button class="btn btn-outline-secondary ms-auto" (click)="load()" aria-label="Refresh"><i class="bi bi-arrow-clockwise"></i></button>
      </div>
      <div class="flex-grow-1 overflow-auto">
        <div class="list-group list-group-flush">
          @for (o of page().items; track o.id) {
            <button class="list-group-item list-group-item-action d-flex align-items-center py-3" (click)="router.navigate(['/pos/order', o.id])">
              <span class="fw-bold fs-5 me-3">#{{ o.order_number }}</span>
              <span class="me-auto">
                <div>{{ channelLabel[o.channel] }} @if (o.customer_name) { · {{ o.customer_name }} }</div>
                <div class="small text-secondary">{{ o.opened_at | date: 'shortTime' }} · {{ o.item_count }} items</div>
              </span>
              @if (o.is_rush && o.fulfillment_status === 'in_kitchen') { <span class="badge text-bg-danger me-1">Rush</span> }
              @if (fb(o.fulfillment_status); as f) { <span class="badge me-1" [class]="f.cls" data-test="fulfillment">{{ f.label }}</span> }
              <span class="badge me-3" [class]="badge(o.status)">{{ o.status }}</span>
              <span class="fw-semibold">{{ o.total_cents | money }}</span>
            </button>
          } @empty { <div class="text-secondary text-center p-5">No orders</div> }
        </div>
      </div>
    </div>`,
})
export class PosOrders implements OnInit {
  private api = inject(Api).pos;
  private live = inject(LiveEvents);
  private destroyRef = inject(DestroyRef);
  fb = fulfillmentBadge;
  channelLabel = CHANNEL_LABEL;
  private toasts = inject(Toasts);
  router = inject(Router);
  tabs: { key: string; label: string; status: OrderStatus[] }[] = [
    { key: 'open', label: 'Open', status: ['open'] }, { key: 'held', label: 'Held', status: ['held'] },
    { key: 'done', label: 'Closed / void', status: ['closed', 'voided'] },
  ];
  tab = signal('open');
  page = signal<Page<OrderSummary>>({ items: [], total: 0 });

  ngOnInit() {
    this.load();
    this.live.on('orders', () => this.load(), this.destroyRef, 60_000);
  }
  badge(s: OrderStatus) { return { open: 'text-bg-primary', held: 'text-bg-warning', closed: 'text-bg-success', voided: 'text-bg-secondary' }[s]; }
  async load() {
    const since = new Date(); since.setHours(0, 0, 0, 0);
    const t = this.tabs.find((x) => x.key === this.tab())!;
    try { this.page.set(await this.api.get<Page<OrderSummary>>('/orders', { status: t.status, exclude_channel: ['catering'], limit: 100, since: t.key === 'done' ? since.toISOString() : undefined })); }
    catch (e) { this.toasts.error(e); }
  }
}
