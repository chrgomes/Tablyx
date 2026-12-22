import { DatePipe } from '@angular/common';
import { Component, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { GiftCard, GiftCardEvent, GiftCardList } from '../../core/models';
import { Modal } from '../../shared/modal';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';

const KIND: Record<string, string> = {
  activated: 'Sold (activated)', redeemed: 'Spent', refunded: 'Refunded onto the card', disabled: 'Stopped',
  enabled: 'Turned back on', cancelled: 'Cancelled before payment',
};

/** Gift cards (cafés): what is owed on them, each card's history, and stopping a lost or returned card. */
@Component({
  selector: 'app-gift-cards',
  imports: [FormsModule, Modal, MoneyPipe, DatePipe],
  template: `
    <div class="d-flex align-items-center mb-3 gap-2 flex-wrap">
      <h1 class="h3 me-auto mb-0">Gift cards</h1>
      <div class="input-group w-auto"><span class="input-group-text">Last 4</span>
        <input class="form-control" style="width: 7rem" maxlength="4" [(ngModel)]="q" (keyup.enter)="load()" aria-label="Last 4 characters" data-test="gc-search"></div>
      <select class="form-select w-auto" [(ngModel)]="status" (ngModelChange)="load()" aria-label="Status">
        <option value="">All</option><option value="active">Active</option><option value="disabled">Stopped</option><option value="pending">Not paid yet</option></select>
    </div>
    <p class="text-secondary small">Sold on the POS (the <i class="bi bi-gift"></i> Gift card button on an order) and spent at checkout, at any location.
      A card's value is not a sale: sales count when it is spent. Cards do not expire and have no fees. Only the last 4 characters of each number are kept.</p>
    @if (data(); as d) {
      <div class="row g-3 mb-3">
        <div class="col-6 col-md-3"><div class="card"><div class="card-body"><div class="text-secondary small">Owed on active cards</div>
          <div class="fs-4 fw-bold" data-test="gc-outstanding">{{ d.outstanding_cents | money }}</div></div></div></div>
        <div class="col-6 col-md-3"><div class="card"><div class="card-body"><div class="text-secondary small">Active cards</div>
          <div class="fs-4 fw-bold">{{ d.active_count }}</div></div></div></div>
        <div class="col-6 col-md-3"><div class="card"><div class="card-body"><div class="text-secondary small">Sold (all time)</div>
          <div class="fs-4 fw-bold">{{ d.sold_cents | money }}</div></div></div></div>
        <div class="col-6 col-md-3"><div class="card"><div class="card-body"><div class="text-secondary small">Spent (all time)</div>
          <div class="fs-4 fw-bold">{{ d.redeemed_cents | money }}</div></div></div></div>
      </div>
      <div class="table-responsive"><table class="table align-middle">
        <thead><tr><th>Card</th><th>Status</th><th class="text-end">Value</th><th class="text-end">Balance</th><th>Sold at</th><th>Sold</th><th></th></tr></thead>
        <tbody>
          @for (c of d.cards; track c.id) {
            <tr [attr.data-test]="'gc-' + c.last4">
              <td class="font-monospace">···{{ c.last4 }}</td>
              <td><span class="badge" [class]="badge(c.status)">{{ statusLabel(c.status) }}</span></td>
              <td class="text-end">{{ c.initial_cents | money }}</td>
              <td class="text-end fw-bold">{{ c.balance_cents | money }}</td>
              <td>{{ c.location_name }}</td>
              <td class="small">{{ (c.activated_at ?? c.created_at) | date: 'short' }}</td>
              <td class="text-end"><button class="btn btn-sm btn-outline-secondary" (click)="open(c)">History</button></td>
            </tr>
          } @empty { <tr><td colspan="7" class="text-secondary text-center py-4">No gift cards yet.</td></tr> }
        </tbody></table></div>
    }
    @if (card(); as c) {
      <app-modal [title]="'Gift card ···' + c.last4" size="lg" (closed)="card.set(null)">
        <div class="d-flex gap-4 mb-3">
          <div><div class="text-secondary small">Balance</div><div class="fs-3 fw-bold" data-test="gc-balance">{{ c.balance_cents | money }}</div></div>
          <div><div class="text-secondary small">Value</div><div class="fs-3">{{ c.initial_cents | money }}</div></div>
          <div><div class="text-secondary small">Status</div><div class="fs-3"><span class="badge" [class]="badge(c.status)">{{ statusLabel(c.status) }}</span></div></div>
        </div>
        @if (c.note) { <p class="small"><i class="bi bi-sticky me-1"></i>{{ c.note }}</p> }
        <table class="table table-sm"><thead><tr><th>When</th><th>What</th><th class="text-end">Amount</th><th class="text-end">Balance after</th><th>Note</th></tr></thead>
          <tbody>@for (e of events(); track e.id) {
            <tr><td class="small">{{ e.created_at | date: 'short' }}</td><td>{{ kind(e.kind) }}</td>
              <td class="text-end" [class.text-danger]="e.amount_cents < 0">{{ e.amount_cents ? (e.amount_cents | money) : '' }}</td>
              <td class="text-end">{{ e.balance_after_cents | money }}</td><td class="small text-secondary">{{ e.note }}</td></tr>
          }</tbody></table>
        @if (canManage && (c.status === 'active' || c.status === 'disabled')) {
          <label class="form-label small" for="gcn">Note (why)</label>
          <input id="gcn" class="form-control" maxlength="200" [(ngModel)]="note" placeholder="e.g. Lost by the customer, handed back for a refund" data-test="gc-note">
          @if (c.status === 'active') { <p class="small text-secondary mt-2 mb-0">Stopping a card keeps its balance; it cannot be spent until it is turned back on.
            To refund the sale of a card, stop it first, then refund the order in Transactions.</p> }
        }
        <div footer>
          <button class="btn btn-secondary" (click)="card.set(null)">Close</button>
          @if (canManage && c.status === 'active') { <button class="btn btn-danger" [disabled]="busy()" (click)="setStatus(false)" data-test="gc-disable">Stop card</button> }
          @if (canManage && c.status === 'disabled') { <button class="btn btn-primary" [disabled]="busy()" (click)="setStatus(true)" data-test="gc-enable">Turn back on</button> }
        </div>
      </app-modal>
    }`,
})
export class GiftCardsPage implements OnInit {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  canManage = inject(AdminSession).has('payments.refund');
  data = signal<GiftCardList | null>(null);
  card = signal<GiftCard | null>(null);
  events = signal<GiftCardEvent[]>([]);
  busy = signal(false);
  q = '';
  status = '';
  note = '';

  ngOnInit() { this.load(); }

  async load() {
    const params: Record<string, string> = {};
    if (this.q.trim()) params['q'] = this.q.trim();
    if (this.status) params['status'] = this.status;
    try { this.data.set(await this.api.get<GiftCardList>('/gift-cards', params)); } catch (e) { this.toasts.error(e); }
  }

  async open(c: GiftCard) {
    this.note = '';
    try { this.show(await this.api.get<GiftCard & { events: GiftCardEvent[] }>(`/gift-cards/${c.id}`)); } catch (e) { this.toasts.error(e); }
  }

  async setStatus(active: boolean) {
    const c = this.card(); if (!c) return;
    this.busy.set(true);
    try {
      this.show(await this.api.post<GiftCard & { events: GiftCardEvent[] }>(`/gift-cards/${c.id}/${active ? 'enable' : 'disable'}`, { note: this.note.trim() || null }));
      this.toasts.success(active ? 'Card turned back on' : 'Card stopped');
      this.load();
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  private show(d: GiftCard & { events: GiftCardEvent[] }) { this.events.set(d.events); this.card.set(d); }
  kind(k: string) { return KIND[k] ?? k; }
  statusLabel(s: string) { return s === 'active' ? 'Active' : s === 'disabled' ? 'Stopped' : 'Not paid yet'; }
  badge(s: string) { return s === 'active' ? 'text-bg-success' : s === 'disabled' ? 'text-bg-danger' : 'text-bg-secondary'; }
}
