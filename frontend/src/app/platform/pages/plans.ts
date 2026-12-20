import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { PlatformSession } from '../../core/platform-session';
import { Modal } from '../../shared/modal';
import { MoneyPipe, toCents, toDollars } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { Feature, Plan } from '../platform-models';

type Edit = Omit<Plan, 'tenants' | 'price_cents' | 'extra_location_price_cents'> & { price: number | null; extra: number | null; isNew: boolean };
const LIMIT_FIELDS = ['included_locations', 'max_locations', 'max_devices', 'devices_per_location', 'max_staff'] as const;

/** The plan catalogue. Edits apply to every restaurant on the plan at once; plans are retired, never deleted. */
@Component({
  selector: 'app-platform-plans',
  imports: [FormsModule, MoneyPipe, Modal],
  template: `
    <div class="d-flex align-items-center mb-3">
      <h1 class="h4 mb-0 me-auto">Plans</h1>
      @if (canEdit) { <button class="btn btn-outline-brand" (click)="create()"><i class="bi bi-plus-lg me-1"></i>New plan</button> }
    </div>
    <p class="small text-secondary">Prices are in CAD per month, before tax. Changes apply at once to every restaurant on the plan.
      Lowering a limit never removes anything: restaurants over it keep what they have and cannot add more.</p>
    <div class="row g-3" data-testid="plans">
      @for (p of plans(); track p.code) {
        <div class="col-md-6 col-xl-4"><div class="card h-100" [class.opacity-50]="!p.is_active" [attr.data-plan]="p.code">
          <div class="card-body">
            <div class="d-flex align-items-start"><h2 class="h5 me-auto mb-0">{{ p.name }}</h2>
              @if (!p.is_active) { <span class="badge text-bg-secondary">Retired</span> }</div>
            <div class="small text-secondary mb-2">{{ p.description }}</div>
            <div class="fs-4 fw-semibold" data-testid="price">{{ p.price_cents | money }}<span class="fs-6 text-secondary fw-normal"> / month</span></div>
            @if (p.extra_location_price_cents) { <div class="small">+ {{ p.extra_location_price_cents | money }} per location after {{ p.included_locations }}</div> }
            <ul class="small mt-3 mb-2">
              <li>{{ p.max_locations ?? 'Unlimited' }} location{{ p.max_locations === 1 ? '' : 's' }}</li>
              <li>{{ p.max_devices ?? (p.devices_per_location ? p.devices_per_location + ' per location' : 'Unlimited') }} devices</li>
              <li>{{ p.max_staff ?? 'Unlimited' }} staff</li>
              @for (f of p.features; track f) { <li>{{ label(f) }}</li> }
            </ul>
            <div class="small text-secondary">{{ p.tenants }} restaurant{{ p.tenants === 1 ? '' : 's' }}</div>
            <div class="small mt-1" data-testid="stripe-sync-state">@if (p.stripe_price_id) { <i class="bi bi-check-circle text-success me-1"></i>In Stripe ({{ p.stripe_price_id }}) }
              @else { <i class="bi bi-dash-circle text-secondary me-1"></i>Not in Stripe: owners cannot pay for it by card }</div>
          </div>
          @if (canEdit) { <div class="card-footer bg-white d-flex gap-2"><button class="btn btn-sm btn-outline-brand" (click)="edit(p)">Edit</button>
            <button class="btn btn-sm btn-outline-secondary" (click)="sync(p)" [disabled]="busy()" data-action="stripe-sync" title="Create or update the product and monthly prices in Stripe">Sync to Stripe</button></div> }
        </div></div>
      }
    </div>

    @if (e(); as e) {
      <app-modal [title]="e.isNew ? 'New plan' : 'Edit ' + e.name" size="lg" (closed)="e$.set(null)">
        <form class="row g-3" id="planForm" (ngSubmit)="save()">
          @if (e.isNew) { <div class="col-md-4"><label class="form-label" for="pc">Code</label>
            <input id="pc" class="form-control" name="code" [(ngModel)]="e.code" required pattern="[a-z][a-z0-9_]{1,39}">
            <div class="form-text">Lowercase, cannot change later.</div></div> }
          <div class="col-md-4"><label class="form-label" for="pn">Name</label><input id="pn" class="form-control" name="name" [(ngModel)]="e.name" required></div>
          <div class="col-md-4"><label class="form-label" for="po">Order</label><input id="po" class="form-control" type="number" name="sort" [(ngModel)]="e.sort_order"></div>
          <div class="col-12"><label class="form-label" for="pd">Description</label><input id="pd" class="form-control" name="desc" [(ngModel)]="e.description" maxlength="300"></div>
          <div class="col-md-4"><label class="form-label" for="pp">Price per month ($)</label>
            <input id="pp" class="form-control" type="number" min="0" step="0.01" name="price" [(ngModel)]="e.price" required data-testid="plan-price"></div>
          <div class="col-md-4"><label class="form-label" for="px">Each extra location ($)</label>
            <input id="px" class="form-control" type="number" min="0" step="0.01" name="extra" [(ngModel)]="e.extra"></div>
          <div class="col-md-4"><label class="form-label" for="pi">Locations included in price</label>
            <input id="pi" class="form-control" type="number" min="1" name="incl" [(ngModel)]="e.included_locations"></div>
          <div class="col-12 small text-secondary">Leave a limit empty for unlimited. Devices: a fixed number, or a number per location.</div>
          <div class="col-md-3"><label class="form-label" for="pl">Max locations</label><input id="pl" class="form-control" type="number" min="1" name="ml" [(ngModel)]="e.max_locations"></div>
          <div class="col-md-3"><label class="form-label" for="pv">Max devices</label><input id="pv" class="form-control" type="number" min="1" name="md" [(ngModel)]="e.max_devices"></div>
          <div class="col-md-3"><label class="form-label" for="pvl">Devices per location</label><input id="pvl" class="form-control" type="number" min="1" name="dpl" [(ngModel)]="e.devices_per_location"></div>
          <div class="col-md-3"><label class="form-label" for="ps">Max staff</label><input id="ps" class="form-control" type="number" min="1" name="ms" [(ngModel)]="e.max_staff"></div>
          <div class="col-12"><div class="form-label">Features</div>
            @for (f of features(); track f.code) {
              <div class="form-check"><input class="form-check-input" type="checkbox" [id]="'f-' + f.code" [checked]="e.features.includes(f.code)" (change)="toggle(f.code)">
                <label class="form-check-label" [for]="'f-' + f.code">{{ f.label }}</label></div>
            }</div>
          <div class="col-12"><div class="form-check form-switch"><input id="pa" class="form-check-input" type="checkbox" name="active" [(ngModel)]="e.is_active">
            <label class="form-check-label" for="pa">Offered to new restaurants (retiring keeps current restaurants on it)</label></div></div>
        </form>
        <div footer><button class="btn btn-outline-secondary" (click)="e$.set(null)">Cancel</button>
          <button class="btn btn-brand" form="planForm" [disabled]="busy()">Save</button></div>
      </app-modal>
    }`,
})
export class PlansPage {
  private api = inject(Api).platform;
  private toasts = inject(Toasts);
  canEdit = inject(PlatformSession).can('plans.manage');
  plans = signal<Plan[]>([]);
  features = signal<Feature[]>([]);
  e$ = signal<Edit | null>(null);
  e = this.e$.asReadonly();
  busy = signal(false);

  constructor() { void this.load(); }
  async load() {
    try { const r = await this.api.get<{ plans: Plan[]; features: Feature[] }>('/platform/plans'); this.plans.set(r.plans); this.features.set(r.features); }
    catch (e) { this.toasts.error(e); }
  }
  label(code: string) { return this.features().find((f) => f.code === code)?.label ?? code; }

  edit(p: Plan) { this.e$.set({ ...p, features: [...p.features], price: toDollars(p.price_cents), extra: toDollars(p.extra_location_price_cents), isNew: false }); }
  create() {
    this.e$.set({ code: '', name: '', description: '', price: 0, extra: 0, included_locations: 1, max_locations: 1, max_devices: null,
      devices_per_location: null, max_staff: null, features: [], sort_order: (this.plans().at(-1)?.sort_order ?? 0) + 10, is_active: true, isNew: true });
  }
  toggle(code: string) {
    this.e$.update((e) => e ? { ...e, features: e.features.includes(code) ? e.features.filter((f) => f !== code) : [...e.features, code] } : e);
  }

  /** Creates the Stripe product and monthly prices (a changed price makes a new Stripe price; current subscribers keep theirs). */
  async sync(p: Plan) {
    this.busy.set(true);
    try { await this.api.post(`/platform/plans/${p.code}/stripe-sync`); this.toasts.success(`${p.name} synced to Stripe`); await this.load(); }
    catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  async save() {
    const e = this.e();
    if (!e) return;
    const body: Record<string, unknown> = { name: e.name, description: e.description || null, price_cents: toCents(e.price ?? 0),
      extra_location_price_cents: toCents(e.extra ?? 0), features: e.features, sort_order: Number(e.sort_order) || 0, is_active: e.is_active };
    for (const k of LIMIT_FIELDS) body[k] = e[k] === null || (e[k] as unknown) === '' ? null : Number(e[k]);
    this.busy.set(true);
    try {
      if (e.isNew) await this.api.post('/platform/plans', { ...body, code: e.code });
      else await this.api.put(`/platform/plans/${e.code}`, body);
      this.toasts.success('Plan saved');
      this.e$.set(null);
      await this.load();
    } catch (err) { this.toasts.error(err); } finally { this.busy.set(false); }
  }
}
