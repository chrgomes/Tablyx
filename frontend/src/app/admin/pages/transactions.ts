import { DatePipe } from '@angular/common';
import { Component, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { PaymentEventEntry, PaymentResult, Transaction, TransactionPage, paymentLabel } from '../../core/models';
import { Modal } from '../../shared/modal';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

const PAGE = 50;

/** Transaction history: every payment attempt at a location, with its immutable event trail. */
@Component({
  selector: 'app-transactions',
  imports: [FormsModule, Modal, MoneyPipe, DatePipe],
  template: `
    <div class="d-flex flex-wrap align-items-center gap-2 mb-3">
      <h1 class="h3 me-auto mb-0">Transactions</h1>
      @if (session.has('payments.manage')) {
        <button class="btn btn-outline-secondary" (click)="reconcile()" [disabled]="busy()"><i class="bi bi-arrow-repeat me-1"></i>Check pending with Stripe</button>
      }
    </div>
    <div class="card mb-3"><div class="card-body d-flex flex-wrap gap-2 align-items-end">
      @if (ctx.locations().length > 1) {
        <div><label class="form-label small" for="tl">Location</label>
          <select id="tl" class="form-select" [ngModel]="ctx.location()?.id" (ngModelChange)="ctx.selectLocation($event)">
            @for (l of ctx.locations(); track l.id) { <option [value]="l.id">{{ l.name }}</option> }</select></div>
      }
      <div><label class="form-label small" for="td">Day</label><input id="td" type="date" class="form-control" [(ngModel)]="day" (ngModelChange)="load(0)"></div>
      <div><label class="form-label small" for="tm">Method</label>
        <select id="tm" class="form-select" [(ngModel)]="method" (ngModelChange)="load(0)">
          <option value="">All</option><option value="cash">Cash</option><option value="card_present">Card</option></select></div>
      <div><label class="form-label small" for="ts">Status</label>
        <select id="ts" class="form-select" [(ngModel)]="state" (ngModelChange)="load(0)">
          <option value="">All</option><option value="succeeded">Completed</option><option value="failed">Failed</option>
          <option value="canceled">Cancelled</option><option value="pending">In progress</option></select></div>
    </div></div>

    @if (page(); as p) {
      <div class="row g-3 mb-3">
        <div class="col-sm-4"><div class="card"><div class="card-body"><div class="small text-secondary">Collected (excl. tips)</div><div class="fs-4 fw-bold" data-test="sum-amount">{{ p.totals.amount_cents | money }}</div></div></div></div>
        <div class="col-sm-4"><div class="card"><div class="card-body"><div class="small text-secondary">Tips</div><div class="fs-4 fw-bold">{{ p.totals.tip_cents | money }}</div></div></div></div>
        <div class="col-sm-4"><div class="card"><div class="card-body"><div class="small text-secondary">Refunded</div><div class="fs-4 fw-bold text-danger">{{ p.totals.refunded_cents | money }}</div></div></div></div>
      </div>
      <div class="card"><div class="table-responsive">
        <table class="table table-hover align-middle mb-0">
          <thead><tr><th>Time</th><th>Order</th><th>Method</th><th>Staff</th><th class="text-end">Amount</th><th class="text-end">Tip</th><th>Status</th></tr></thead>
          <tbody>
            @for (t of p.items; track t.id) {
              <tr role="button" (click)="open(t)">
                <td class="small">{{ t.created_at | date: 'short' }}</td>
                <td>#{{ t.order_number }} @if (t.split_label) { <span class="small text-secondary">{{ t.split_label }}</span> }</td>
                <td>{{ label(t) }}</td>
                <td class="small">{{ t.employee_name ?? '—' }}</td>
                <td class="text-end">{{ t.amount_cents | money }}</td>
                <td class="text-end">{{ t.tip_cents ? (t.tip_cents | money) : '' }}</td>
                <td><span class="badge" [class]="stateClass(t.state)">{{ stateText(t.state) }}</span>
                  @if (t.refunded_cents) { <span class="badge text-bg-danger ms-1">Refunded {{ t.refunded_cents | money }}</span> }</td>
              </tr>
            } @empty { <tr><td colspan="7" class="text-center text-secondary py-4">No transactions</td></tr> }
          </tbody>
        </table>
      </div></div>
      @if (p.total > PAGE) {
        <div class="d-flex justify-content-between align-items-center mt-2 small">
          <button class="btn btn-sm btn-outline-secondary" [disabled]="offset() === 0" (click)="load(offset() - PAGE)">Previous</button>
          <span>{{ offset() + 1 }}–{{ offset() + p.items.length }} of {{ p.total }}</span>
          <button class="btn btn-sm btn-outline-secondary" [disabled]="offset() + PAGE >= p.total" (click)="load(offset() + PAGE)">Next</button>
        </div>
      }
    }

    @if (selected(); as t) {
      <app-modal [title]="'Payment · order #' + t.order_number" size="lg" (closed)="selected.set(null)">
        <dl class="row small mb-3">
          <dt class="col-4">Method</dt><dd class="col-8">{{ label(t) }} @if (t.entry_mode) { · {{ t.entry_mode }} }</dd>
          <dt class="col-4">Amount</dt><dd class="col-8">{{ t.amount_cents | money }} @if (t.tip_cents) { + tip {{ t.tip_cents | money }} }</dd>
          @if (t.method === 'cash') { <dt class="col-4">Tendered / change</dt><dd class="col-8">{{ t.tendered_cents | money }} / {{ t.change_cents | money }}</dd>
            @if (t.rounding_cents) { <dt class="col-4">Cash rounding</dt><dd class="col-8">{{ t.rounding_cents > 0 ? '+' : '−' }}{{ t.rounding_cents > 0 ? t.rounding_cents : -t.rounding_cents }}¢ (cash taken {{ t.amount_cents + t.tip_cents + t.rounding_cents | money }})</dd> } }
          <dt class="col-4">Status</dt><dd class="col-8">{{ stateText(t.state) }} @if (t.failure_message) { — {{ t.failure_message }} }</dd>
          @if (t.provider_ref) { <dt class="col-4">Stripe reference</dt><dd class="col-8"><code>{{ t.provider_ref }}</code> @if (t.livemode === false) { <span class="badge text-bg-warning">test</span> }</dd> }
          <dt class="col-4">Taken by</dt><dd class="col-8">{{ t.employee_name ?? '—' }}</dd>
        </dl>
        @if (t.refunds.length) {
          <h3 class="h6">Refunds</h3>
          <ul class="small">@for (r of t.refunds; track r.id) { <li>{{ r.created_at | date: 'short' }} · {{ r.amount_cents | money }} · {{ r.reason }} · <strong>{{ r.state }}</strong></li> }</ul>
        }
        <h3 class="h6">History</h3>
        <ul class="list-unstyled small mb-0">
          @for (e of events(); track $index) {
            <li class="mb-1"><span class="text-secondary">{{ e.created_at | date: 'mediumTime' }}</span> · {{ e.kind }}
              @if (e.amount_cents !== null) { · {{ e.amount_cents | money }} } <span class="badge text-bg-light">{{ e.source }}</span></li>
          }
        </ul>
        @if (refunding) {
          <div class="border rounded p-3 mt-3">
            <div class="row g-2 align-items-end">
              <div class="col-4"><label class="form-label small" for="ra">Refund ($)</label><input id="ra" class="form-control" type="number" min="0.01" step="0.01" [(ngModel)]="refunding.amount"></div>
              <div class="col-8"><label class="form-label small" for="rr">Reason</label><input id="rr" class="form-control" [(ngModel)]="refunding.reason"></div>
            </div>
            @if (t.card_network === 'interac') { <div class="small text-secondary mt-2">Interac refunds need the customer's card at a reader: refund this from the POS terminal.</div> }
          </div>
        }
        <div footer>
          @if (canRefund(t)) {
            @if (!refunding) { <button class="btn btn-outline-danger me-auto" (click)="refunding = { amount: refundable(t) / 100, reason: '' }">Refund…</button> }
            @else { <button class="btn btn-danger me-auto" [disabled]="busy() || !refunding.reason || !(refunding.amount > 0)" (click)="refund(t)">Refund {{ refunding.amount * 100 | money }}</button> }
          }
          <button class="btn btn-secondary" (click)="selected.set(null)">Close</button>
        </div>
      </app-modal>
    }`,
})
export class TransactionsPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  session = inject(AdminSession);
  ctx = inject(AdminContext);
  PAGE = PAGE;
  page = signal<TransactionPage | null>(null);
  offset = signal(0);
  selected = signal<Transaction | null>(null);
  events = signal<PaymentEventEntry[]>([]);
  busy = signal(false);
  day = new Date().toLocaleDateString('en-CA');
  method = '';
  state = '';
  refunding: { amount: number; reason: string } | null = null;
  label = paymentLabel;

  constructor() { effect(() => { if (this.ctx.location()) this.load(0); }); }

  async load(offset: number) {
    const loc = this.ctx.location(); if (!loc) return;
    const since = this.day ? new Date(`${this.day}T00:00:00`) : null;
    const until = since ? new Date(since.getTime() + 86_400_000) : null;
    try {
      this.page.set(await this.api.get<TransactionPage>('/payments', {
        location_id: loc.id, since: since?.toISOString(), until: until?.toISOString(), method: this.method,
        state: this.state ? [this.state] : [], limit: PAGE, offset }));
      this.offset.set(offset);
    } catch (e) { this.toasts.error(e); }
  }
  async open(t: Transaction) {
    this.selected.set(t); this.refunding = null; this.events.set([]);
    try { this.events.set(await this.api.get<PaymentEventEntry[]>(`/payments/${t.id}/events`)); } catch (e) { this.toasts.error(e); }
  }
  refundable(t: Transaction) { return t.amount_cents + t.tip_cents - t.refunded_cents; }
  canRefund(t: Transaction) { return t.state === 'succeeded' && this.refundable(t) > 0 && this.session.has('payments.refund') && t.card_network !== 'interac'; }
  async refund(t: Transaction) {
    const r = this.refunding; if (!r) return;
    this.busy.set(true);
    try {
      const res = await this.api.post<PaymentResult>(`/payments/${t.id}/refunds`, {
        client_refund_id: crypto.randomUUID(), amount_cents: Math.round(r.amount * 100), reason: r.reason });
      this.toasts.success(res.refund?.state === 'succeeded' ? 'Refund completed' : `Refund ${res.refund?.state}`);
      this.refunding = null;
      await this.load(this.offset());
      const updated = this.page()?.items.find((x) => x.id === t.id);
      if (updated) await this.open(updated);
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
  async reconcile() {
    const loc = this.ctx.location(); if (!loc) return;
    this.busy.set(true);
    try {
      const r = await this.api.post<{ payments_checked: number; refunds_checked: number }>(`/payments/reconcile?location_id=${loc.id}`);
      this.toasts.success(`Checked ${r.payments_checked} payment(s) and ${r.refunds_checked} refund(s) with Stripe`);
      await this.load(this.offset());
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
  stateText(s: string) { return { succeeded: 'Completed', failed: 'Failed', canceled: 'Cancelled', pending: 'In progress', processing: 'Processing' }[s] ?? s; }
  stateClass(s: string) { return { succeeded: 'text-bg-success', failed: 'text-bg-danger', canceled: 'text-bg-secondary', pending: 'text-bg-warning', processing: 'text-bg-warning' }[s] ?? ''; }
}
