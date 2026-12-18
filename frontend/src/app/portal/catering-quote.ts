import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { API_BASE } from '../core/api';
import { CancelPreview, PublicEvent, dietaryText, stageBadge, tierText } from '../core/catering';
import { MoneyPipe } from '../shared/money';
import { PaymentStart, PortalApi } from './portal-api';
import { StripePay } from './stripe-pay';

/** The customer's private catering page (/catering/<token>): the quote or invoice, accept it, pay the deposit or
 *  balance online, download the PDF, or cancel under the agreed policy. */
@Component({
  selector: 'app-catering-quote',
  imports: [FormsModule, DatePipe, MoneyPipe, StripePay],
  styles: `.brand-bar { background: var(--brand); } .logo { height: 32px; border-radius: 4px; background: #fff; }`,
  template: `
    @if (error()) {
      <div class="vh-100 d-flex align-items-center justify-content-center text-center p-3"><div>
        <i class="bi bi-box2-heart display-4 text-secondary"></i><h1 class="h4 mt-2">{{ error() }}</h1>
        <p class="text-secondary">Check the link in your email, or contact the restaurant.</p></div></div>
    } @else if (ev(); as e) {
      <div class="min-vh-100 d-flex flex-column" [style.--brand]="e.brand_color || '#0d6efd'">
        <nav class="navbar brand-bar px-3"><span class="navbar-brand text-white d-flex align-items-center">
          @if (e.logo_url) { <img [src]="e.logo_url" alt="" class="logo me-2"> }{{ e.store_name }} · Catering</span></nav>
        <div class="container py-4 flex-grow-1" style="max-width: 820px">
          <div class="d-flex align-items-center flex-wrap gap-2 mb-3">
            <h1 class="h3 mb-0 me-auto">{{ e.status === 'draft' ? 'Request' : (isInvoice(e) ? 'Invoice' : 'Quote') }} #{{ e.order_number }}</h1>
            <span class="badge fs-6" [class]="badge(e.stage).cls" data-test="cust-stage">{{ customerStage(e) }}</span>
            @if (e.status !== 'draft') { <a class="btn btn-outline-secondary" [href]="pdfUrl" target="_blank" rel="noopener"><i class="bi bi-file-earmark-pdf me-1"></i>PDF</a> }
          </div>

          @if (e.status === 'draft') { <div class="alert alert-info">Thanks! {{ e.store_name }} is preparing your quote. You'll get an email when it's ready.</div> }
          @if (e.status === 'expired') { <div class="alert alert-warning">This quote has expired. Contact {{ e.store_name }} for a new one.</div> }
          @if (e.status === 'cancelled') { <div class="alert alert-secondary">Cancelled {{ e.cancelled_at | date: 'medium' }}. @if (e.kept_cents) { Under the cancellation policy {{ e.kept_cents | money }} is kept. }</div> }
          @if (e.status === 'declined') { <div class="alert alert-secondary">{{ e.store_name }} can't take this order.</div> }
          @if (justPaid()) { <div class="alert alert-success"><i class="bi bi-check-circle-fill me-1"></i>Payment received. Thank you!</div> }

          <div class="card mb-3"><div class="card-body row">
            <div class="col-sm-6 mb-2">
              <div class="fw-semibold">{{ e.event_name || 'Catering' }}</div>
              <div>{{ e.event_at | date: 'EEEE MMMM d, y · h:mm a' }}</div>
              <div class="text-secondary">{{ e.guest_count }} guests</div>
            </div>
            <div class="col-sm-6 mb-2">
              @if (e.fulfillment === 'delivery' && e.address; as a) {
                <div><i class="bi bi-truck me-1"></i>Delivered by {{ e.serve_at | date: 'h:mm a' }}</div>
                <div class="text-secondary">{{ a.line1 }}@if (a.line2) {, {{ a.line2 }}}, {{ a.city }} {{ a.province }} {{ a.postal_code }}</div>
              } @else { <div><i class="bi bi-bag me-1"></i>Pickup {{ e.serve_at | date: 'h:mm a' }}</div><div class="text-secondary">{{ e.store_address }}</div> }
            </div>
            <div class="col-12 small text-secondary">{{ e.contact_name }} @if (e.company) { · {{ e.company }} } · {{ e.contact_email }}
              @if (dietary(e)) { <div><i class="bi bi-exclamation-triangle me-1"></i>{{ dietary(e) }}</div> }
              @if (e.event_instructions) { <div style="white-space: pre-line">{{ e.event_instructions }}</div> }</div>
          </div></div>

          @if (e.lines.length) {
            <div class="card mb-3"><table class="table mb-0">
              <tbody>
                @for (l of e.lines; track l.id) {
                  <tr><td><div class="fw-semibold">{{ l.quantity }} × {{ l.name }} @if (l.variant_name) { <span class="text-secondary fw-normal">· {{ l.variant_name }}</span> }</div>
                    @if (l.components.length) { <div class="small text-secondary">{{ comps(l) }}</div> }
                    @if (l.notes) { <div class="small fst-italic">{{ l.notes }}</div> }</td>
                    <td class="text-end">{{ l.line_total_cents | money }}</td></tr>
                }
                <tr><td class="text-end">Subtotal</td><td class="text-end">{{ e.subtotal_cents | money }}</td></tr>
                @if (e.discount_cents) { <tr><td class="text-end">Discount</td><td class="text-end">−{{ e.discount_cents | money }}</td></tr> }
                @if (e.delivery_fee_cents) { <tr><td class="text-end">Delivery</td><td class="text-end">{{ e.delivery_fee_cents | money }}</td></tr> }
                @for (t of e.taxes; track t.name) { <tr><td class="text-end">{{ t.name }}</td><td class="text-end">{{ t.amount_cents | money }}</td></tr> }
                <tr class="fw-bold fs-5"><td class="text-end">Total</td><td class="text-end" data-test="cust-total">{{ e.total_cents | money }}</td></tr>
                @if (e.paid_cents) {
                  <tr><td class="text-end">Paid</td><td class="text-end">−{{ e.paid_cents | money }}</td></tr>
                  <tr class="fw-bold"><td class="text-end">Balance</td><td class="text-end">{{ e.balance_cents | money }}</td></tr>
                }
              </tbody></table></div>
          }

          @if (e.can_accept) {
            <div class="card mb-3 border-primary"><div class="card-body">
              <h2 class="h5">Accept this quote</h2>
              @if (e.deposit_cents) { <p class="mb-2">A deposit of <strong>{{ e.deposit_cents | money }}</strong> ({{ e.deposit_percent }}%) confirms your booking.
                @if (e.balance_due_at) { The balance is due by {{ e.balance_due_at | date: 'MMM d, h:mm a' }}. } </p> }
              @if (e.quote_expires_at) { <p class="small text-secondary mb-2">Valid until {{ e.quote_expires_at | date: 'MMM d, h:mm a' }}.</p> }
              <div class="small mb-2"><strong>Cancellation policy</strong><ul class="mb-1">@for (t of e.policy; track t.min_hours) { <li>{{ tier(t) }}</li> }</ul>
                @if (e.terms) { <div class="text-secondary" style="white-space: pre-line">{{ e.terms }}</div> }</div>
              <div class="row g-2 align-items-center">
                <div class="col-md-5"><input class="form-control" [(ngModel)]="signName" placeholder="Type your full name" aria-label="Your name" data-test="accept-name"></div>
                <div class="col-md-7"><div class="form-check"><input id="ag" class="form-check-input" type="checkbox" [(ngModel)]="agree" data-test="accept-agree">
                  <label class="form-check-label small" for="ag">I accept this quote, the cancellation policy and the terms.</label></div></div>
              </div>
              <button class="btn btn-primary btn-lg mt-3" [disabled]="busy() || !agree || signName.trim().length < 2" (click)="accept()" data-test="accept">Accept quote</button>
            </div></div>
          }

          @if (e.can_pay) {
            <div class="card mb-3"><div class="card-body">
              <h2 class="h5">{{ e.deposit_due_cents > 0 ? 'Pay the deposit' : 'Pay the balance' }}</h2>
              @if (pay(); as p) {
                <app-stripe-pay [payment]="p" [returnUrl]="returnUrl" [email]="e.contact_email" (paid)="paid()" />
              } @else if (e.pay_online) {
                <div class="d-flex gap-2 flex-wrap">
                  @if (e.deposit_due_cents > 0) { <button class="btn btn-success btn-lg" [disabled]="busy()" (click)="startPay('deposit')" data-test="pay-deposit">Pay deposit {{ e.deposit_due_cents | money }}</button> }
                  <button class="btn btn-lg" [class]="e.deposit_due_cents > 0 ? 'btn-outline-success' : 'btn-success'" [disabled]="busy()" (click)="startPay('balance')">Pay {{ e.balance_cents | money }} in full</button>
                </div>
              } @else { <p class="mb-0 text-secondary">Online payment isn't available; please pay {{ e.store_name }} directly @if (e.store_phone) { ({{ e.store_phone }}) }.</p> }
            </div></div>
          }

          @if (e.payments.length) {
            <div class="card mb-3"><div class="card-header">Payments</div><ul class="list-group list-group-flush small">
              @for (p of e.payments; track p.id) { <li class="list-group-item d-flex"><span class="me-auto">{{ p.created_at | date: 'MMM d, y' }} @if (p.card_last4) { · •••• {{ p.card_last4 }} }</span>
                {{ p.amount_cents | money }} @if (p.refunded_cents) { <span class="text-danger ms-1">(refunded {{ p.refunded_cents | money }})</span> }</li> }
            </ul></div>
          }

          @if (e.can_cancel) {
            <div class="text-center mt-4">
              @if (!cancelPv()) { <button class="btn btn-link text-danger" (click)="previewCancel()" data-test="cust-cancel">Cancel this order</button> }
              @else {
                <div class="card border-danger text-start"><div class="card-body">
                  @let pv = cancelPv()!;
                  <p class="mb-1">@if (pv.tier) { {{ tier(pv.tier) }}. } @else { Nothing is charged before you accept. }</p>
                  @if (pv.keep_cents) { <p class="mb-1">Kept: <strong>{{ pv.keep_cents | money }}</strong></p> }
                  @if (pv.refund_cents) { <p class="mb-1">Refunded to you: <strong>{{ pv.refund_cents | money }}</strong></p> }
                  @if (pv.owed_cents) { <p class="mb-1 text-danger">Still owed: <strong>{{ pv.owed_cents | money }}</strong></p> }
                  <input class="form-control my-2" [(ngModel)]="reason" placeholder="Reason" aria-label="Reason">
                  <button class="btn btn-danger me-2" [disabled]="busy() || !reason.trim()" (click)="cancel()">Confirm cancellation</button>
                  <button class="btn btn-secondary" (click)="cancelPv.set(null)">Keep my order</button>
                </div></div>
              }
            </div>
          }
          <p class="small text-secondary text-center mt-4">{{ e.store_name }} · {{ e.store_address }} @if (e.store_phone) { · <a [href]="'tel:' + e.store_phone">{{ e.store_phone }}</a> }</p>
        </div>
      </div>
    } @else { <div class="vh-100 d-flex align-items-center justify-content-center"><span class="spinner-border"></span></div> }`,
})
export class CateringQuotePage {
  private api = inject(PortalApi);
  private route = inject(ActivatedRoute);
  ev = signal<PublicEvent | null>(null);
  error = signal<string | null>(null);
  busy = signal(false);
  pay = signal<PaymentStart | null>(null);
  justPaid = signal(false);
  cancelPv = signal<CancelPreview | null>(null);
  token = '';
  signName = ''; agree = false; reason = '';
  badge = stageBadge;
  tier = tierText;
  get pdfUrl() { return `${API_BASE}/public/catering/${this.token}/document.pdf`; }
  get returnUrl() { return location.href.split('?')[0] + '?paid=1'; }

  async ngOnInit() {
    this.token = this.route.snapshot.paramMap.get('token')!;
    this.justPaid.set(this.route.snapshot.queryParamMap.has('paid'));
    await this.load();
    if (this.ev()) { this.signName = this.ev()!.contact_name; document.title = `Catering #${this.ev()!.order_number} · ${this.ev()!.store_name}`; }
  }
  async load() {
    try { this.ev.set(await this.api.get<PublicEvent>(`/catering/${this.token}`)); }
    catch (e) { const err = e as { status?: number; message?: string }; this.error.set(err.status === 404 ? 'Catering order not found' : err.message ?? 'Something went wrong'); }
  }
  isInvoice(e: PublicEvent) { return ['accepted', 'confirmed', 'cancelled'].includes(e.status); }
  customerStage(e: PublicEvent) {
    return { draft: 'Request received', quoted: 'Waiting for your acceptance', accepted: e.deposit_due_cents > 0 ? 'Deposit due' : 'Accepted',
      confirmed: 'Confirmed', in_production: 'Being prepared', ready: 'Ready', completed: 'Completed', cancelled: 'Cancelled', declined: 'Declined',
      expired: 'Quote expired' }[e.stage] ?? e.stage;
  }
  dietary(e: PublicEvent) { return [dietaryText(e.dietary), e.dietary.notes].filter(Boolean).join(' · '); }
  comps(l: PublicEvent['lines'][number]) { return l.components.map((c) => `${c.quantity} × ${c.name}`).join(', '); }

  private async run(fn: () => Promise<void>) {
    this.busy.set(true);
    try { await fn(); } catch (e) { alert((e as Error).message); } finally { this.busy.set(false); }
  }
  accept() { return this.run(async () => { this.ev.set(await this.api.post<PublicEvent>(`/catering/${this.token}/accept`, { name: this.signName.trim(), agree: this.agree })); }); }
  startPay(what: 'deposit' | 'balance') { return this.run(async () => { this.pay.set(await this.api.post<PaymentStart>(`/catering/${this.token}/pay`, { what })); }); }
  async paid() {
    this.pay.set(null); this.justPaid.set(true);
    for (let i = 0; i < 5; i++) { await this.load(); if (this.ev()?.status === 'confirmed' || !this.ev()?.can_pay) break; await new Promise((r) => setTimeout(r, 1500)); }
  }
  previewCancel() { return this.run(async () => { this.cancelPv.set(await this.api.get<CancelPreview>(`/catering/${this.token}/cancel-preview`)); }); }
  cancel() { return this.run(async () => { this.ev.set(await this.api.post<PublicEvent>(`/catering/${this.token}/cancel`, { reason: this.reason.trim() })); this.cancelPv.set(null); }); }
}
