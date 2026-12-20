import { DatePipe } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { Me } from '../../core/models';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';

interface PlanOption { code: string; name: string; price_cents: number; current: boolean; online_payment: boolean; }
interface TaxLine { name: string; rate_bps: number | null; amount_cents: number; }
interface Billing {
  state: string; reason: string | null; trial_ends_at: string | null; grace_ends_at: string | null; paid_through: string | null;
  current_period_end: string | null; days_left: number | null; beta_until: string | null; stripe: boolean;
  cancel_at_period_end: boolean; read_only: boolean; message: string | null; monthly_cents: number;
  monthly_description: string; province: string | null; taxes: TaxLine[]; online_payment: boolean; test_mode: boolean;
}
interface Subscription { plan: { code: string; name: string }; plans: PlanOption[]; billing: Billing; }
export interface SubInvoice {
  id: string; number: string; status: string; period_start: string; period_end: string; plan_code: string | null;
  description: string | null; subtotal_cents: number; tax_lines: TaxLine[]; tax_cents: number; total_cents: number;
  currency: string; due_on: string | null; paid_at: string | null; paid_via: string | null; payment_method: string | null;
  reference: string | null; void_reason: string | null; hosted_url: string | null; pdf_url: string | null; created_at: string;
}

export const STATE_LABEL: Record<string, string> = {
  beta: 'Beta tester', trialing: 'Free trial', active: 'Active', past_due: 'Past due', read_only: 'Read-only',
};
export const STATE_BADGE: Record<string, string> = {
  beta: 'text-bg-info', trialing: 'text-bg-info', active: 'text-bg-success', past_due: 'text-bg-warning', read_only: 'text-bg-danger',
};
export const INVOICE_BADGE: Record<string, string> = {
  open: 'text-bg-warning', paid: 'text-bg-success', void: 'text-bg-secondary', uncollectible: 'text-bg-danger',
};

/** The owner's Tablyx billing (Phase 8b): the account's state, paying for the plan through Stripe Checkout (card details
 *  stay with Stripe), the Stripe customer portal, and Tablyx invoices. Until online payment is on, Tablyx invoices by
 *  hand (e-transfer or cheque) and records the payment. */
@Component({
  selector: 'app-billing',
  imports: [DatePipe, MoneyPipe, FormsModule, RouterLink],
  template: `
    <h1 class="h4 mb-3">Billing</h1>
    @if (returned() === 'done') {
      <div class="alert alert-success" data-testid="checkout-done"><i class="bi bi-check-circle me-1"></i>Thank you. Your payment is being confirmed by
        Stripe; this page updates within a minute.</div>
    } @else if (returned() === 'cancelled') {
      <div class="alert alert-secondary" data-testid="checkout-cancelled">Checkout was cancelled. Nothing was charged.</div>
    }
    @if (s(); as s) {
      @let b = s.billing;
      <div class="row g-3 mb-4">
        <div class="col-lg-6"><div class="card h-100"><div class="card-body" data-testid="billing-state" [attr.data-state]="b.state">
          <div class="d-flex align-items-center mb-2">
            <div class="me-auto"><div class="small text-secondary">Account</div>
              <div class="fs-4 fw-semibold">{{ s.plan.name }} <span class="badge fs-6 align-middle" [class]="stateBadge[b.state]">{{ stateLabel[b.state] }}</span></div></div>
          </div>
          @switch (b.state) {
            @case ('beta') { <p class="mb-0">Free until {{ b.beta_until | date: 'longDate' }} as a beta tester. Thank you for helping us test Tablyx.</p> }
            @case ('trialing') {
              <p class="mb-0" data-testid="trial-days">Your free trial ends {{ b.trial_ends_at | date: 'longDate' }}
                (<strong>{{ b.days_left }} day{{ b.days_left === 1 ? '' : 's' }} left</strong>). Choose a plan before then to keep taking orders.</p> }
            @case ('past_due') {
              <p class="mb-0 text-warning-emphasis">
                @if (b.reason === 'period_ended') { Your paid period ended {{ b.paid_through | date: 'longDate' }}. }
                @else { A payment did not go through. }
                Orders stop on {{ b.grace_ends_at | date: 'longDate' }} ({{ b.days_left }} day{{ b.days_left === 1 ? '' : 's' }} left).</p> }
            @case ('read_only') {
              <p class="text-danger-emphasis mb-1" data-testid="read-only-message">{{ b.message }}</p>
              <p class="small text-secondary mb-0">Nothing has been deleted. Open orders can be finished, and sign-in, reports and exports still work.</p> }
            @default {
              @if (b.stripe && b.current_period_end) {
                <p class="mb-0">Paid by card through Stripe. {{ b.cancel_at_period_end ? 'Ends' : 'Renews' }} {{ b.current_period_end | date: 'longDate' }}.</p>
              } @else if (b.paid_through) { <p class="mb-0">Paid through {{ b.paid_through | date: 'longDate' }}.</p> }
              @else { <p class="mb-0">Your account is active.</p> }
            }
          }
        </div></div></div>
        <div class="col-lg-6"><div class="card h-100"><div class="card-body">
          <div class="small text-secondary">Monthly price</div>
          <div class="fs-4 fw-semibold" data-testid="monthly">{{ b.monthly_cents | money }}</div>
          <div class="small text-secondary mb-2">{{ b.monthly_description }}</div>
          @for (t of b.taxes; track t.name) { <div class="small">+ {{ t.name }} {{ t.rate_bps! / 100 }}%: {{ t.amount_cents | money }}</div> }
          @if (!b.taxes.length) { <div class="small text-secondary">Plus applicable tax.</div> }
          <a class="small" routerLink="/admin/plan">Compare plans and limits</a>
        </div></div></div>
      </div>

      <div class="card mb-4"><div class="card-body">
        <h2 class="h6">Pay for Tablyx</h2>
        @if (b.online_payment) {
          @if (b.test_mode) { <div class="alert alert-info py-2 small"><i class="bi bi-cone-striped me-1"></i>Stripe test mode: no real card is charged.</div> }
          @if (b.stripe) {
            <p class="small">Change your card or plan, download receipts, or cancel in the Stripe billing portal.</p>
            <button class="btn btn-brand" (click)="portal()" [disabled]="busy()" data-testid="open-portal"><i class="bi bi-box-arrow-up-right me-1"></i>Manage billing</button>
          } @else {
            <div class="row g-2 align-items-end">
              <div class="col-sm-6 col-lg-4"><label class="form-label small" for="plan">Plan</label>
                <select id="plan" class="form-select" [(ngModel)]="planCode" data-testid="checkout-plan">
                  @for (p of s.plans; track p.code) {
                    <option [value]="p.code" [disabled]="!p.online_payment">{{ p.name }} · {{ p.price_cents | money }}/month{{ p.online_payment ? '' : ' (not available online yet)' }}</option>
                  }
                </select></div>
              <div class="col-auto"><button class="btn btn-brand" (click)="checkout()" [disabled]="busy() || !canCheckout()" data-testid="checkout">
                <i class="bi bi-credit-card me-1"></i>Pay by card</button></div>
            </div>
            <p class="small text-secondary mt-2 mb-0">You are sent to Stripe to enter your card. Tablyx never sees or stores card details.</p>
          }
        } @else {
          <p class="mb-0" data-testid="pay-by-etransfer">Online payment is not switched on yet. Tablyx sends you an invoice by email; pay it by Interac
            e-Transfer or cheque, and your account is updated as soon as the payment is recorded. Questions: contact Tablyx support.</p>
        }
      </div></div>

      <h2 class="h5 mb-3">Invoices</h2>
      @if (invoices().length) {
        <div class="table-responsive"><table class="table table-sm align-middle" data-testid="invoices">
          <thead><tr><th>Number</th><th>Period</th><th>Description</th><th class="text-end">Total</th><th>Status</th><th></th></tr></thead>
          <tbody>
            @for (i of invoices(); track i.id) {
              <tr [attr.data-invoice]="i.number">
                <td class="text-nowrap">{{ i.number }}</td>
                <td class="text-nowrap small">{{ i.period_start | date: 'mediumDate' }} – {{ i.period_end | date: 'mediumDate' }}</td>
                <td class="small">{{ i.description }}
                  @for (t of i.tax_lines; track t.name) { <div class="text-secondary">{{ i.subtotal_cents | money }} + {{ t.name }} {{ t.amount_cents | money }}</div> }</td>
                <td class="text-end">{{ i.total_cents | money }}</td>
                <td><span class="badge text-capitalize" [class]="invBadge[i.status]">{{ i.status }}</span>
                  @if (i.paid_at) { <div class="small text-secondary">{{ i.paid_at | date: 'mediumDate' }}{{ i.payment_method ? ' · ' + method(i.payment_method) : '' }}</div> }</td>
                <td class="text-end text-nowrap">
                  @if (i.hosted_url) { <a class="btn btn-sm btn-outline-secondary" [href]="i.hosted_url" target="_blank" rel="noopener">View</a> }
                  @if (i.pdf_url) { <a class="btn btn-sm btn-outline-secondary ms-1" [href]="i.pdf_url" target="_blank" rel="noopener">PDF</a> }
                </td>
              </tr>
            }
          </tbody>
        </table></div>
      } @else { <p class="text-secondary" data-testid="no-invoices">No invoices yet.</p> }
    } @else { <div class="text-center p-5"><span class="spinner-border"></span></div> }`,
})
export class BillingPage {
  private api = inject(Api).admin;
  private session = inject(AdminSession);
  private toasts = inject(Toasts);
  s = signal<Subscription | null>(null);
  invoices = signal<SubInvoice[]>([]);
  busy = signal(false);
  planCode = '';
  returned = signal(inject(ActivatedRoute).snapshot.queryParamMap.get('checkout'));
  stateLabel = STATE_LABEL;
  stateBadge = STATE_BADGE;
  invBadge = INVOICE_BADGE;
  canCheckout = computed(() => !!this.s()?.plans.length);

  constructor() {
    this.load();
    if (this.returned() === 'done') setTimeout(() => this.load(), 5000);  // the webhook usually lands within seconds
  }

  async load() {
    try {
      const [s, inv] = await Promise.all([this.api.get<Subscription>('/subscription'), this.api.get<SubInvoice[]>('/subscription/invoices')]);
      this.s.set(s);
      this.invoices.set(inv);
      this.planCode ||= (s.plans.find((p) => p.current && p.online_payment) ?? s.plans.find((p) => p.online_payment))?.code ?? s.plan.code;
      this.session.me.set(await this.api.get<Me>('/auth/me'));  // keeps the banner in step
    } catch (e) { this.toasts.error(e); }
  }

  method(m: string) { return ({ etransfer: 'e-Transfer', cheque: 'cheque', card: 'card', other: 'other' } as Record<string, string>)[m] ?? m; }

  async checkout() {
    this.busy.set(true);
    try {
      const r = await this.api.post<{ url: string }>('/subscription/checkout', { plan_code: this.planCode || null });
      window.location.assign(r.url);
    } catch (e) { this.toasts.error(e); this.busy.set(false); }
  }

  async portal() {
    this.busy.set(true);
    try {
      const r = await this.api.post<{ url: string }>('/subscription/portal');
      window.location.assign(r.url);
    } catch (e) { this.toasts.error(e); this.busy.set(false); }
  }
}
