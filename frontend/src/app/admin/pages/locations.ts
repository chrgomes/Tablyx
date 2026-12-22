import { Component, OnInit, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { BUSINESS_TYPE_DEFAULTS, BUSINESS_TYPES, BusinessHours, BusinessType, Location, PROVINCES, TaxRate } from '../../core/models';
import { Modal } from '../../shared/modal';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

type LocForm = Partial<Location> & { name: string; province: string; restaurant_id: string; seed_default_taxes?: boolean; days?: DayRow[] };
interface DayRow { key: string; label: string; open: boolean; from: string; to: string; }
const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const DEFAULT_HOURS: BusinessHours = { 0: ['11:30', '22:00'], 1: ['11:30', '22:00'], 2: ['11:30', '22:00'], 3: ['11:30', '22:00'],
  4: ['11:30', '24:00'], 5: ['11:30', '24:00'], 6: ['11:30', '22:00'] };
/** <input type="time"> has no 24:00, so midnight is shown as 00:00 and a close at or before the open runs into the next day. */
const toRows = (h: BusinessHours): DayRow[] => WEEKDAYS.map((label, i) => {
  const w = h[String(i)];
  return { key: String(i), label, open: !!w, from: w?.[0] ?? '11:30', to: w ? (w[1] === '24:00' ? '00:00' : w[1]) : '22:00' };
});
const fromRows = (rows: DayRow[]): BusinessHours =>
  Object.fromEntries(rows.map((r) => [r.key, r.open ? [r.from, r.to === '00:00' ? '24:00' : r.to] : null]));
type RateForm = { id?: string; name: string; rate_percent: string; tax_category_ids: string[]; is_active: boolean; sort_order: number };

@Component({
  selector: 'app-locations',
  imports: [FormsModule, Modal],
  template: `
    <div class="d-flex align-items-center mb-3">
      <h1 class="h3 me-auto mb-0">Locations & taxes</h1>
      @if (session.has('locations.manage') && session.me()?.all_locations) {
        <button class="btn btn-primary" (click)="editLoc()"><i class="bi bi-plus-lg me-1"></i>Add location</button>
      }
    </div>
    <div class="row g-3">
      <div class="col-lg-5">
        <div class="list-group">
          @for (l of ctx.locations(); track l.id) {
            <button class="list-group-item list-group-item-action" [class.active]="l.id === ctx.location()?.id" (click)="ctx.selectLocation(l.id)">
              <div class="d-flex"><span class="fw-semibold me-auto">{{ l.name }}</span><span class="badge text-bg-light">{{ l.province }}</span></div>
              <div class="small" [class.text-secondary]="l.id !== ctx.location()?.id">{{ l.address_line1 }} {{ l.city }}</div>
            </button>
          }
        </div>
      </div>
      <div class="col-lg-7">
        @if (ctx.location(); as loc) {
          <div class="card mb-3"><div class="card-body d-flex">
            <div class="me-auto"><div class="fw-semibold">{{ loc.name }}</div>
              <div class="small text-secondary">{{ provinces[loc.province] }} · {{ loc.timezone }} · <span data-testid="loc-type">{{ typeLabel(loc.business_type) }}</span></div></div>
            @if (session.has('locations.manage')) { <button class="btn btn-sm btn-outline-secondary" (click)="editLoc(loc)">Edit</button> }
          </div></div>
          <div class="card">
            <div class="card-header d-flex align-items-center"><span class="fw-semibold me-auto">Sales taxes</span>
              @if (canTax) { <button class="btn btn-sm btn-outline-primary" (click)="editRate()"><i class="bi bi-plus-lg"></i> Add tax</button> }</div>
            @if (rates().some(r => r.needs_review)) {
              <div class="alert alert-warning m-3 mb-0 small">Default rates for {{ provinces[loc.province] }} were added automatically.
                Confirm each one with your accountant (rates and rules change, e.g. Ontario's point-of-sale rebate on prepared food up to $4 is not applied automatically).</div>
            }
            <table class="table mb-0 align-middle">
              <thead><tr><th>Tax</th><th class="text-end">Rate</th><th>Applies to</th><th></th></tr></thead>
              <tbody>
                @for (r of rates(); track r.id) {
                  <tr [class.text-secondary]="!r.is_active">
                    <td>{{ r.name }} @if (r.needs_review) { <span class="badge text-bg-warning">Review</span> }</td>
                    <td class="text-end">{{ +r.rate_percent }}%</td>
                    <td class="small">{{ catNames(r.tax_category_ids) }}</td>
                    <td class="text-end text-nowrap">@if (canTax) {
                      @if (r.needs_review) { <button class="btn btn-sm btn-success me-1" (click)="confirm(r)">Confirm</button> }
                      <button class="btn btn-sm btn-outline-secondary" (click)="editRate(r)" aria-label="Edit"><i class="bi bi-pencil"></i></button> }</td>
                  </tr>
                } @empty { <tr><td colspan="4" class="text-secondary text-center py-3">No taxes configured</td></tr> }
              </tbody>
            </table>
          </div>
        }
      </div>
    </div>

    @if (loc) {
      <app-modal [title]="loc.id ? 'Edit location' : 'Add location'" size="lg" (closed)="loc = null">
        <form id="lf" class="row g-3" (ngSubmit)="saveLoc()">
          @if (!loc.id && ctx.restaurants().length > 1) {
            <div class="col-12"><label class="form-label" for="lr">Restaurant</label>
              <select id="lr" class="form-select" name="restaurant" [(ngModel)]="loc.restaurant_id">
                @for (r of ctx.restaurants(); track r.id) { <option [value]="r.id">{{ r.name }}</option> }</select></div>
          }
          <div class="col-md-8"><label class="form-label" for="ln">Name</label><input id="ln" class="form-control" name="name" [(ngModel)]="loc.name" required></div>
          <div class="col-md-4"><label class="form-label" for="lp">Province</label>
            <select id="lp" class="form-select" name="province" [(ngModel)]="loc.province">
              @for (p of provinceList; track p[0]) { <option [value]="p[0]">{{ p[0] }} – {{ p[1] }}</option> }</select></div>
          <div class="col-12"><label class="form-label" for="la">Address</label><input id="la" class="form-control" name="a1" [(ngModel)]="loc.address_line1"></div>
          <div class="col-md-6"><label class="form-label" for="lc">City</label><input id="lc" class="form-control" name="city" [(ngModel)]="loc.city"></div>
          <div class="col-md-6"><label class="form-label" for="lpc">Postal code</label><input id="lpc" class="form-control" name="pc" [(ngModel)]="loc.postal_code"></div>
          <div class="col-md-6"><label class="form-label" for="lph">Phone</label><input id="lph" class="form-control" name="phone" [(ngModel)]="loc.phone"></div>
          <div class="col-md-6"><label class="form-label" for="ltz">Time zone</label><input id="ltz" class="form-control" name="tz" [(ngModel)]="loc.timezone"></div>
          <div class="col-12" data-testid="service-settings">
            <div class="form-label mb-1">How this location works</div>
            <div class="row g-2 align-items-center">
              <div class="col-md-6"><label class="visually-hidden" for="lbt">Business type</label>
                <select id="lbt" class="form-select" name="business_type" [ngModel]="loc.business_type" (ngModelChange)="changeType($event)">
                  @for (b of businessTypes; track b.value) { <option [value]="b.value">{{ b.label }}</option> }
                </select></div>
              @if (typeChanged) { <div class="col-md-6 small text-secondary" data-testid="type-defaults-note"><i class="bi bi-info-circle me-1"></i>The settings below now match a {{ typeLabel(loc.business_type!).toLowerCase() }}. Change any before saving. Orders, menus and history are kept.</div> }
            </div>
            <div class="row g-1 mt-1">
              <div class="col-md-6 form-check form-switch ms-2"><input id="lcm" class="form-check-input" type="checkbox" role="switch" name="counter_mode" [(ngModel)]="loc.counter_mode">
                <label class="form-check-label" for="lcm">Counter service <span class="small text-secondary d-block">The POS opens on a new order, called by number.</span></label></div>
              <div class="col-md-5 form-check form-switch ms-2"><input id="lfp" class="form-check-input" type="checkbox" role="switch" name="fire_after_payment" [(ngModel)]="loc.fire_after_payment">
                <label class="form-check-label" for="lfp">Send to the kitchen after payment <span class="small text-secondary d-block">Counter orders go to the kitchen once paid in full.</span></label></div>
              <div class="col-md-6 form-check form-switch ms-2"><input id="lan" class="form-check-input" type="checkbox" role="switch" name="ask_customer_name" [(ngModel)]="loc.ask_customer_name">
                <label class="form-check-label" for="lan">Ask for a name <span class="small text-secondary d-block">Optional: the cashier can skip it.</span></label></div>
              <div class="col-md-5 form-check form-switch ms-2"><input id="lsf" class="form-check-input" type="checkbox" role="switch" name="show_floor" [(ngModel)]="loc.show_floor">
                <label class="form-check-label" for="lsf">Tables and floor plan <span class="small text-secondary d-block">Show the Floor screen on the POS.</span></label></div>
              <div class="col-md-6 form-check form-switch ms-2"><input id="loc-offline" class="form-check-input" type="checkbox" role="switch" name="offline_cash" [(ngModel)]="loc.offline_cash" [disabled]="!loc.counter_mode" data-test="offline-cash">
                <label class="form-check-label" for="loc-offline">Offline cash mode <span class="small text-secondary d-block">With no internet, one tablet keeps taking cash orders for up to 72 hours and uploads them when it reconnects. Needs counter service; choose the tablet in Devices.</span></label></div>
              <div class="col-md-5 form-check form-switch ms-2"><input id="loc-stops" class="form-check-input" type="checkbox" role="switch" name="truck_stops" [(ngModel)]="loc.truck_stops" data-test="truck-stops">
                <label class="form-check-label" for="loc-stops">Truck stops <span class="small text-secondary d-block">Sell from a different spot each day: online ordering opens at each stop and pickups go to its address. Plan them in Stops.</span></label></div>
            </div>
          </div>
          <div class="col-12">
            <div class="form-label mb-1">Business hours</div>
            <div class="small text-secondary mb-2">Reports count a sale toward the business day that was open when the order was closed,
              so a 12:15 AM sale after a late Friday counts toward Friday. A closing time at or before the opening time runs past midnight.</div>
            <table class="table table-sm align-middle mb-0" aria-label="Business hours">
              <tbody>
                @for (d of loc.days; track d.key) {
                  <tr>
                    <td class="w-25"><div class="form-check"><input class="form-check-input" type="checkbox" [id]="'bh-' + d.key" [name]="'bh-open-' + d.key" [(ngModel)]="d.open">
                      <label class="form-check-label" [for]="'bh-' + d.key">{{ d.label }}</label></div></td>
                    @if (d.open) {
                      <td><input type="time" class="form-control form-control-sm" [name]="'bh-from-' + d.key" [(ngModel)]="d.from" [attr.aria-label]="d.label + ' opens'" required></td>
                      <td class="text-center small">to</td>
                      <td><input type="time" class="form-control form-control-sm" [name]="'bh-to-' + d.key" [(ngModel)]="d.to" [attr.aria-label]="d.label + ' closes'" required></td>
                      <td class="small text-secondary">{{ d.to <= d.from ? 'next day' : '' }}</td>
                    } @else { <td colspan="4" class="small text-secondary">Closed</td> }
                  </tr>
                }
              </tbody>
            </table>
          </div>
          @if (!loc.id) { <div class="col-12 form-check ms-2"><input id="ls" class="form-check-input" type="checkbox" name="seed" [(ngModel)]="loc.seed_default_taxes">
            <label class="form-check-label" for="ls">Add default sales taxes for this province</label></div> }
        </form>
        <div footer><button class="btn btn-secondary" (click)="loc = null">Cancel</button><button class="btn btn-primary" form="lf">Save</button></div>
      </app-modal>
    }
    @if (rate) {
      <app-modal [title]="rate.id ? 'Edit tax' : 'Add tax'" (closed)="rate = null">
        <form id="tf" class="row g-3" (ngSubmit)="saveRate()">
          <div class="col-md-6"><label class="form-label" for="tn">Name</label><input id="tn" class="form-control" name="name" [(ngModel)]="rate.name" required placeholder="GST"></div>
          <div class="col-md-6"><label class="form-label" for="tr">Rate (%)</label>
            <input id="tr" class="form-control" type="number" step="0.001" min="0" max="100" name="rate" [(ngModel)]="rate.rate_percent" required></div>
          <div class="col-12"><span class="form-label d-block">Applies to</span>
            @for (c of ctx.taxCategories(); track c.id) {
              <div class="form-check"><input class="form-check-input" type="checkbox" [id]="'tc' + c.id" [checked]="rate.tax_category_ids.includes(c.id)" (change)="toggleCat(c.id)">
                <label class="form-check-label" [for]="'tc' + c.id">{{ c.name }}</label></div>
            }</div>
          <div class="col-12 form-check ms-2"><input id="ta" class="form-check-input" type="checkbox" name="active" [(ngModel)]="rate.is_active">
            <label class="form-check-label" for="ta">Active</label></div>
        </form>
        <div footer>
          @if (rate.id) { <button class="btn btn-outline-danger me-auto" (click)="deleteRate()">Delete</button> }
          <button class="btn btn-secondary" (click)="rate = null">Cancel</button><button class="btn btn-primary" form="tf">Save</button></div>
      </app-modal>
    }`,
})
export class LocationsPage implements OnInit {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  session = inject(AdminSession);
  ctx = inject(AdminContext);
  provinces = PROVINCES;
  provinceList = Object.entries(PROVINCES);
  canTax = this.session.has('taxes.manage');
  rates = signal<TaxRate[]>([]);
  loc: LocForm | null = null;
  businessTypes = BUSINESS_TYPES;
  typeChanged = false;
  typeLabel(t: BusinessType | undefined) { return BUSINESS_TYPES.find((b) => b.value === t)?.label ?? 'Restaurant'; }
  /** A new business type brings its default settings into the form; the owner can change any before saving. */
  changeType(t: BusinessType) {
    if (!this.loc) return;
    this.loc = { ...this.loc, business_type: t, ...BUSINESS_TYPE_DEFAULTS[t] };
    this.typeChanged = true;
  }
  rate: RateForm | null = null;

  constructor() { effect(() => { const id = this.ctx.location()?.id; if (id) this.loadRates(id); }); }
  ngOnInit() {}

  async loadRates(id: string) {
    try { this.rates.set(await this.api.get<TaxRate[]>(`/locations/${id}/tax-rates`)); } catch (e) { this.toasts.error(e); }
  }
  catNames(ids: string[]) { return this.ctx.taxCategories().filter((c) => ids.includes(c.id)).map((c) => c.name).join(', ') || '—'; }

  editLoc(l?: Location) {
    this.typeChanged = false;
    const type: BusinessType = this.ctx.location()?.business_type ?? 'restaurant';
    this.loc = l ? { ...l, days: toRows(l.business_hours ?? DEFAULT_HOURS) }
      : { name: '', province: this.ctx.location()?.province ?? 'ON', restaurant_id: this.ctx.restaurant()?.id ?? '',
          timezone: 'America/Toronto', seed_default_taxes: true, days: toRows(DEFAULT_HOURS),
          business_type: type, ...BUSINESS_TYPE_DEFAULTS[type] };
  }
  async saveLoc() {
    if (!this.loc) return;
    const { id, created_at, updated_at, days, ...rest } = this.loc as LocForm & { created_at?: string; updated_at?: string };
    const body = { ...rest, business_hours: fromRows(days ?? []) };
    try {
      if (id) { const { restaurant_id, seed_default_taxes, ...patch } = body; await this.api.patch(`/locations/${id}`, patch); }
      else { const created = await this.api.post<Location>('/locations', body); this.ctx.selectLocation(created.id); }
      await this.ctx.load(true);
      this.loc = null;
      this.toasts.success('Location saved');
    } catch (e) { this.toasts.error(e); }
  }

  editRate(r?: TaxRate) {
    this.rate = r ? { id: r.id, name: r.name, rate_percent: String(+r.rate_percent), tax_category_ids: [...r.tax_category_ids], is_active: r.is_active, sort_order: r.sort_order }
      : { name: '', rate_percent: '', tax_category_ids: [], is_active: true, sort_order: this.rates().length };
  }
  toggleCat(id: string) {
    if (!this.rate) return;
    const ids = this.rate.tax_category_ids;
    this.rate.tax_category_ids = ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id];
  }
  async saveRate() {
    const loc = this.ctx.location();
    if (!this.rate || !loc) return;
    const { id, ...body } = this.rate;
    const payload = { ...body, rate_percent: String(body.rate_percent) };
    try {
      if (id) await this.api.patch(`/tax-rates/${id}`, { ...payload, needs_review: false });
      else await this.api.post(`/locations/${loc.id}/tax-rates`, payload);
      this.rate = null;
      await this.loadRates(loc.id);
    } catch (e) { this.toasts.error(e); }
  }
  async confirm(r: TaxRate) {
    try { await this.api.patch(`/tax-rates/${r.id}`, { needs_review: false }); await this.loadRates(r.location_id); } catch (e) { this.toasts.error(e); }
  }
  async deleteRate() {
    if (!this.rate?.id || !confirm('Delete this tax?')) return;
    try { await this.api.delete(`/tax-rates/${this.rate.id}`); this.rate = null; await this.loadRates(this.ctx.location()!.id); } catch (e) { this.toasts.error(e); }
  }
}
