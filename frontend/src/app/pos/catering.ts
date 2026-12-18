import { DatePipe } from '@angular/common';
import { Component, DestroyRef, OnInit, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { Api } from '../core/api';
import { CateringSummary, stageBadge } from '../core/catering';
import { LiveEvents } from '../core/live-events';
import { Order } from '../core/models';
import { MoneyPipe } from '../shared/money';
import { Toasts } from '../shared/toast';
import { CheckoutDialog } from './checkout-dialog';

/** Catering at this location: take the deposit or the balance in person (cash or card terminal). Orders are
 *  prepared in the back office; this screen only collects payments. */
@Component({
  selector: 'app-pos-catering',
  imports: [MoneyPipe, DatePipe, CheckoutDialog],
  template: `
    <div class="h-100 d-flex flex-column">
      <div class="p-2 border-bottom d-flex align-items-center gap-2 bg-body">
        <strong class="me-auto ps-2">Catering · deposits and balances</strong>
        <button class="btn btn-outline-secondary" (click)="load()" aria-label="Refresh"><i class="bi bi-arrow-clockwise"></i></button>
      </div>
      <div class="flex-grow-1 overflow-auto">
        <div class="list-group list-group-flush">
          @for (e of rows(); track e.id) {
            <button class="list-group-item list-group-item-action d-flex align-items-center py-3" (click)="open(e)" [attr.data-test]="'pos-catering-' + e.order_number">
              <span class="fw-bold fs-5 me-3">#{{ e.order_number }}</span>
              <span class="me-auto">
                <div>{{ e.contact_name }} @if (e.company) { · {{ e.company }} } @if (e.contact_phone) { <span class="text-secondary small">· {{ e.contact_phone }}</span> }</div>
                <div class="small text-secondary">{{ e.serve_at | date: 'EEE MMM d, h:mm a' }} · {{ e.guest_count }} guests · {{ e.event_name || 'Catering' }}</div>
              </span>
              <span class="badge me-2" [class]="badge(e.stage).cls">{{ badge(e.stage).label }}</span>
              <span class="text-end">
                @if (e.status === 'cancelled') { <div class="small">Cancellation charge</div> }
                @else if (e.deposit_due_cents > 0) { <div class="small text-warning-emphasis">Deposit {{ e.deposit_due_cents | money }}</div> }
                <div class="fw-semibold" [class.text-danger]="e.overdue">{{ e.balance_cents | money }} due</div>
              </span>
            </button>
          } @empty { <div class="text-secondary text-center p-5">No catering waiting for payment</div> }
        </div>
      </div>
    </div>
    @if (order(); as o) {
      <app-checkout-dialog [order]="o" [presets]="presets()" [noTip]="true" (changed)="order.set($event)" (closed)="close()" (finished)="close()"
        (receipt)="router.navigate(['/pos/receipt', $event])" />
    }`,
})
export class PosCatering implements OnInit {
  private api = inject(Api).pos;
  private toasts = inject(Toasts);
  private live = inject(LiveEvents);
  private destroyRef = inject(DestroyRef);
  router = inject(Router);
  rows = signal<CateringSummary[]>([]);
  order = signal<Order | null>(null);
  presets = signal<{ label: string; amount_cents: number }[]>([]);
  badge = stageBadge;

  ngOnInit() {
    this.load();
    this.live.on('catering', () => this.load(), this.destroyRef, 60_000);
  }
  async load() {
    try { this.rows.set(await this.api.get<CateringSummary[]>('/pos/catering')); } catch (e) { this.toasts.error(e); }
  }
  async open(e: CateringSummary) {
    try {
      const o = await this.api.get<Order>(`/orders/${e.order_id}`);
      const p: { label: string; amount_cents: number }[] = [];
      if (e.deposit_due_cents > 0 && e.deposit_due_cents < o.balance_due_cents) p.push({ label: 'Deposit', amount_cents: e.deposit_due_cents });
      if (o.balance_due_cents > 0) p.push({ label: e.status === 'cancelled' ? 'Cancellation charge' : 'Balance', amount_cents: o.balance_due_cents });
      this.presets.set(p);
      this.order.set(o);
    } catch (err) { this.toasts.error(err); }
  }
  close() { this.order.set(null); this.load(); }
}
