import { DatePipe, DecimalPipe } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Api, openBlob } from '../../core/api';
import {
  Address, CancelPreview, CateringEvent, CateringPackage, CateringSettings, DIETARY_LABEL, DIETARY_TAGS, LineIn, LineKind,
  dietaryText, fromLocalInput, priceText, stageBadge, tierText, toLocalInput,
} from '../../core/catering';
import { Product } from '../../core/models';
import { Modal } from '../../shared/modal';
import { MoneyPipe, toCents, toDollars } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

interface Row { kind: LineKind; package_id: string | null; product_id: string | null; variant_id: string | null; modifier_ids: string[];
  name: string; price: number | null; tax_category_id: string | null; quantity: number; notes: string; label: string; detail: string; }
interface Details {
  event_name: string; event_at: string; serve_at: string; guest_count: number; fulfillment: 'pickup' | 'delivery'; address: Address;
  contact_name: string; contact_email: string; contact_phone: string; company: string; event_instructions: string;
  counts: Record<string, number>; dietary_notes: string; internal_notes: string; deposit_percent: number | null;
}

/** One catering order: event details, the custom menu, quote, acceptance, deposit and balance, cancellation. */
@Component({
  selector: 'app-catering-event',
  imports: [FormsModule, RouterLink, Modal, MoneyPipe, DatePipe, DecimalPipe],
  styles: `.sticky { position: sticky; top: 1rem; } .qty { width: 90px; } .price { width: 120px; } .comp { font-size: .8rem; }`,
  template: `
    <div class="d-flex align-items-center mb-3 gap-2 flex-wrap">
      <a class="btn btn-link px-0 me-2" routerLink="/admin/catering"><i class="bi bi-arrow-left"></i> Catering</a>
      @if (ev(); as e) {
        <h1 class="h3 mb-0 me-2">#{{ e.order_number }} {{ e.event_name || e.contact_name }}</h1>
        <span class="badge fs-6" [class]="badge(e.stage).cls" data-test="stage">{{ badge(e.stage).label }}</span>
        @if (e.source === 'online') { <span class="badge text-bg-light border">Online request</span> }
        @if (e.overdue) { <span class="badge text-bg-danger">Balance overdue</span> }
        <div class="ms-auto d-flex gap-2 flex-wrap">
          @if (['draft', 'quoted', 'expired'].includes(e.status)) {
            <button class="btn btn-primary" [disabled]="busy()" (click)="act('send-quote', 'Quote sent')" data-test="send-quote">
              <i class="bi bi-send me-1"></i>{{ e.quote_version ? 'Send new quote' : 'Send quote' }}</button>
            <button class="btn btn-outline-primary" [disabled]="busy()" (click)="act('accept', 'Acceptance recorded')" title="The customer agreed by phone or in person">Record acceptance</button>
          }
          @if (['draft', 'quoted', 'accepted', 'expired'].includes(e.status)) {
            <button class="btn btn-outline-success" [disabled]="busy()" (click)="act('confirm', 'Confirmed')" data-test="confirm">Confirm without deposit</button>
          }
          @if (e.status === 'confirmed' && e.fire_at) {
            <button class="btn btn-outline-danger" [disabled]="busy()" (click)="act('send-to-kitchen', 'Sent to the kitchen')"><i class="bi bi-fire me-1"></i>Start production now</button>
          }
          <div class="btn-group">
            <button class="btn btn-outline-secondary" (click)="pdf('quote')"><i class="bi bi-file-earmark-pdf me-1"></i>Quote</button>
            <button class="btn btn-outline-secondary" (click)="pdf('invoice')">Invoice</button>
          </div>
          @if (['draft', 'quoted', 'expired'].includes(e.status) && !e.paid_cents) {
            <button class="btn btn-outline-danger" (click)="declining.set(true)">Decline</button>
          } @else if (['accepted', 'confirmed'].includes(e.status) && e.order_status === 'open') {
            <button class="btn btn-outline-danger" (click)="openCancel()" data-test="cancel">Cancel…</button>
          }
        </div>
      } @else { <h1 class="h3 mb-0">New catering order</h1> }
    </div>

    @if (ev()?.status === 'cancelled' || ev()?.status === 'declined') {
      <div class="alert alert-secondary"><strong>{{ ev()!.status === 'cancelled' ? 'Cancelled' : 'Declined' }}</strong>
        {{ ev()!.cancelled_at | date: 'medium' }} by {{ ev()!.cancelled_by }} · {{ ev()!.cancel_reason }}
        @if (ev()!.status === 'cancelled') { · kept {{ ev()!.kept_cents ?? 0 | money }} }
        @if (ev()!.refund_owed_cents > 0) { <div class="mt-1 fw-semibold text-danger">Refund {{ ev()!.refund_owed_cents | money }} at the POS (paid in person).</div> }
      </div>
    }

    <div class="row g-3">
      <div class="col-lg-8">
        <!-- details -->
        <div class="card mb-3"><div class="card-header d-flex align-items-center"><strong class="me-auto">Event</strong>
          @if (ev() && editable()) { <button class="btn btn-sm btn-primary" [disabled]="busy()" (click)="saveDetails()" data-test="save-details">Save details</button> }</div>
          <div class="card-body">
            <fieldset [disabled]="!editable()" class="row g-2">
              <div class="col-md-6"><label class="form-label small" for="en">Event name</label><input id="en" class="form-control" [(ngModel)]="d.event_name" placeholder="e.g. Board lunch"></div>
              <div class="col-md-3"><label class="form-label small" for="ea">Event starts</label><input id="ea" class="form-control" type="datetime-local" [(ngModel)]="d.event_at" data-test="event-at"></div>
              <div class="col-md-3"><label class="form-label small" for="gc">Guests</label><input id="gc" class="form-control" type="number" min="1" [(ngModel)]="d.guest_count" data-test="guests"></div>
              <div class="col-md-3"><label class="form-label small" for="ff">Fulfillment</label>
                <select id="ff" class="form-select" [(ngModel)]="d.fulfillment"><option value="pickup">Pickup</option><option value="delivery">Delivery</option></select></div>
              <div class="col-md-3"><label class="form-label small" for="sa">{{ d.fulfillment === 'delivery' ? 'Deliver by' : 'Pickup at' }}</label>
                <input id="sa" class="form-control" type="datetime-local" [(ngModel)]="d.serve_at" title="Defaults to the event start"></div>
              @if (d.fulfillment === 'delivery') {
                <div class="col-md-6"><label class="form-label small" for="a1">Delivery address</label><input id="a1" class="form-control" [(ngModel)]="d.address.line1" placeholder="Street" data-test="addr"></div>
                <div class="col-md-3"><input class="form-control" [(ngModel)]="d.address.line2" placeholder="Suite / floor" aria-label="Suite"></div>
                <div class="col-md-3"><input class="form-control" [(ngModel)]="d.address.city" placeholder="City" aria-label="City"></div>
                <div class="col-md-2"><input class="form-control" [(ngModel)]="d.address.province" placeholder="Prov." aria-label="Province" maxlength="2"></div>
                <div class="col-md-3"><input class="form-control" [(ngModel)]="d.address.postal_code" placeholder="Postal code" aria-label="Postal code"></div>
                <div class="col-md-4"><input class="form-control" [(ngModel)]="d.address.instructions" placeholder="Delivery instructions" aria-label="Delivery instructions"></div>
              }
              <div class="col-12"><hr class="my-1"></div>
              <div class="col-md-4"><label class="form-label small" for="cn">Contact name</label><input id="cn" class="form-control" [(ngModel)]="d.contact_name" data-test="contact-name"></div>
              <div class="col-md-4"><label class="form-label small" for="ce">Email</label><input id="ce" class="form-control" type="email" [(ngModel)]="d.contact_email" data-test="contact-email"></div>
              <div class="col-md-4"><label class="form-label small" for="cp">Phone</label><input id="cp" class="form-control" [(ngModel)]="d.contact_phone"></div>
              <div class="col-md-6"><label class="form-label small" for="co">Company</label><input id="co" class="form-control" [(ngModel)]="d.company"></div>
              <div class="col-12"><label class="form-label small" for="ei">Event instructions (shown to the customer and on the quote)</label>
                <textarea id="ei" class="form-control" rows="2" [(ngModel)]="d.event_instructions" placeholder="Set-up, serving, access, contact on the day…"></textarea></div>
              <div class="col-12"><label class="form-label small mb-1">Dietary requirements (number of guests)</label>
                <div class="d-flex flex-wrap gap-2">
                  @for (t of tags; track t) {
                    <div class="input-group input-group-sm w-auto"><span class="input-group-text">{{ dietLabel[t] }}</span>
                      <input class="form-control" style="width: 64px" type="number" min="0" [(ngModel)]="d.counts[t]" [attr.aria-label]="dietLabel[t]"></div>
                  }
                </div>
                <input class="form-control mt-2" [(ngModel)]="d.dietary_notes" placeholder="Allergies and other notes (sent to the kitchen)" aria-label="Dietary notes" data-test="dietary-notes"></div>
              <div class="col-12"><label class="form-label small" for="in">Internal notes (staff only)</label>
                <textarea id="in" class="form-control" rows="2" [(ngModel)]="d.internal_notes"></textarea></div>
            </fieldset>
          </div></div>

        <!-- menu -->
        <div class="card mb-3"><div class="card-header d-flex align-items-center gap-2"><strong class="me-auto">Menu</strong>
          @if (menuEditable()) {
            <select class="form-select form-select-sm w-auto" #pk (change)="addPackage(pk.value); pk.value = ''" aria-label="Add package" data-test="add-package">
              <option value="">+ Package…</option>@for (p of packages(); track p.id) { <option [value]="p.id">{{ p.name }} ({{ price(p) }})</option> }</select>
            <select class="form-select form-select-sm w-auto" #pr (change)="addProduct(pr.value); pr.value = ''" aria-label="Add menu item">
              <option value="">+ Menu item…</option>@for (p of products(); track p.id) { <option [value]="p.id">{{ p.name }}</option> }</select>
            <button class="btn btn-sm btn-outline-secondary text-nowrap" (click)="addCustom()">+ Custom line</button>
          }</div>
          <div class="table-responsive"><table class="table align-middle mb-0">
            <thead><tr><th>Item</th><th class="qty">Qty</th><th class="price text-end">Unit</th><th class="text-end">Amount</th><th></th></tr></thead>
            <tbody>
              @for (r of rows(); track $index; let i = $index) {
                <tr>
                  <td>@if (r.kind === 'custom') {
                      <input class="form-control form-control-sm mb-1" [(ngModel)]="r.name" placeholder="Description" [disabled]="!menuEditable()" aria-label="Description">
                    } @else { <div class="fw-semibold">{{ r.label }}</div> }
                    @if (r.detail) { <div class="comp text-secondary">{{ r.detail }}</div> }
                    <input class="form-control form-control-sm mt-1" [(ngModel)]="r.notes" placeholder="Note" [disabled]="!menuEditable()" aria-label="Line note"></td>
                  <td><input class="form-control form-control-sm" type="number" min="1" [(ngModel)]="r.quantity" [disabled]="!menuEditable()" aria-label="Quantity"></td>
                  <td class="text-end">@if (r.kind === 'custom') {
                      <input class="form-control form-control-sm text-end" type="number" min="0" step="0.01" [(ngModel)]="r.price" [disabled]="!menuEditable()" aria-label="Unit price">
                    } @else { {{ toCentsN(r.price) | money }} }</td>
                  <td class="text-end">{{ toCentsN(r.price) * (r.quantity || 0) | money }}</td>
                  <td class="text-end">@if (menuEditable()) { <button class="btn btn-sm btn-link text-danger" (click)="remove(i)" aria-label="Remove"><i class="bi bi-x-lg"></i></button> }</td>
                </tr>
              } @empty { <tr><td colspan="5" class="text-secondary text-center py-3">Add packages, menu items or custom lines.</td></tr> }
            </tbody>
          </table></div>
          <div class="card-body border-top">
            <div class="row g-2 align-items-end">
              <div class="col-auto"><label class="form-label small" for="dt">Discount</label>
                <div class="input-group input-group-sm"><select id="dt" class="form-select" style="max-width: 110px" [(ngModel)]="discountType" [disabled]="!menuEditable()">
                  <option [ngValue]="null">None</option><option value="percent">%</option><option value="amount">$</option></select>
                  <input class="form-control" style="width: 90px" type="number" min="0" [(ngModel)]="discountValue" [disabled]="!menuEditable() || !discountType" aria-label="Discount value"></div></div>
              @if (d.fulfillment === 'delivery') {
                <div class="col-auto"><label class="form-label small" for="df">Delivery fee $</label>
                  <input id="df" class="form-control form-control-sm" style="width: 110px" type="number" min="0" step="0.01" [(ngModel)]="deliveryFee" [disabled]="!menuEditable()"></div>
              }
              <div class="col text-end">
                @if (ev() && menuEditable()) { <button class="btn btn-primary" [disabled]="busy()" (click)="saveMenu()" data-test="save-menu">Save menu</button> }
                @if (!ev()) { <button class="btn btn-primary btn-lg" [disabled]="busy()" (click)="create()" data-test="create">Create catering order</button> }
              </div>
            </div>
            @if (ev()?.status === 'quoted') { <div class="small text-secondary mt-2">Changing the menu or details of a sent quote takes it back to draft: send the new version.</div> }
          </div>
        </div>
      </div>

      <!-- money -->
      <div class="col-lg-4">
        <div class="sticky">
          @if (ev(); as e) {
            <div class="card mb-3"><div class="card-body">
              <dl class="row mb-0 small">
                <dt class="col-7 fw-normal">Subtotal</dt><dd class="col-5 text-end mb-1">{{ e.subtotal_cents | money }}</dd>
                @if (e.discount_cents) { <dt class="col-7 fw-normal">Discount</dt><dd class="col-5 text-end mb-1">−{{ e.discount_cents | money }}</dd> }
                @if (e.delivery_fee_cents) { <dt class="col-7 fw-normal">Delivery</dt><dd class="col-5 text-end mb-1">{{ e.delivery_fee_cents | money }}</dd> }
                @for (t of e.taxes; track t.name) { <dt class="col-7 fw-normal">{{ t.name }}</dt><dd class="col-5 text-end mb-1">{{ t.amount_cents | money }}</dd> }
                <dt class="col-7 fs-6">Total</dt><dd class="col-5 text-end fs-6 fw-bold mb-2" data-test="total">{{ e.total_cents | money }}</dd>
                <dt class="col-7 fw-normal">Deposit ({{ e.deposit_percent }}%)</dt>
                <dd class="col-5 text-end mb-1">{{ e.deposit_cents | money }} @if (e.deposit_paid) { <i class="bi bi-check-circle-fill text-success"></i> }</dd>
                <dt class="col-7 fw-normal">Paid</dt><dd class="col-5 text-end mb-1" data-test="paid">{{ e.paid_cents | money }}</dd>
                <dt class="col-7">Balance</dt><dd class="col-5 text-end fw-bold mb-1" [class.text-danger]="e.overdue">{{ e.balance_cents | money }}</dd>
                @if (e.balance_due_at) { <dt class="col-7 fw-normal text-secondary">Balance due</dt><dd class="col-5 text-end text-secondary mb-0">{{ e.balance_due_at | date: 'MMM d, h:mm a' }}</dd> }
              </dl>
              @if (['draft', 'quoted'].includes(e.status)) {
                <div class="input-group input-group-sm mt-2"><span class="input-group-text">Deposit %</span>
                  <input class="form-control" type="number" min="0" max="100" [(ngModel)]="d.deposit_percent" aria-label="Deposit percent">
                  <button class="btn btn-outline-secondary" (click)="saveDetails()">Set</button></div>
              }
              <p class="small text-secondary mt-2 mb-0"><i class="bi bi-info-circle me-1"></i>Take the deposit and balance at the POS (Catering tab), or the customer pays online from their quote link.</p>
            </div></div>

            @if (e.payments.length) {
              <div class="card mb-3"><div class="card-header"><strong>Payments</strong></div>
                <ul class="list-group list-group-flush small">
                  @for (p of e.payments; track p.id) {
                    <li class="list-group-item d-flex"><span class="me-auto">{{ p.created_at | date: 'MMM d, h:mm a' }} · {{ methodLabel(p.method) }}
                      @if (p.card_last4) { •••• {{ p.card_last4 }} } @if (p.state !== 'succeeded') { <em>({{ p.state }})</em> }</span>
                      <span>{{ p.amount_cents | money }} @if (p.refunded_cents) { <span class="text-danger">−{{ p.refunded_cents | money }}</span> }</span></li>
                  }
                </ul></div>
            }

            <div class="card mb-3"><div class="card-header"><strong>Customer link</strong></div><div class="card-body small">
              @if (e.status === 'draft' && e.source !== 'online') { <p class="text-secondary mb-2">The customer can open it once the quote is sent.</p> }
              <div class="input-group input-group-sm"><input class="form-control" [value]="e.customer_url" readonly aria-label="Customer link">
                <button class="btn btn-outline-secondary" (click)="copy(e.customer_url!)"><i class="bi bi-clipboard"></i></button></div>
              @if (e.quote_sent_at) { <div class="text-secondary mt-2">Quote v{{ e.quote_version }} sent {{ e.quote_sent_at | date: 'MMM d, h:mm a' }}
                @if (e.quote_expires_at && e.status === 'quoted') { · valid until {{ e.quote_expires_at | date: 'MMM d' }} }</div> }
              @if (e.accepted_at) { <div class="text-secondary">Accepted by {{ e.accepted_by }} {{ e.accepted_at | date: 'MMM d, h:mm a' }}</div> }
            </div></div>

            <div class="card mb-3"><div class="card-header"><strong>Kitchen</strong></div><div class="card-body small">
              @if (e.ready_at) { <div>Ready by <strong>{{ e.ready_at | date: 'EEE MMM d, h:mm a' }}</strong></div> }
              @if (e.fire_at) { <div>Goes to the kitchen {{ e.fire_at | date: 'EEE MMM d, h:mm a' }}</div> }
              @else if (e.status !== 'confirmed') { <div class="text-secondary">Scheduled for the kitchen once confirmed.</div> }
              @if (dietary(e)) { <div class="mt-1"><i class="bi bi-exclamation-triangle text-warning me-1"></i>{{ dietary(e) }}</div> }
            </div></div>

            <div class="card"><div class="card-header"><strong>Cancellation policy</strong> @if (e.accepted_at) { <span class="small text-secondary">(as agreed)</span> }</div>
              <ul class="list-group list-group-flush small">@for (t of e.policy; track t.min_hours) { <li class="list-group-item">{{ tier(t) }}</li> }</ul></div>
          } @else {
            <div class="card"><div class="card-body small text-secondary">
              Create the order, then send the quote. The customer gets a private link to view, download, accept and pay the deposit.
              @if (settings(); as s) { <div class="mt-2">Deposit {{ s.deposit_percent }}% · balance due {{ s.balance_due_days }} days before · quotes valid {{ s.quote_valid_days }} days.</div> }
            </div></div>
          }
        </div>
      </div>
    </div>

    @if (cancelPv(); as pv) {
      <app-modal title="Cancel catering" (closed)="cancelPv.set(null)">
        <p class="mb-2">{{ pv.hours_notice | number: '1.0-0' }} hours before the event.
          @if (pv.tier) { Policy: <strong>{{ tier(pv.tier) }}</strong> } @else { Not accepted yet: nothing is kept. }</p>
        <dl class="row small mb-2">
          <dt class="col-7 fw-normal">Total</dt><dd class="col-5 text-end mb-1">{{ pv.total_cents | money }}</dd>
          <dt class="col-7 fw-normal">Paid</dt><dd class="col-5 text-end mb-1">{{ pv.paid_cents | money }}</dd>
          <dt class="col-7">Kept</dt><dd class="col-5 text-end fw-bold mb-1" data-test="keep">{{ pv.keep_cents | money }}</dd>
          @if (pv.online_refund_cents) { <dt class="col-7 fw-normal">Refunded to the card automatically</dt><dd class="col-5 text-end mb-1">{{ pv.online_refund_cents | money }}</dd> }
          @if (pv.in_person_refund_cents) { <dt class="col-7 fw-normal">To refund at the POS</dt><dd class="col-5 text-end mb-1">{{ pv.in_person_refund_cents | money }}</dd> }
          @if (pv.owed_cents) { <dt class="col-7 fw-normal">Customer still owes</dt><dd class="col-5 text-end mb-1">{{ pv.owed_cents | money }}</dd> }
        </dl>
        <div class="input-group input-group-sm mb-2"><span class="input-group-text">Keep instead $</span>
          <input class="form-control" type="number" min="0" step="0.01" [(ngModel)]="keepOverride" placeholder="policy amount" aria-label="Keep amount">
          <button class="btn btn-outline-secondary" (click)="openCancel(true)">Recalculate</button></div>
        <label class="form-label small" for="cr">Reason</label>
        <input id="cr" class="form-control" [(ngModel)]="reason" placeholder="e.g. Event postponed" data-test="cancel-reason">
        <div footer><button class="btn btn-secondary me-2" (click)="cancelPv.set(null)">Keep the order</button>
          <button class="btn btn-danger" [disabled]="busy() || reason.trim().length < 1" (click)="cancel()" data-test="cancel-confirm">Cancel order</button></div>
      </app-modal>
    }
    @if (declining()) {
      <app-modal title="Decline catering" (closed)="declining.set(false)">
        <label class="form-label small" for="dr">Reason (sent to the customer)</label>
        <input id="dr" class="form-control" [(ngModel)]="reason" placeholder="e.g. Fully booked that day">
        <div footer><button class="btn btn-secondary me-2" (click)="declining.set(false)">Back</button>
          <button class="btn btn-danger" [disabled]="busy() || !reason.trim()" (click)="decline()">Decline</button></div>
      </app-modal>
    }`,
})
export class CateringEventPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  ctx = inject(AdminContext);
  ev = signal<CateringEvent | null>(null);
  packages = signal<CateringPackage[]>([]);
  products = signal<Product[]>([]);
  settings = signal<CateringSettings | null>(null);
  rows = signal<Row[]>([]);
  busy = signal(false);
  cancelPv = signal<CancelPreview | null>(null);
  declining = signal(false);
  editable = computed(() => { const e = this.ev(); return !e || ['draft', 'quoted', 'accepted', 'confirmed', 'expired'].includes(e.status); });
  menuEditable = computed(() => this.editable() && !(this.ev()?.lines.some((l) => l.status === 'sent')));
  d: Details = this.blank();
  discountType: 'percent' | 'amount' | null = null;
  discountValue: number | null = null;
  deliveryFee: number | null = null;
  keepOverride: number | null = null;
  reason = '';
  tags = DIETARY_TAGS;
  dietLabel = DIETARY_LABEL;
  badge = stageBadge;
  tier = tierText;
  price = priceText;
  toCentsN = (v: number | null) => toCents(v);

  async ngOnInit() {
    await this.ctx.load();
    const rid = this.ctx.restaurant()?.id;
    const loc = this.ctx.location();
    try {
      const [pk, pr, s] = await Promise.all([
        this.api.get<CateringPackage[]>('/catering/packages', { restaurant_id: rid, include_inactive: false }),
        this.api.get<Product[]>('/products', { restaurant_id: rid }),
        loc ? this.api.get<CateringSettings>(`/locations/${loc.id}/catering-settings`) : Promise.resolve(null)]);
      this.packages.set(pk); this.products.set(pr.filter((p) => p.is_active)); this.settings.set(s);
      if (s && this.deliveryFee === null) this.deliveryFee = s.delivery_fee_cents / 100;
    } catch (e) { this.toasts.error(e); }
    const id = this.route.snapshot.paramMap.get('id');
    if (id && id !== 'new') await this.load(id);
  }

  private blank(): Details {
    return { event_name: '', event_at: '', serve_at: '', guest_count: 20, fulfillment: 'pickup',
      address: { line1: '', line2: '', city: this.ctx?.location()?.city ?? '', province: this.ctx?.location()?.province ?? '', postal_code: '', instructions: '' },
      contact_name: '', contact_email: '', contact_phone: '', company: '', event_instructions: '', counts: {}, dietary_notes: '', internal_notes: '', deposit_percent: null };
  }

  async load(id: string) {
    try { this.fill(await this.api.get<CateringEvent>(`/catering/events/${id}`)); } catch (e) { this.toasts.error(e); }
  }

  private fill(e: CateringEvent) {
    this.ev.set(e);
    this.d = {
      event_name: e.event_name ?? '', event_at: toLocalInput(e.event_at), serve_at: toLocalInput(e.serve_at), guest_count: e.guest_count,
      fulfillment: e.fulfillment, address: { ...this.blank().address, ...(e.address ?? {}) }, contact_name: e.contact_name,
      contact_email: e.contact_email ?? '', contact_phone: e.contact_phone ?? '', company: e.company ?? '', event_instructions: e.event_instructions ?? '',
      counts: { ...e.dietary.counts }, dietary_notes: e.dietary.notes ?? '', internal_notes: e.internal_notes ?? '', deposit_percent: e.deposit_percent,
    };
    this.discountType = e.discount_type; this.discountValue = e.discount_value === null ? null : Number(e.discount_value);
    this.deliveryFee = toDollars(e.delivery_fee_cents);
    this.rows.set(e.lines.map((l) => ({
      kind: l.kind, package_id: l.package_id, product_id: l.product_id, variant_id: l.variant_id, modifier_ids: l.modifier_ids,
      name: l.name, price: (l.unit_price_cents + l.modifiers_cents) / 100, tax_category_id: l.tax_category_id, quantity: l.quantity, notes: l.notes ?? '',
      label: l.name + (l.variant_name ? ` · ${l.variant_name}` : ''),
      detail: [l.modifiers.join(', '), l.components.map((c) => `${c.quantity} × ${c.name}`).join(', ')].filter(Boolean).join(' · '),
    })));
  }

  // ---- menu rows ----
  addPackage(id: string) {
    const p = this.packages().find((x) => x.id === id); if (!p) return;
    const qty = p.pricing === 'per_person' ? Math.max(this.d.guest_count || 1, p.min_quantity) : Math.max(Math.ceil((this.d.guest_count || 1) / (p.serves || 1)), p.min_quantity);
    this.rows.update((r) => [...r, { kind: 'package', package_id: p.id, product_id: null, variant_id: null, modifier_ids: [], name: p.name, price: p.price_cents / 100,
      tax_category_id: null, quantity: qty, notes: '', label: `${p.name} · ${p.pricing === 'per_person' ? 'per person' : 'serves ' + p.serves}`,
      detail: p.items.map((i) => i.name).join(', ') }]);
  }
  addProduct(id: string) {
    const p = this.products().find((x) => x.id === id); if (!p) return;
    const v = p.variants.find((x) => x.is_default) ?? p.variants[0];
    this.rows.update((r) => [...r, { kind: 'product', package_id: null, product_id: p.id, variant_id: v?.id ?? null, modifier_ids: [], name: p.name,
      price: (v ? v.price_cents : p.base_price_cents) / 100, tax_category_id: null, quantity: this.d.guest_count || 1, notes: '',
      label: p.name + (v ? ` · ${v.name}` : ''), detail: '' }]);
  }
  addCustom() {
    this.rows.update((r) => [...r, { kind: 'custom', package_id: null, product_id: null, variant_id: null, modifier_ids: [], name: '', price: null,
      tax_category_id: null, quantity: 1, notes: '', label: '', detail: '' }]);
  }
  remove(i: number) { this.rows.update((r) => r.filter((_, j) => j !== i)); }

  private lines(): LineIn[] {
    return this.rows().map((r) => {
      const base = { kind: r.kind, quantity: Math.max(1, Math.round(r.quantity || 1)), notes: r.notes.trim() || null };
      if (r.kind === 'package') return { ...base, package_id: r.package_id };
      if (r.kind === 'product') return { ...base, product_id: r.product_id, variant_id: r.variant_id, modifiers: r.modifier_ids.map((m) => ({ modifier_id: m })) };
      return { ...base, name: r.name.trim(), unit_price_cents: toCents(r.price), tax_category_id: r.tax_category_id };
    });
  }

  private details() {
    const d = this.d;
    if (!d.event_at) throw new Error('Choose when the event starts');
    const counts = Object.fromEntries(Object.entries(d.counts).filter(([, n]) => (n ?? 0) > 0));
    return {
      event_name: d.event_name.trim() || null, event_at: fromLocalInput(d.event_at), serve_at: d.serve_at ? fromLocalInput(d.serve_at) : null,
      guest_count: d.guest_count, fulfillment: d.fulfillment,
      address: d.fulfillment === 'delivery' ? { ...d.address, line2: d.address.line2 || null, instructions: d.address.instructions || null } : null,
      contact_name: d.contact_name.trim(), contact_email: d.contact_email.trim() || null, contact_phone: d.contact_phone.trim() || null,
      company: d.company.trim() || null, event_instructions: d.event_instructions.trim() || null,
      dietary: { counts, notes: d.dietary_notes.trim() || null },
    };
  }

  private async run(fn: () => Promise<CateringEvent>, ok: string) {
    this.busy.set(true);
    try { this.fill(await fn()); this.toasts.success(ok); return true; }
    catch (e) { this.toasts.error(e); return false; }
    finally { this.busy.set(false); }
  }

  async create() {
    const loc = this.ctx.location(); if (!loc) return;
    let body;
    try { body = { location_id: loc.id, ...this.details(), lines: this.lines(), internal_notes: this.d.internal_notes.trim() || null }; }
    catch (e) { this.toasts.error(e); return; }
    if (await this.run(() => this.api.post<CateringEvent>('/catering/events', body), 'Catering order created')) {
      const e = this.ev()!;
      if (this.discountType || (this.d.fulfillment === 'delivery' && this.deliveryFee !== null && toCents(this.deliveryFee) !== e.delivery_fee_cents)) await this.saveMenu();
      this.router.navigate(['/admin/catering', e.id], { replaceUrl: true });
    }
  }
  async saveDetails() {
    const e = this.ev()!;
    let body;
    try { body = { ...this.details(), internal_notes: this.d.internal_notes.trim() || null, deposit_percent: this.d.deposit_percent }; }
    catch (err) { this.toasts.error(err); return; }
    await this.run(() => this.api.patch<CateringEvent>(`/catering/events/${e.id}`, body), 'Saved');
  }
  async saveMenu() {
    const e = this.ev()!;
    await this.run(() => this.api.put<CateringEvent>(`/catering/events/${e.id}/lines`, {
      lines: this.lines(), discount_type: this.discountType, discount_value: this.discountType ? String(this.discountValue ?? 0) : null,
      delivery_fee_cents: this.d.fulfillment === 'delivery' ? toCents(this.deliveryFee) : 0,
    }), 'Menu saved');
  }
  async act(action: string, ok: string) {
    const e = this.ev()!;
    await this.run(() => this.api.post<CateringEvent>(`/catering/events/${e.id}/${action}`), ok);
  }
  async openCancel(recalc = false) {
    const e = this.ev()!;
    if (!recalc) { this.keepOverride = null; this.reason = ''; }
    try { this.cancelPv.set(await this.api.get<CancelPreview>(`/catering/events/${e.id}/cancel-preview`, { keep_cents: this.keepOverride === null ? null : toCents(this.keepOverride) })); }
    catch (err) { this.toasts.error(err); }
  }
  async cancel() {
    const e = this.ev()!;
    if (await this.run(() => this.api.post<CateringEvent>(`/catering/events/${e.id}/cancel`,
      { reason: this.reason.trim(), keep_cents: this.keepOverride === null ? null : toCents(this.keepOverride) }), 'Catering cancelled')) this.cancelPv.set(null);
  }
  async decline() {
    const e = this.ev()!;
    if (await this.run(() => this.api.post<CateringEvent>(`/catering/events/${e.id}/decline`, { reason: this.reason.trim() }), 'Declined')) this.declining.set(false);
  }
  async pdf(kind: 'quote' | 'invoice') {
    const e = this.ev(); if (!e) return;
    try { openBlob(await this.api.blob(`/catering/events/${e.id}/${kind}.pdf`), `catering-${e.order_number}-${kind}.pdf`); }
    catch (err) { this.toasts.error(err); }
  }
  copy(text: string) { navigator.clipboard?.writeText(text).then(() => this.toasts.success('Link copied')); }
  dietary(e: CateringEvent) { return [dietaryText(e.dietary), e.dietary.notes].filter(Boolean).join(' · '); }
  methodLabel(m: string) { return { cash: 'Cash', card_present: 'Card', card_online: 'Online card' }[m] ?? m; }
}
