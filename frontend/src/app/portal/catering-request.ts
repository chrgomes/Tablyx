import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router } from '@angular/router';
import { DIETARY_LABEL, PublicCatering, fromLocalInput, priceText, tierText, toLocalInput } from '../core/catering';
import { MoneyPipe } from '../shared/money';
import { PortalApi } from './portal-api';

/** The customer's catering request: event, guests, packages and needs. The restaurant answers with a quote.
 *  Address /order/<slug>/catering (works whether or not regular online ordering is on). */
@Component({
  selector: 'app-catering-request',
  imports: [FormsModule, MoneyPipe],
  styles: `.pkg.selected { outline: 2px solid var(--bs-primary); } .pkg img { height: 140px; object-fit: cover; }`,
  template: `
    <div class="container py-4" style="max-width: 920px">
      @if (error()) { <div class="text-center py-5"><i class="bi bi-box2-heart display-4 text-secondary"></i><h1 class="h4 mt-2">{{ error() }}</h1></div> }
      @else if (done(); as r) {
        <div class="text-center py-5" data-test="request-done">
          <i class="bi bi-check-circle-fill text-success display-3"></i>
          <h1 class="h3 mt-3">Request #{{ r.order_number }} received</h1>
          <p class="text-secondary">{{ info()?.store_name }} will prepare your quote and email it to {{ email }}.</p>
          <a class="btn btn-primary" [href]="r.url">View your request</a>
        </div>
      } @else if (info(); as c) {
        <h1 class="h3 mb-1">Catering by {{ c.store_name }}</h1>
        <p class="text-secondary">Tell us about your event. We'll send you a quote to review and accept online. @if (c.deposit_percent) {A {{ c.deposit_percent }}% deposit confirms the booking.}</p>
        @if (!c.accepting) { <div class="alert alert-warning">We're not taking catering requests online right now. Please call the restaurant.</div> }
        @else {
          <form (ngSubmit)="submit()" #f="ngForm">
            <div class="card mb-3"><div class="card-body row g-2">
              <h2 class="h6 col-12">Your event</h2>
              <div class="col-md-6"><label class="form-label small" for="en">Event</label><input id="en" name="en" class="form-control" [(ngModel)]="eventName" placeholder="e.g. Office lunch"></div>
              <div class="col-md-4"><label class="form-label small" for="at">Date and time</label>
                <input id="at" name="at" class="form-control" type="datetime-local" [(ngModel)]="eventAt" [min]="minAt" [max]="maxAt" required data-test="req-at"></div>
              <div class="col-md-2"><label class="form-label small" for="g">Guests</label>
                <input id="g" name="g" class="form-control" type="number" [min]="c.min_guests" [(ngModel)]="guests" required data-test="req-guests"></div>
              <div class="col-12 small text-secondary">At least {{ c.min_notice_hours }} hours' notice · {{ c.min_guests }} guests or more.</div>
              <div class="col-12">
                <div class="btn-group" role="group" aria-label="Pickup or delivery">
                  <input type="radio" class="btn-check" name="ff" id="ffp" value="pickup" [(ngModel)]="fulfillment"><label class="btn btn-outline-primary" for="ffp"><i class="bi bi-bag me-1"></i>Pickup</label>
                  @if (c.delivery_enabled) { <input type="radio" class="btn-check" name="ff" id="ffd" value="delivery" [(ngModel)]="fulfillment">
                    <label class="btn btn-outline-primary" for="ffd"><i class="bi bi-truck me-1"></i>Delivery @if (c.delivery_fee_cents) { ({{ c.delivery_fee_cents | money }}) }</label> }
                </div>
              </div>
              @if (fulfillment === 'delivery') {
                <div class="col-md-6"><input name="a1" class="form-control" [(ngModel)]="addr.line1" placeholder="Street address" required aria-label="Street address"></div>
                <div class="col-md-3"><input name="a2" class="form-control" [(ngModel)]="addr.line2" placeholder="Suite / floor" aria-label="Suite"></div>
                <div class="col-md-3"><input name="ac" class="form-control" [(ngModel)]="addr.city" placeholder="City" required aria-label="City"></div>
                <div class="col-md-2"><input name="ap" class="form-control" [(ngModel)]="addr.province" placeholder="Prov." maxlength="2" required aria-label="Province"></div>
                <div class="col-md-3"><input name="az" class="form-control" [(ngModel)]="addr.postal_code" placeholder="Postal code" required aria-label="Postal code"></div>
                <div class="col-md-7"><input name="ai" class="form-control" [(ngModel)]="addr.instructions" placeholder="Delivery instructions (entrance, contact…)" aria-label="Delivery instructions"></div>
              }
            </div></div>

            @if (c.packages.length) {
              <h2 class="h6">Packages <span class="text-secondary small">(optional — choose any, or describe what you'd like below)</span></h2>
              <div class="row g-3 mb-3">
                @for (p of c.packages; track p.id) {
                  <div class="col-md-6"><div class="card pkg h-100" [class.selected]="qty[p.id]">
                    @if (p.image_url) { <img [src]="p.image_url" class="card-img-top" alt=""> }
                    <div class="card-body">
                      <div class="d-flex"><h3 class="h6 me-auto mb-1">{{ p.name }}</h3><span class="fw-semibold text-nowrap">{{ price(p) }}</span></div>
                      @if (p.description) { <p class="small mb-1">{{ p.description }}</p> }
                      @if (p.includes.length) { <p class="small text-secondary mb-1">{{ p.includes.join(' · ') }}</p> }
                      @for (t of p.dietary_tags; track t) { <span class="badge text-bg-light border me-1">{{ dietLabel[t] ?? t }}</span> }
                      <div class="input-group input-group-sm mt-2" style="max-width: 240px">
                        <span class="input-group-text">{{ p.pricing === 'per_person' ? 'People' : 'Quantity' }}</span>
                        <input class="form-control" type="number" min="0" [name]="'q' + p.id" [(ngModel)]="qty[p.id]" [attr.data-test]="'pkg-qty-' + $index" [attr.aria-label]="p.name + ' quantity'">
                        <button type="button" class="btn btn-outline-secondary" (click)="suggest(p)">{{ p.pricing === 'per_person' ? 'Everyone' : 'Enough' }}</button>
                      </div>
                      @if (qty[p.id] && qty[p.id] < p.min_quantity) { <div class="small text-danger">Minimum {{ p.min_quantity }}</div> }
                    </div></div></div>
                }
              </div>
              @if (estimateNow()) { <p class="small text-secondary">Packages before taxes and delivery: <strong>{{ estimateNow() | money }}</strong> — your quote confirms the final price.</p> }
            }

            <div class="card mb-3"><div class="card-body row g-2">
              <h2 class="h6 col-12">Dietary needs</h2>
              @for (t of tags; track t) {
                <div class="col-6 col-md-3"><div class="input-group input-group-sm"><span class="input-group-text flex-grow-1">{{ dietLabel[t] }}</span>
                  <input class="form-control" style="max-width: 70px" type="number" min="0" [name]="'d' + t" [(ngModel)]="counts[t]" [attr.aria-label]="dietLabel[t] + ' guests'"></div></div>
              }
              <div class="col-12"><input name="dn" class="form-control" [(ngModel)]="dietNotes" placeholder="Allergies or other needs" aria-label="Allergies"></div>
              <div class="col-12"><label class="form-label small" for="msg">Anything else? (menu ideas, budget, set-up, serving…)</label>
                <textarea id="msg" name="msg" class="form-control" rows="3" [(ngModel)]="message"></textarea></div>
            </div></div>

            <div class="card mb-3"><div class="card-body row g-2">
              <h2 class="h6 col-12">Contact</h2>
              <div class="col-md-6"><input name="cn" class="form-control" [(ngModel)]="name" placeholder="Your name" required aria-label="Your name" data-test="req-name"></div>
              <div class="col-md-6"><input name="co" class="form-control" [(ngModel)]="company" placeholder="Company (optional)" aria-label="Company"></div>
              <div class="col-md-6"><input name="ce" class="form-control" type="email" [(ngModel)]="email" placeholder="Email" required aria-label="Email" data-test="req-email"></div>
              <div class="col-md-6"><input name="cp" class="form-control" [(ngModel)]="phone" placeholder="Phone" aria-label="Phone"></div>
            </div></div>

            <details class="mb-3 small"><summary>Cancellation policy</summary>
              <ul class="mb-1">@for (t of c.policy; track t.min_hours) { <li>{{ tier(t) }}</li> }</ul>
              @if (c.terms) { <p class="text-secondary" style="white-space: pre-line">{{ c.terms }}</p> }</details>
            @if (formError()) { <div class="alert alert-danger py-2">{{ formError() }}</div> }
            <button class="btn btn-primary btn-lg w-100" type="submit" [disabled]="busy() || f.invalid" data-test="req-submit">
              @if (busy()) { <span class="spinner-border spinner-border-sm me-2"></span> }Request a quote</button>
          </form>
        }
      } @else { <div class="text-center py-5"><span class="spinner-border"></span></div> }
    </div>`,
})
export class CateringRequestPage {
  private api = inject(PortalApi);
  private route = inject(ActivatedRoute);
  router = inject(Router);
  info = signal<PublicCatering | null>(null);
  error = signal<string | null>(null);
  formError = signal<string | null>(null);
  busy = signal(false);
  done = signal<{ order_number: number; url: string } | null>(null);
  slug = '';
  eventName = ''; eventAt = ''; guests = 20; fulfillment: 'pickup' | 'delivery' = 'pickup';
  addr = { line1: '', line2: '', city: '', province: 'ON', postal_code: '', instructions: '' };
  qty: Record<string, number> = {};
  counts: Record<string, number> = {};
  dietNotes = ''; message = ''; name = ''; company = ''; email = ''; phone = '';
  minAt = ''; maxAt = '';
  dietLabel = DIETARY_LABEL;
  tags: string[] = [];
  price = priceText;
  tier = tierText;
  private requestId = crypto.randomUUID().replaceAll('-', '');

  async ngOnInit() {
    this.slug = this.route.snapshot.paramMap.get('slug')!;
    try {
      const c = await this.api.get<PublicCatering>(`/stores/${this.slug}/catering`);
      this.info.set(c); this.tags = c.dietary_tags; this.guests = Math.max(this.guests, c.min_guests);
      document.title = `Catering · ${c.store_name}`;
      const now = Date.now();
      this.minAt = toLocalInput(new Date(now + c.min_notice_hours * 3600_000).toISOString());
      this.maxAt = toLocalInput(new Date(now + c.max_days_ahead * 86400_000).toISOString());
    } catch (e) {
      const err = e as { status?: number; message?: string };
      this.error.set(err.status === 404 ? 'This restaurant does not take catering requests online' : err.message ?? 'Something went wrong');
    }
  }
  estimateNow() { return (this.info()?.packages ?? []).reduce((s, p) => s + (this.qty[p.id] || 0) * p.price_cents, 0); }
  suggest(p: PublicCatering['packages'][number]) {
    this.qty[p.id] = Math.max(p.min_quantity, p.pricing === 'per_person' ? this.guests : Math.ceil(this.guests / (p.serves || 1)));
  }
  async submit() {
    const c = this.info()!;
    this.formError.set(null);
    if (!this.eventAt) { this.formError.set('Choose the date and time'); return; }
    const counts = Object.fromEntries(Object.entries(this.counts).filter(([, n]) => (n ?? 0) > 0));
    this.busy.set(true);
    try {
      const r = await this.api.post<{ order_number: number; token: string; url: string }>(`/stores/${this.slug}/catering/requests`, {
        client_request_id: this.requestId, event_name: this.eventName.trim() || null, event_at: fromLocalInput(this.eventAt), guest_count: this.guests,
        fulfillment: this.fulfillment, address: this.fulfillment === 'delivery' ? { ...this.addr, line2: this.addr.line2 || null, instructions: this.addr.instructions || null } : null,
        contact_name: this.name.trim(), contact_email: this.email.trim(), contact_phone: this.phone.trim() || null, company: this.company.trim() || null,
        dietary: { counts, notes: this.dietNotes.trim() || null }, message: this.message.trim() || null,
        packages: c.packages.filter((p) => (this.qty[p.id] || 0) > 0).map((p) => ({ package_id: p.id, quantity: this.qty[p.id] })),
      });
      this.done.set(r);
      window.scrollTo(0, 0);
    } catch (e) { this.formError.set((e as Error).message); }
    finally { this.busy.set(false); }
  }
}
