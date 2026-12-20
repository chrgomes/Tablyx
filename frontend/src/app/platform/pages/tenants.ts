import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { PlatformSession } from '../../core/platform-session';
import { Toasts } from '../../shared/toast';
import { BILLING_BADGE, BILLING_LABEL, FLAG_TEXT, LimitKind, STATUS_BADGE, TenantRow } from '../platform-models';

/** Every restaurant on Tablyx, with search, filters and usage against the plan. */
@Component({
  selector: 'app-platform-tenants',
  imports: [FormsModule, RouterLink, DatePipe],
  template: `
    <div class="d-flex flex-wrap align-items-center gap-2 mb-3">
      <h1 class="h4 mb-0 me-auto">Restaurants</h1>
      @if (session.can('tenants.status')) { <a class="btn btn-brand" routerLink="/platform/tenants/new"><i class="bi bi-plus-lg me-1"></i>Set up a restaurant</a> }
    </div>
    <form class="row g-2 mb-3" (ngSubmit)="apply()">
      <div class="col-md-3"><input class="form-control" name="q" [(ngModel)]="q" placeholder="Search name, owner or email" aria-label="Search"></div>
      <div class="col-6 col-md-2"><select class="form-select" name="status" [(ngModel)]="status" (change)="apply()" aria-label="Status">
        <option value="">Any status</option>@for (s of statuses; track s) { <option [value]="s">{{ s }}</option> }</select></div>
      <div class="col-6 col-md-2"><select class="form-select" name="plan" [(ngModel)]="plan" (change)="apply()" aria-label="Plan">
        <option value="">Any plan</option>@for (p of planCodes; track p) { <option [value]="p" class="text-capitalize">{{ p }}</option> }</select></div>
      <div class="col-6 col-md-2"><select class="form-select" name="billing" [(ngModel)]="billing" (change)="apply()" aria-label="Billing" data-testid="billing-filter">
        <option value="">Any billing</option>@for (b of billingStates; track b) { <option [value]="b">{{ billingLabel[b] }}</option> }</select></div>
      <div class="col-md-3 d-flex align-items-center gap-3">
        <div class="form-check mb-0"><input id="att" class="form-check-input" type="checkbox" name="attention" [(ngModel)]="attention" (change)="apply()">
          <label class="form-check-label" for="att">Needs attention</label></div>
        <div class="form-check mb-0"><input id="bet" class="form-check-input" type="checkbox" name="beta" [(ngModel)]="beta" (change)="apply()">
          <label class="form-check-label" for="bet">Beta</label></div>
        <button class="btn btn-outline-brand ms-auto">Search</button>
      </div>
    </form>
    <div class="card"><div class="table-responsive">
      <table class="table table-hover align-middle mb-0" data-testid="tenants">
        <thead class="small text-secondary"><tr><th>Restaurant</th><th>Status</th><th>Plan</th>
          <th class="text-end">Locations</th><th class="text-end">Devices</th><th class="text-end">Staff</th><th class="text-end">Orders 30 days</th><th>Flags</th></tr></thead>
        <tbody>
          @for (t of rows(); track t.id) {
            <tr role="button" (click)="open(t)" [attr.data-tenant]="t.slug">
              <td><a class="fw-semibold text-decoration-none text-reset" [routerLink]="['/platform/tenants', t.id]">{{ t.name }}</a>
                @if (t.beta_until) { <span class="badge bg-brand-2 ms-1" [title]="'Free until ' + t.beta_until">Beta</span> }
                <div class="small text-secondary">{{ t.owner_name }} · {{ t.owner_email }} · since {{ t.created_at | date: 'mediumDate' }}</div></td>
              <td><span class="badge" [class]="badge[t.status]">{{ t.status }}</span>
                @if (t.billing; as b) { <div><span class="badge mt-1" [class]="billingBadge[b.state]" [attr.data-billing]="b.state">{{ billingLabel[b.state] }}{{ b.days_left !== null && (b.state === 'trialing' || b.state === 'past_due') ? ' · ' + b.days_left + 'd' : '' }}</span></div> }</td>
              <td>{{ t.plan_name }} @if (t.has_overrides) { <i class="bi bi-plus-circle text-brand" title="Has extra allowances"></i> }</td>
              @for (k of kinds; track k) {
                <td class="text-end text-nowrap" [class.text-danger]="isOver(t, k)" [class.fw-semibold]="isAt(t, k)">
                  {{ t.usage[k].used }} / {{ t.usage[k].allowed ?? '∞' }}</td>
              }
              <td class="text-end">{{ t.orders_30d }}</td>
              <td class="small">@for (f of t.flags; track f) { <span class="badge text-bg-warning me-1">{{ flagText[f] ?? f }}</span> }</td>
            </tr>
          } @empty { <tr><td colspan="8" class="text-secondary">{{ loading() ? 'Loading…' : 'No restaurants match.' }}</td></tr> }
        </tbody>
      </table>
    </div></div>`,
})
export class TenantsPage {
  session = inject(PlatformSession);
  private api = inject(Api).platform;
  private toasts = inject(Toasts);
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  rows = signal<TenantRow[]>([]);
  loading = signal(true);
  statuses = ['trial', 'active', 'suspended', 'cancelled'];
  planCodes: string[] = [];
  kinds: LimitKind[] = ['locations', 'devices', 'staff'];
  badge = STATUS_BADGE;
  flagText = FLAG_TEXT;
  billingLabel = BILLING_LABEL; billingBadge = BILLING_BADGE;
  billingStates = ['trialing', 'active', 'past_due', 'read_only', 'beta'];
  q = ''; status = ''; plan = ''; billing = ''; attention = false; beta = false;

  constructor() {
    const p = this.route.snapshot.queryParamMap;
    this.q = p.get('q') ?? ''; this.status = p.get('status') ?? ''; this.plan = p.get('plan') ?? ''; this.billing = p.get('billing') ?? '';
    this.attention = p.get('attention') === 'true'; this.beta = p.get('beta') === 'true';
    this.api.get<{ plans: { code: string }[] }>('/platform/plans').then((r) => (this.planCodes = r.plans.map((x) => x.code))).catch(() => undefined);
    void this.load();
  }

  apply() {
    this.router.navigate([], { queryParams: { q: this.q || null, status: this.status || null, plan: this.plan || null, billing: this.billing || null,
      attention: this.attention ? 'true' : null, beta: this.beta ? 'true' : null }, replaceUrl: true });
    void this.load();
  }

  async load() {
    this.loading.set(true);
    try { this.rows.set(await this.api.get<TenantRow[]>('/platform/tenants', { q: this.q, status: this.status, plan: this.plan, billing: this.billing, attention: this.attention || null, beta: this.beta || null })); }
    catch (e) { this.toasts.error(e); } finally { this.loading.set(false); }
  }

  open(t: TenantRow) { this.router.navigate(['/platform/tenants', t.id]); }
  isAt(t: TenantRow, k: LimitKind) { const u = t.usage[k]; return u.allowed !== null && u.used >= u.allowed; }
  isOver(t: TenantRow, k: LimitKind) { const u = t.usage[k]; return u.allowed !== null && u.used > u.allowed; }
}
