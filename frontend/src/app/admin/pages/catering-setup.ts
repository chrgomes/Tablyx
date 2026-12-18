import { Component, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { CateringPackage, CateringSettings, DIETARY_LABEL, DIETARY_TAGS, Keep, PolicyTier, priceText, tierText } from '../../core/catering';
import { Product } from '../../core/models';
import { Modal } from '../../shared/modal';
import { toCents } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

interface PkgForm {
  id: string | null; name: string; description: string; pricing: 'per_person' | 'per_package'; price: number | null; serves: number | null;
  min_quantity: number; tax_category_id: string; dietary_tags: string[]; image_url: string; is_active: boolean; sort_order: number;
  items: { product_id: string | null; name: string; quantity: number }[];
}

/** Catering settings for the location (deposit, notice, cancellation policy, terms) and the restaurant's packages. */
@Component({
  selector: 'app-catering-setup',
  imports: [FormsModule, RouterLink, Modal],
  template: `
    <div class="d-flex align-items-center mb-3 gap-2">
      <a class="btn btn-link px-0 me-2" routerLink="/admin/catering"><i class="bi bi-arrow-left"></i> Catering</a>
      <h1 class="h3 me-auto mb-0">Packages & settings <small class="text-secondary fs-6">{{ ctx.location()?.name }}</small></h1>
    </div>
    <div class="row g-3">
      <div class="col-xl-6">
        @if (s(); as s) {
          <div class="card"><div class="card-header d-flex align-items-center"><strong class="me-auto">Settings</strong>
            <button class="btn btn-sm btn-primary" [disabled]="busy()" (click)="saveSettings()" data-test="save-settings">Save</button></div>
            <div class="card-body row g-2">
              <div class="col-12 d-flex gap-4 flex-wrap">
                <div class="form-check form-switch"><input id="en" class="form-check-input" type="checkbox" [(ngModel)]="s.enabled" data-test="enabled">
                  <label class="form-check-label" for="en">Catering on the online ordering page</label></div>
                <div class="form-check form-switch"><input id="ar" class="form-check-input" type="checkbox" [(ngModel)]="s.accept_requests" [disabled]="!s.enabled">
                  <label class="form-check-label" for="ar">Accept requests</label></div>
                <div class="form-check form-switch"><input id="de" class="form-check-input" type="checkbox" [(ngModel)]="s.delivery_enabled">
                  <label class="form-check-label" for="de">Deliver catering</label></div>
              </div>
              @if (s.enabled && s.request_url) { <div class="col-12 small">Request form: <a [href]="s.request_url" target="_blank" rel="noopener">{{ s.request_url }}</a></div> }
              @if (!s.email_configured) { <div class="col-12"><div class="alert alert-warning small py-2 mb-0"><i class="bi bi-envelope-exclamation me-1"></i>Email is not set up on this server: quotes are recorded but not emailed. Copy the customer link from each order instead.</div></div> }
              <div class="col-sm-4"><label class="form-label small" for="dp">Deposit %</label><input id="dp" class="form-control" type="number" min="0" max="100" [(ngModel)]="s.deposit_percent"></div>
              <div class="col-sm-4"><label class="form-label small" for="bd">Balance due (days before)</label><input id="bd" class="form-control" type="number" min="0" [(ngModel)]="s.balance_due_days"></div>
              <div class="col-sm-4"><label class="form-label small" for="qv">Quotes valid (days)</label><input id="qv" class="form-control" type="number" min="1" [(ngModel)]="s.quote_valid_days"></div>
              <div class="col-sm-4"><label class="form-label small" for="mn">Minimum notice (hours)</label><input id="mn" class="form-control" type="number" min="0" [(ngModel)]="s.min_notice_hours"></div>
              <div class="col-sm-4"><label class="form-label small" for="ma">Book up to (days ahead)</label><input id="ma" class="form-control" type="number" min="1" [(ngModel)]="s.max_days_ahead"></div>
              <div class="col-sm-4"><label class="form-label small" for="mg">Minimum guests (online)</label><input id="mg" class="form-control" type="number" min="1" [(ngModel)]="s.min_guests"></div>
              <div class="col-sm-4"><label class="form-label small" for="pl">Production lead (minutes)</label><input id="pl" class="form-control" type="number" min="15" [(ngModel)]="s.production_lead_minutes" title="When the kitchen gets the order, before it must be ready"></div>
              <div class="col-sm-4"><label class="form-label small" for="dfee">Delivery fee $</label><input id="dfee" class="form-control" type="number" min="0" step="0.01" [(ngModel)]="deliveryFee"></div>
              <div class="col-sm-4"><label class="form-label small" for="dm">Delivery travel (minutes)</label><input id="dm" class="form-control" type="number" min="0" [(ngModel)]="s.delivery_minutes"></div>
              <div class="col-12"><label class="form-label small" for="ne">Email new requests to</label><input id="ne" class="form-control" type="email" [(ngModel)]="s.notify_email" placeholder="events@yourrestaurant.ca"></div>
              <div class="col-12"><label class="form-label small mb-1">Cancellation policy</label>
                @for (t of s.cancellation_policy; track $index; let i = $index) {
                  <div class="input-group input-group-sm mb-1">
                    <span class="input-group-text">{{ t.min_hours === 0 && i === s.cancellation_policy.length - 1 ? 'Less notice' : 'At least' }}</span>
                    <input class="form-control" style="max-width: 80px" type="number" min="0" [(ngModel)]="t.min_hours" aria-label="Hours notice">
                    <span class="input-group-text">hours before:</span>
                    <select class="form-select" [(ngModel)]="t.keep" aria-label="What is kept">
                      @for (k of keeps; track k.v) { <option [value]="k.v">{{ k.label }}</option> }</select>
                    @if (t.keep === 'percent') { <input class="form-control" style="max-width: 70px" type="number" min="0" max="100" [(ngModel)]="t.percent" aria-label="Percent"><span class="input-group-text">%</span> }
                    <button class="btn btn-outline-danger" (click)="s.cancellation_policy.splice(i, 1)" [disabled]="s.cancellation_policy.length === 1" aria-label="Remove tier"><i class="bi bi-x"></i></button>
                  </div>
                }
                <button class="btn btn-sm btn-link px-0" (click)="s.cancellation_policy.push({ min_hours: 24, keep: 'deposit', percent: null })">+ Add a tier</button>
                <ul class="small text-secondary mb-0">@for (t of s.cancellation_policy; track $index) { <li>{{ tier(t) }}</li> }</ul>
                <div class="small text-secondary">Customers agree to the policy when they accept a quote; later changes do not apply to accepted orders.</div>
              </div>
              <div class="col-12"><label class="form-label small" for="tm">Terms (on quotes and invoices)</label><textarea id="tm" class="form-control" rows="3" [(ngModel)]="s.terms"></textarea></div>
            </div></div>
        }
      </div>
      <div class="col-xl-6">
        <div class="card"><div class="card-header d-flex align-items-center"><strong class="me-auto">Packages</strong>
          <button class="btn btn-sm btn-primary" (click)="edit(null)" data-test="new-package"><i class="bi bi-plus-lg me-1"></i>Package</button></div>
          <ul class="list-group list-group-flush">
            @for (p of packages(); track p.id) {
              <li class="list-group-item list-group-item-action d-flex align-items-start" role="button" (click)="edit(p)">
                <div class="me-auto"><div class="fw-semibold">{{ p.name }} @if (!p.is_active) { <span class="badge text-bg-secondary">hidden</span> }</div>
                  <div class="small text-secondary">{{ p.items.map(itemText).join(', ') || 'No items listed' }}</div>
                  @if (p.dietary_tags.length) { <div>@for (t of p.dietary_tags; track t) { <span class="badge text-bg-light border me-1">{{ dietLabel[t] }}</span> }</div> }</div>
                <span class="text-nowrap">{{ price(p) }}</span>
              </li>
            } @empty { <li class="list-group-item text-secondary text-center py-4">No packages yet. A package is a priced set of items, per person (e.g. a lunch box) or per tray (e.g. a platter for 12).</li> }
          </ul></div>
      </div>
    </div>

    @if (pkg(); as f) {
      <app-modal [title]="f.id ? 'Edit package' : 'New package'" size="lg" (closed)="pkg.set(null)">
        <div class="row g-2">
          <div class="col-md-8"><label class="form-label small" for="pn">Name</label><input id="pn" class="form-control" [(ngModel)]="f.name" data-test="pkg-name"></div>
          <div class="col-md-4"><label class="form-label small" for="pt">Tax</label>
            <select id="pt" class="form-select" [(ngModel)]="f.tax_category_id">@for (c of ctx.taxCategories(); track c.id) { <option [value]="c.id">{{ c.name }}</option> }</select></div>
          <div class="col-12"><label class="form-label small" for="pd">Description</label><textarea id="pd" class="form-control" rows="2" [(ngModel)]="f.description"></textarea></div>
          <div class="col-md-4"><label class="form-label small" for="pp">Priced</label>
            <select id="pp" class="form-select" [(ngModel)]="f.pricing"><option value="per_person">Per person</option><option value="per_package">Per tray / package</option></select></div>
          <div class="col-md-3"><label class="form-label small" for="pr">Price $</label><input id="pr" class="form-control" type="number" min="0" step="0.01" [(ngModel)]="f.price" data-test="pkg-price"></div>
          @if (f.pricing === 'per_package') { <div class="col-md-2"><label class="form-label small" for="sv">Serves</label><input id="sv" class="form-control" type="number" min="1" [(ngModel)]="f.serves"></div> }
          <div class="col-md-3"><label class="form-label small" for="mq">Minimum {{ f.pricing === 'per_person' ? 'people' : 'qty' }}</label><input id="mq" class="form-control" type="number" min="1" [(ngModel)]="f.min_quantity"></div>
          <div class="col-12"><label class="form-label small mb-1">Dietary</label>
            <div class="d-flex flex-wrap gap-3">@for (t of tags; track t) {
              <div class="form-check"><input class="form-check-input" type="checkbox" [id]="'dt-' + t" [checked]="f.dietary_tags.includes(t)" (change)="toggleTag(f, t)">
                <label class="form-check-label" [for]="'dt-' + t">{{ dietLabel[t] }}</label></div> }</div></div>
          <div class="col-12"><label class="form-label small mb-1">Includes ({{ f.pricing === 'per_person' ? 'per person' : 'per package' }}; the kitchen gets these quantities)</label>
            @for (it of f.items; track $index; let i = $index) {
              <div class="input-group input-group-sm mb-1">
                <select class="form-select" [(ngModel)]="it.product_id" (ngModelChange)="pickProduct(it, $event)" aria-label="Menu item">
                  <option [ngValue]="null">— not a menu item —</option>@for (p of products(); track p.id) { <option [ngValue]="p.id">{{ p.name }}</option> }</select>
                <input class="form-control" [(ngModel)]="it.name" placeholder="Name" aria-label="Item name">
                <input class="form-control" style="max-width: 90px" type="number" min="0.001" step="0.25" [(ngModel)]="it.quantity" aria-label="Quantity">
                <button class="btn btn-outline-danger" (click)="f.items.splice(i, 1)" aria-label="Remove item"><i class="bi bi-x"></i></button>
              </div>
            }
            <button class="btn btn-sm btn-link px-0" (click)="f.items.push({ product_id: null, name: '', quantity: 1 })" data-test="pkg-add-item">+ Item</button>
            <div class="small text-secondary">Items linked to a menu item go to that item's kitchen station; others go to the default station.</div></div>
          <div class="col-md-8"><label class="form-label small" for="pi">Image URL</label><input id="pi" class="form-control" [(ngModel)]="f.image_url"></div>
          <div class="col-md-2"><label class="form-label small" for="so">Order</label><input id="so" class="form-control" type="number" [(ngModel)]="f.sort_order"></div>
          <div class="col-md-2 d-flex align-items-end"><div class="form-check"><input id="pa" class="form-check-input" type="checkbox" [(ngModel)]="f.is_active"><label class="form-check-label" for="pa">Offered</label></div></div>
        </div>
        <div footer class="d-flex w-100">
          @if (f.id) { <button class="btn btn-outline-danger me-auto" (click)="removePkg(f)">Delete</button> }
          <button class="btn btn-secondary ms-auto me-2" (click)="pkg.set(null)">Cancel</button>
          <button class="btn btn-primary" [disabled]="busy() || !f.name.trim() || f.price === null" (click)="savePkg(f)" data-test="pkg-save">Save</button>
        </div>
      </app-modal>
    }`,
})
export class CateringSetupPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  ctx = inject(AdminContext);
  s = signal<CateringSettings | null>(null);
  packages = signal<CateringPackage[]>([]);
  products = signal<Product[]>([]);
  pkg = signal<PkgForm | null>(null);
  busy = signal(false);
  deliveryFee: number | null = null;
  tags = DIETARY_TAGS;
  dietLabel = DIETARY_LABEL;
  tier = tierText;
  price = priceText;
  keeps: { v: Keep; label: string }[] = [{ v: 'none', label: 'full refund' }, { v: 'deposit', label: 'keep the deposit' },
    { v: 'percent', label: 'keep a percentage' }, { v: 'all', label: 'full amount due' }];
  itemText = (i: { name: string | null; quantity: string | number }) => `${Number(i.quantity)} × ${i.name}`;

  constructor() { effect(() => { if (this.ctx.location()) this.load(); }); }

  async load() {
    const loc = this.ctx.location()!, rid = this.ctx.restaurant()?.id;
    try {
      const [s, p, pr] = await Promise.all([this.api.get<CateringSettings>(`/locations/${loc.id}/catering-settings`),
        this.api.get<CateringPackage[]>('/catering/packages', { restaurant_id: rid }), this.api.get<Product[]>('/products', { restaurant_id: rid })]);
      this.s.set(s); this.deliveryFee = s.delivery_fee_cents / 100; this.packages.set(p); this.products.set(pr.filter((x) => x.is_active));
    } catch (e) { this.toasts.error(e); }
  }

  async saveSettings() {
    const s = this.s()!, loc = this.ctx.location()!;
    const { location_id, request_url, email_configured, ...body } = s;
    void location_id; void request_url; void email_configured;
    const policy: PolicyTier[] = body.cancellation_policy.map((t) => ({ min_hours: Number(t.min_hours), keep: t.keep, percent: t.keep === 'percent' ? Number(t.percent ?? 0) : null }));
    this.busy.set(true);
    try {
      this.s.set(await this.api.put<CateringSettings>(`/locations/${loc.id}/catering-settings`, {
        ...body, cancellation_policy: policy, delivery_fee_cents: toCents(this.deliveryFee), notify_email: body.notify_email || null, terms: body.terms || null }));
      this.toasts.success('Catering settings saved');
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  edit(p: CateringPackage | null) {
    const food = this.ctx.taxCategories().find((c) => c.code === 'food')?.id ?? this.ctx.taxCategories()[0]?.id ?? '';
    this.pkg.set(p ? {
      id: p.id, name: p.name, description: p.description ?? '', pricing: p.pricing, price: p.price_cents / 100, serves: p.serves, min_quantity: p.min_quantity,
      tax_category_id: p.tax_category_id, dietary_tags: [...p.dietary_tags], image_url: p.image_url ?? '', is_active: p.is_active, sort_order: p.sort_order,
      items: p.items.map((i) => ({ product_id: i.product_id, name: i.name ?? '', quantity: Number(i.quantity) })),
    } : { id: null, name: '', description: '', pricing: 'per_person', price: null, serves: null, min_quantity: 1, tax_category_id: food, dietary_tags: [],
      image_url: '', is_active: true, sort_order: this.packages().length, items: [] });
  }
  toggleTag(f: PkgForm, t: string) { f.dietary_tags = f.dietary_tags.includes(t) ? f.dietary_tags.filter((x) => x !== t) : [...f.dietary_tags, t]; }
  pickProduct(it: { product_id: string | null; name: string }, id: string | null) {
    if (id && !it.name) it.name = this.products().find((p) => p.id === id)?.name ?? '';
  }
  async savePkg(f: PkgForm) {
    const body = {
      restaurant_id: this.ctx.restaurant()!.id, name: f.name.trim(), description: f.description.trim() || null, pricing: f.pricing,
      price_cents: toCents(f.price), serves: f.pricing === 'per_package' ? f.serves || 1 : null, min_quantity: f.min_quantity || 1,
      tax_category_id: f.tax_category_id, dietary_tags: f.dietary_tags, image_url: f.image_url.trim() || null, is_active: f.is_active,
      sort_order: f.sort_order || 0, items: f.items.filter((i) => i.name.trim() || i.product_id).map((i) => ({ product_id: i.product_id, name: i.name.trim() || null, quantity: String(i.quantity) })),
    };
    this.busy.set(true);
    try {
      if (f.id) await this.api.put(`/catering/packages/${f.id}`, body); else await this.api.post('/catering/packages', body);
      this.pkg.set(null); this.toasts.success('Package saved'); await this.load();
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
  async removePkg(f: PkgForm) {
    if (!confirm(`Delete ${f.name}? Orders that already include it keep their lines.`)) return;
    try { await this.api.delete(`/catering/packages/${f.id}`); this.pkg.set(null); await this.load(); } catch (e) { this.toasts.error(e); }
  }
}
