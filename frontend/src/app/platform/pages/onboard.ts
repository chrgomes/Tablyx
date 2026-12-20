import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Api, toApiError } from '../../core/api';
import { PROVINCES } from '../../core/models';
import { Plan } from '../platform-models';

const ZONE: Record<string, string> = {
  BC: 'America/Vancouver', AB: 'America/Edmonton', SK: 'America/Regina', MB: 'America/Winnipeg', ON: 'America/Toronto',
  QC: 'America/Toronto', NB: 'America/Moncton', NS: 'America/Halifax', PE: 'America/Halifax', NL: 'America/St_Johns',
  YT: 'America/Whitehorse', NT: 'America/Yellowknife', NU: 'America/Iqaluit',
};

/** Set up a restaurant for a customer. The owner gets a temporary password, shown here once, to sign in with. */
@Component({
  selector: 'app-platform-onboard',
  imports: [FormsModule, RouterLink],
  template: `
    <a class="small text-brand" routerLink="/platform/tenants"><i class="bi bi-arrow-left"></i> Restaurants</a>
    <h1 class="h4 mt-2 mb-3">Set up a restaurant</h1>
    @if (done(); as d) {
      <div class="card" style="max-width: 640px" data-testid="onboarded"><div class="card-body">
        <h2 class="h5"><i class="bi bi-check-circle text-success me-1"></i>{{ d.name }} is ready</h2>
        <p>Give the owner these sign-in details. <strong>The password is shown only now</strong>; they should change it after signing in.</p>
        <dl class="row mb-3"><dt class="col-4">Sign-in page</dt><dd class="col-8">{{ origin }}/admin/login</dd>
          <dt class="col-4">Email</dt><dd class="col-8">{{ d.owner_email }}</dd>
          <dt class="col-4">Temporary password</dt><dd class="col-8"><code class="user-select-all fs-6" data-testid="temp-password">{{ d.temporary_password }}</code></dd></dl>
        <a class="btn btn-brand" [routerLink]="['/platform/tenants', d.id]">Open the restaurant</a>
      </div></div>
    } @else {
      <form class="card" style="max-width: 760px" (ngSubmit)="save()" #f="ngForm"><div class="card-body">
        @if (error()) { <div class="alert alert-danger py-2">{{ error() }}</div> }
        <div class="row g-3">
          <div class="col-md-6"><label class="form-label" for="oc">Company name</label><input id="oc" class="form-control" name="company_name" [(ngModel)]="m.company_name" required></div>
          <div class="col-md-6"><label class="form-label" for="or">Restaurant name</label><input id="or" class="form-control" name="restaurant_name" [(ngModel)]="m.restaurant_name" required></div>
          <div class="col-md-6"><label class="form-label" for="ol">First location</label><input id="ol" class="form-control" name="location_name" [(ngModel)]="m.location_name" required></div>
          <div class="col-md-3"><label class="form-label" for="op">Province</label>
            <select id="op" class="form-select" name="province" [(ngModel)]="m.province">@for (p of provinces; track p[0]) { <option [value]="p[0]">{{ p[1] }}</option> }</select></div>
          <div class="col-md-3"><label class="form-label" for="oci">City</label><input id="oci" class="form-control" name="city" [(ngModel)]="m.city"></div>
          <div class="col-md-4"><label class="form-label" for="ofn">Owner first name</label><input id="ofn" class="form-control" name="owner_first_name" [(ngModel)]="m.owner_first_name" required></div>
          <div class="col-md-4"><label class="form-label" for="oln">Owner last name</label><input id="oln" class="form-control" name="owner_last_name" [(ngModel)]="m.owner_last_name"></div>
          <div class="col-md-4"><label class="form-label" for="oe">Owner email</label><input id="oe" class="form-control" type="email" name="email" [(ngModel)]="m.email" required email></div>
          <div class="col-md-4"><label class="form-label" for="opl">Plan</label>
            <select id="opl" class="form-select" name="plan_code" [(ngModel)]="m.plan_code" required>@for (p of plans(); track p.code) { <option [value]="p.code">{{ p.name }}</option> }</select></div>
          <div class="col-md-4"><label class="form-label" for="obu">Beta tester, free until (optional)</label>
            <input id="obu" class="form-control" type="date" name="beta_until" [(ngModel)]="m.beta_until"></div>
          <div class="col-md-8"><label class="form-label" for="ors">Reason (recorded in the audit log)</label>
            <input id="ors" class="form-control" name="reason" [(ngModel)]="m.reason" required minlength="5" placeholder="e.g. Signed contract, sales call 12 Dec"></div>
        </div>
        <button class="btn btn-brand mt-3" [disabled]="busy() || f.invalid">Create restaurant</button>
      </div></form>
    }`,
})
export class OnboardPage {
  private api = inject(Api).platform;
  provinces = Object.entries(PROVINCES);
  plans = signal<Plan[]>([]);
  busy = signal(false);
  error = signal<string | null>(null);
  done = signal<{ id: string; name: string; owner_email: string; temporary_password: string } | null>(null);
  origin = location.origin;
  m = { company_name: '', restaurant_name: '', location_name: '', province: 'ON', city: '', owner_first_name: '', owner_last_name: '',
    email: '', plan_code: 'growth', reason: '', beta_until: '' };

  constructor() {
    this.api.get<{ plans: Plan[] }>('/platform/plans').then((r) => this.plans.set(r.plans.filter((p) => p.is_active)))
      .catch((e) => this.error.set(toApiError(e).message));
  }

  async save() {
    this.busy.set(true); this.error.set(null);
    try { this.done.set(await this.api.post('/platform/tenants', { ...this.m, city: this.m.city || null, beta_until: this.m.beta_until || null, timezone: ZONE[this.m.province] ?? 'America/Toronto' })); }
    catch (e) { const err = toApiError(e); this.error.set(err.code === 'validation_error' ? 'Check the fields: ' + err.message : err.message); }
    finally { this.busy.set(false); }
  }
}
