import { DatePipe } from '@angular/common';
import { Component, inject, input, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { PlatformSession } from '../../core/platform-session';
import { Modal } from '../../shared/modal';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { BILLING_BADGE, BILLING_LABEL, INVOICE_BADGE, PlatformInvoice, TenantBilling } from '../platform-models';

export interface BillingOut { billing: TenantBilling; invoices: PlatformInvoice[]; invoice?: PlatformInvoice; }
const METHODS = [['etransfer', 'Interac e-Transfer'], ['cheque', 'Cheque'], ['card', 'Card (outside Stripe)'], ['other', 'Other']];
const PROVINCES = ['AB', 'BC', 'MB', 'NB', 'NL', 'NS', 'NT', 'NU', 'ON', 'PE', 'QC', 'SK', 'YT'];

/** A restaurant's Tablyx billing in the platform portal (Phase 8b): its state, invoices made by hand (e-transfer,
 *  cheque) and their payments, voiding, trial extensions and the province used for GST/HST. Every change is audited. */
@Component({
  selector: 'app-tenant-billing',
  imports: [FormsModule, DatePipe, MoneyPipe, Modal],
  template: `
    @let b = billing();
    <div class="card mb-3" data-testid="tenant-billing" [attr.data-state]="b.state">
      <div class="card-header bg-white d-flex align-items-center">
        <span class="fw-semibold me-auto">Billing</span>
        <span class="badge" [class]="badge[b.state]" data-testid="billing-state">{{ label[b.state] ?? b.state }}</span></div>
      <div class="card-body small">
        @switch (b.state) {
          @case ('trialing') { <p class="mb-2">Trial ends {{ b.trial_ends_at | date: 'medium' }} ({{ b.days_left }} days left).</p> }
          @case ('beta') { <p class="mb-2">Free as a beta tester until {{ b.beta_until | date: 'mediumDate' }}; then the trial and normal billing apply.</p> }
          @case ('past_due') { <p class="mb-2 text-warning-emphasis">Past due ({{ b.reason === 'period_ended' ? 'paid period ended' : 'payment failed' }}). Read-only from
            {{ b.grace_ends_at | date: 'medium' }}.</p> }
          @case ('read_only') { <p class="mb-2 text-danger-emphasis" data-testid="billing-message">{{ b.message }}</p> }
          @default { <p class="mb-2">
            @if (b.stripe) { Pays by card through Stripe ({{ b.stripe_status }}){{ b.current_period_end ? ', renews ' : '' }}{{ b.current_period_end | date: 'mediumDate' }}. }
            @else if (b.paid_through) { Paid by hand through {{ b.paid_through | date: 'mediumDate' }}. }
            @else { Active, no end date (from before billing). } </p> }
        }
        <div>Monthly: <strong>{{ b.monthly_cents | money }}</strong> · {{ b.monthly_description }}
          @for (t of b.taxes; track t.name) { · {{ t.name }} {{ t.amount_cents | money }} }</div>
        <div class="text-secondary">Tax province: {{ b.province ?? 'unknown' }}
          @if (b.stripe_customer_id) { · Stripe customer {{ b.stripe_customer_id }} }</div>

        @if (canManage()) {
          <div class="d-flex flex-wrap gap-2 mt-3">
            <button class="btn btn-sm btn-brand" (click)="openInvoice(true)" data-action="record-payment"><i class="bi bi-cash me-1"></i>Record a payment</button>
            <button class="btn btn-sm btn-outline-brand" (click)="openInvoice(false)" data-action="new-invoice">New invoice</button>
            @if (b.state === 'trialing' || (b.state === 'read_only' && b.reason === 'trial_ended')) {
              <button class="btn btn-sm btn-outline-secondary" (click)="trialOpen.set(true)" data-action="extend-trial">Extend trial</button> }
            <button class="btn btn-sm btn-outline-secondary" (click)="provinceOpen.set(true)">Tax province</button>
          </div>
        }
      </div>
      <ul class="list-group list-group-flush" data-testid="tenant-invoices">
        @for (i of invoices(); track i.id) {
          <li class="list-group-item small d-flex align-items-center gap-2" [attr.data-invoice]="i.number">
            <div class="me-auto"><span class="fw-semibold">{{ i.number }}</span> · {{ i.period_start | date: 'mediumDate' }} – {{ i.period_end | date: 'mediumDate' }}
              · {{ i.total_cents | money }}
              <div class="text-secondary">{{ i.description }}
                @if (i.paid_at) { · paid {{ i.paid_at | date: 'mediumDate' }} by {{ i.payment_method }}{{ i.reference ? ' (' + i.reference + ')' : '' }} }
                @if (i.void_reason) { · void: {{ i.void_reason }} }</div></div>
            <span class="badge text-capitalize" [class]="invBadge[i.status]">{{ i.status }}</span>
            @if (canManage() && i.status === 'open' && i.paid_via !== 'stripe' && !i.hosted_url) {
              <button class="btn btn-sm btn-link text-brand p-0" (click)="payOpen.set(i)" data-action="mark-paid">Mark paid</button>
              <button class="btn btn-sm btn-link text-danger p-0" (click)="voidOpen.set(i)">Void</button>
            }
            @if (i.hosted_url) { <a class="small" [href]="i.hosted_url" target="_blank" rel="noopener">Stripe</a> }
          </li>
        } @empty { <li class="list-group-item small text-secondary">No invoices.</li> }
      </ul>
    </div>

    @if (invoiceOpen(); as mode) {
      <app-modal [title]="mode === 'paid' ? 'Record a payment' : 'New invoice'" (closed)="invoiceOpen.set(null)">
        <div class="row g-2 small">
          <div class="col-6"><label class="form-label" for="ps">Period from</label>
            <input id="ps" type="date" class="form-control form-control-sm" [(ngModel)]="inv.period_start" data-testid="period-start"></div>
          <div class="col-6"><label class="form-label" for="pe">To (optional)</label>
            <input id="pe" type="date" class="form-control form-control-sm" [(ngModel)]="inv.period_end"></div>
          <div class="col-6"><label class="form-label" for="amt">Amount before tax ($, optional)</label>
            <input id="amt" type="number" min="0" step="0.01" class="form-control form-control-sm" [(ngModel)]="inv.amount" [placeholder]="(billing().monthly_cents / 100).toFixed(2)"></div>
          <div class="col-6"><label class="form-label" for="desc">Description (optional)</label>
            <input id="desc" class="form-control form-control-sm" [(ngModel)]="inv.description" maxlength="300"></div>
          @if (mode === 'paid') {
            <div class="col-6"><label class="form-label" for="pm">Paid by</label>
              <select id="pm" class="form-select form-select-sm" [(ngModel)]="pay.method">@for (m of methods; track m[0]) { <option [value]="m[0]">{{ m[1] }}</option> }</select></div>
            <div class="col-6"><label class="form-label" for="pr">Reference</label>
              <input id="pr" class="form-control form-control-sm" [(ngModel)]="pay.reference" placeholder="e-Transfer or cheque number" data-testid="pay-reference"></div>
          }
          <div class="col-12 text-secondary">GST/HST is added by the restaurant's province ({{ billing().province ?? 'unknown' }}).
            @if (mode === 'paid') { Recording the payment makes the restaurant active and is audited. }</div>
        </div>
        <div footer>
          <button class="btn btn-outline-secondary" (click)="invoiceOpen.set(null)">Cancel</button>
          <button class="btn btn-brand" [disabled]="busy() || !inv.period_start || (mode === 'paid' && pay.reference.trim().length < 2)" (click)="createInvoice(mode)" data-testid="invoice-save">
            {{ mode === 'paid' ? 'Record payment' : 'Create invoice' }}</button>
        </div>
      </app-modal>
    }
    @if (payOpen(); as i) {
      <app-modal [title]="'Mark ' + i.number + ' paid'" (closed)="payOpen.set(null)">
        <p class="small">{{ i.total_cents | money }} for {{ i.period_start | date: 'mediumDate' }} – {{ i.period_end | date: 'mediumDate' }}.</p>
        <div class="row g-2 small">
          <div class="col-6"><label class="form-label" for="mpm">Paid by</label>
            <select id="mpm" class="form-select form-select-sm" [(ngModel)]="pay.method">@for (m of methods; track m[0]) { <option [value]="m[0]">{{ m[1] }}</option> }</select></div>
          <div class="col-6"><label class="form-label" for="mpr">Reference</label><input id="mpr" class="form-control form-control-sm" [(ngModel)]="pay.reference"></div>
        </div>
        <div footer><button class="btn btn-outline-secondary" (click)="payOpen.set(null)">Cancel</button>
          <button class="btn btn-brand" [disabled]="busy() || pay.reference.trim().length < 2" (click)="markPaid(i)">Mark paid</button></div>
      </app-modal>
    }
    @if (voidOpen(); as i) {
      <app-modal [title]="'Void ' + i.number" (closed)="voidOpen.set(null)">
        <label class="form-label small" for="vr">Reason (recorded in the audit log)</label><input id="vr" class="form-control" [(ngModel)]="reason">
        <div footer><button class="btn btn-outline-secondary" (click)="voidOpen.set(null)">Cancel</button>
          <button class="btn btn-danger" [disabled]="busy() || reason.trim().length < 5" (click)="voidInvoice(i)">Void invoice</button></div>
      </app-modal>
    }
    @if (trialOpen()) {
      <app-modal title="Extend the trial" (closed)="trialOpen.set(false)">
        <div class="row g-2 small">
          <div class="col-5"><label class="form-label" for="te">Trial runs to the end of</label>
            <input id="te" type="date" class="form-control form-control-sm" [(ngModel)]="trialEnd" [min]="today" data-testid="trial-end"></div>
          <div class="col-7"><label class="form-label" for="tr">Reason</label><input id="tr" class="form-control form-control-sm" [(ngModel)]="reason" data-testid="trial-reason"></div>
        </div>
        <div footer><button class="btn btn-outline-secondary" (click)="trialOpen.set(false)">Cancel</button>
          <button class="btn btn-brand" [disabled]="busy() || !trialEnd || reason.trim().length < 5" (click)="extendTrial()" data-testid="trial-save">Save</button></div>
      </app-modal>
    }
    @if (provinceOpen()) {
      <app-modal title="Province for GST/HST" (closed)="provinceOpen.set(false)">
        <div class="row g-2 small">
          <div class="col-4"><label class="form-label" for="pv">Province</label>
            <select id="pv" class="form-select form-select-sm" [(ngModel)]="province">@for (p of provinces; track p) { <option [value]="p">{{ p }}</option> }</select></div>
          <div class="col-8"><label class="form-label" for="pvr">Reason</label><input id="pvr" class="form-control form-control-sm" [(ngModel)]="reason"></div>
        </div>
        <div footer><button class="btn btn-outline-secondary" (click)="provinceOpen.set(false)">Cancel</button>
          <button class="btn btn-brand" [disabled]="busy() || !province || reason.trim().length < 5" (click)="saveProvince()">Save</button></div>
      </app-modal>
    }`,
})
export class TenantBillingCard {
  private api = inject(Api).platform;
  private toasts = inject(Toasts);
  session = inject(PlatformSession);
  tenantId = input.required<string>();
  billing = input.required<TenantBilling>();
  invoices = input.required<PlatformInvoice[]>();
  changed = output<BillingOut>();

  label = BILLING_LABEL; badge = BILLING_BADGE; invBadge = INVOICE_BADGE; methods = METHODS; provinces = PROVINCES;
  today = new Date().toISOString().slice(0, 10);
  busy = signal(false);
  invoiceOpen = signal<'paid' | 'open' | null>(null);
  payOpen = signal<PlatformInvoice | null>(null);
  voidOpen = signal<PlatformInvoice | null>(null);
  trialOpen = signal(false);
  provinceOpen = signal(false);
  inv = { period_start: '', period_end: '', amount: null as number | null, description: '' };
  pay = { method: 'etransfer', reference: '' };
  reason = ''; trialEnd = ''; province = '';

  canManage() { return this.session.can('billing.manage'); }

  openInvoice(paid: boolean) {
    this.inv = { period_start: this.today, period_end: '', amount: null, description: '' };
    this.pay = { method: 'etransfer', reference: '' };
    this.invoiceOpen.set(paid ? 'paid' : 'open');
  }

  private async run(path: string, body: unknown, done: string, close: () => void) {
    this.busy.set(true);
    try {
      const out = await this.api.post<BillingOut>(`/platform/tenants/${this.tenantId()}${path}`, body);
      this.changed.emit(out); this.toasts.success(done); close(); this.reason = '';
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  createInvoice(mode: 'paid' | 'open') {
    const i = this.inv;
    const body = {
      period_start: i.period_start, period_end: i.period_end || null, description: i.description || null,
      subtotal_cents: i.amount === null || i.amount === undefined || (i.amount as unknown) === '' ? null : Math.round(Number(i.amount) * 100),
      paid: mode === 'paid' ? { method: this.pay.method, reference: this.pay.reference.trim() } : null,
    };
    return this.run('/invoices', body, mode === 'paid' ? 'Payment recorded' : 'Invoice created', () => this.invoiceOpen.set(null));
  }
  markPaid(i: PlatformInvoice) {
    return this.run(`/invoices/${i.id}/paid`, { method: this.pay.method, reference: this.pay.reference.trim() }, 'Marked paid', () => this.payOpen.set(null));
  }
  voidInvoice(i: PlatformInvoice) {
    return this.run(`/invoices/${i.id}/void`, { reason: this.reason.trim() }, 'Invoice voided', () => this.voidOpen.set(null));
  }
  extendTrial() {
    return this.run('/trial', { trial_ends_on: this.trialEnd, reason: this.reason.trim() }, 'Trial changed', () => this.trialOpen.set(false));
  }
  saveProvince() {
    return this.run('/billing-province', { province: this.province, reason: this.reason.trim() }, 'Province saved', () => this.provinceOpen.set(false));
  }
}
