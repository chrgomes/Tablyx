import { DatePipe } from '@angular/common';
import { Component, inject, input, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Api, toApiError } from '../../core/api';
import { PlatformSession } from '../../core/platform-session';
import { LimitBars } from '../../shared/limit-bars';
import { Modal } from '../../shared/modal';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { BillingOut, TenantBillingCard } from './tenant-billing';
import { TenantSupportCard } from './tenant-support';
import { FeedbackRow, Override, Plan, STATUS_BADGE, TenantDetail } from '../platform-models';

interface Ask { title: string; text: string; confirm: string; danger?: boolean; run: (reason: string) => Promise<TenantDetail>; done: string; }

/** One restaurant: plan and usage, extra allowances, suspension, notes, locations and its platform audit trail.
 *  Every change asks for a reason, which goes into the audit log. Opening this page is itself recorded. */
@Component({
  selector: 'app-platform-tenant',
  imports: [FormsModule, RouterLink, DatePipe, MoneyPipe, LimitBars, Modal, TenantBillingCard, TenantSupportCard],
  template: `
    <a class="small text-brand" routerLink="/platform/tenants"><i class="bi bi-arrow-left"></i> Restaurants</a>
    @if (t(); as t) {
      <div class="d-flex flex-wrap align-items-start gap-2 mt-2 mb-3">
        <div class="me-auto">
          <h1 class="h4 mb-1">{{ t.name }} <span class="badge align-middle fs-6" [class]="badge[t.status]" data-testid="status">{{ t.status }}</span>
            @if (t.beta_until) { <span class="badge align-middle fs-6 bg-brand-2 ms-1" data-testid="beta-badge">Beta tester</span> }</h1>
          <div class="small text-secondary">{{ t.slug }} · since {{ t.created_at | date: 'mediumDate' }} · {{ t.timezone }}
            @if (t.owner) { · owner {{ t.owner.name }} ({{ t.owner.email }}) }</div>
        </div>
        @if (session.can('tenants.status')) {
          @if (t.status === 'suspended') { <button class="btn btn-success" (click)="reactivate()" data-action="reactivate"><i class="bi bi-play-circle me-1"></i>Reactivate</button> }
          @else { <button class="btn btn-outline-danger" (click)="suspend()" data-action="suspend"><i class="bi bi-pause-circle me-1"></i>Suspend</button> }
        }
      </div>
      @if (t.status === 'suspended') {
        <div class="alert alert-danger" data-testid="suspended">Suspended {{ t.suspended_at | date: 'medium' }}: {{ t.suspension_reason }}.
          Staff cannot sign in, terminals and kitchen screens stop, and online ordering is closed. Nothing has been deleted.</div>
      }
      <div class="row g-3">
        <div class="col-xl-7">
          <div class="card mb-3"><div class="card-header bg-white d-flex align-items-center">
            <span class="fw-semibold me-auto">Plan: <span data-testid="plan-name">{{ t.plan.name }}</span></span>
            <span class="small text-secondary">{{ t.plan.price_cents | money }} / month</span></div>
            <div class="card-body">
              <app-limit-bars [limits]="t.limits" />
              <h2 class="h6 mt-2">Features</h2>
              <ul class="list-unstyled small mb-3" data-testid="features">
                @for (f of t.features_all; track f.code) {
                  <li [attr.data-feature]="f.code"><i class="bi me-1" [class]="has(f.code) ? 'bi-check-circle-fill text-success' : 'bi-dash-circle text-secondary'"></i>
                    {{ f.label }} @if (has(f.code) && !f.included) { <span class="badge text-bg-light border">extra</span> }</li>
                }
              </ul>
              @if (session.can('tenants.plan')) {
                <form class="row g-2 align-items-end border-top pt-3" (ngSubmit)="changePlan()" #pf="ngForm" data-testid="plan-form">
                  <div class="col-sm-4"><label class="form-label small" for="np">Move to plan</label>
                    <select id="np" class="form-select form-select-sm" name="plan" [(ngModel)]="newPlan" required>
                      @for (p of plans(); track p.code) { @if (p.code !== t.plan.code && p.is_active) { <option [value]="p.code">{{ p.name }}</option> } }
                    </select></div>
                  <div class="col-sm-5"><label class="form-label small" for="npr">Reason</label>
                    <input id="npr" class="form-control form-control-sm" name="reason" [(ngModel)]="planReason" required minlength="5"></div>
                  <div class="col-sm-3"><button class="btn btn-sm btn-brand w-100" [disabled]="busy() || pf.invalid">Change plan</button></div>
                  <div class="col-12 small text-secondary">A smaller plan never removes anything: if the restaurant is over a new limit it keeps what it has and cannot add more; areas outside the plan are hidden and their data is kept.</div>
                </form>
              }
            </div></div>

          <div class="card mb-3"><div class="card-header bg-white fw-semibold">Extra allowances</div>
            <ul class="list-group list-group-flush" data-testid="overrides">
              @for (o of t.overrides; track o.id) {
                <li class="list-group-item d-flex align-items-center gap-2" [class.text-secondary]="!o.active">
                  <div class="me-auto"><span class="fw-semibold">{{ overrideText(o) }}</span>
                    <div class="small">{{ o.reason }} · added {{ o.created_at | date: 'mediumDate' }}
                      @if (o.ends_on) { · until {{ o.ends_on | date: 'mediumDate' }} }
                      @if (o.ended_at) { · ended {{ o.ended_at | date: 'mediumDate' }} } @else if (!o.active) { · expired }</div></div>
                  @if (o.active && session.can('tenants.plan')) { <button class="btn btn-sm btn-outline-secondary" (click)="endOverride(o)">End</button> }
                </li>
              } @empty { <li class="list-group-item small text-secondary">None. The plan's limits apply.</li> }
            </ul>
            @if (session.can('tenants.plan')) {
              <form class="card-body border-top row g-2 align-items-end" (ngSubmit)="addOverride()" #of="ngForm" data-testid="override-form">
                <div class="col-sm-3"><label class="form-label small" for="ok">Allow more</label>
                  <select id="ok" class="form-select form-select-sm" name="kind" [(ngModel)]="ov.kind">
                    <option value="locations">Locations</option><option value="devices">Devices</option><option value="staff">Staff</option><option value="feature">A feature</option></select></div>
                @if (ov.kind === 'feature') {
                  <div class="col-sm-3"><label class="form-label small" for="of">Feature</label>
                    <select id="of" class="form-select form-select-sm" name="feature" [(ngModel)]="ov.feature" required>
                      @for (f of t.features_all; track f.code) { @if (!has(f.code)) { <option [value]="f.code">{{ f.label }}</option> } }</select></div>
                } @else {
                  <div class="col-sm-2"><label class="form-label small" for="oa">How many</label>
                    <input id="oa" class="form-control form-control-sm" type="number" min="1" max="1000" name="amount" [(ngModel)]="ov.amount" required></div>
                }
                <div class="col-sm-3"><label class="form-label small" for="oe">Until (optional)</label>
                  <input id="oe" class="form-control form-control-sm" type="date" name="ends_on" [(ngModel)]="ov.ends_on" [min]="today"></div>
                <div class="col-sm"><label class="form-label small" for="or">Reason</label>
                  <input id="or" class="form-control form-control-sm" name="reason" [(ngModel)]="ov.reason" required minlength="5"></div>
                <div class="col-sm-auto"><button class="btn btn-sm btn-outline-brand" [disabled]="busy() || of.invalid">Add</button></div>
              </form>
            }
          </div>
        </div>

        <div class="col-xl-5">
          <app-tenant-support [tenantId]="t.id" [grant]="t.support_grant ?? null" [usage]="t.usage_history ?? []" />
          <app-tenant-billing [tenantId]="t.id" [billing]="t.billing" [invoices]="t.invoices" (changed)="billingChanged($event)" />
          <div class="card mb-3" data-testid="beta"><div class="card-header bg-white fw-semibold">Beta tester</div>
            <div class="card-body small">
              @if (t.beta_until) { <p class="mb-2">Free on {{ t.plan.name }} until <strong data-testid="beta-until">{{ t.beta_until | date: 'mediumDate' }}</strong>.
                After that it follows the normal plan and billing.</p> }
              @else { <p class="mb-2 text-secondary">Not a beta tester.</p> }
              @if (session.can('tenants.plan')) {
                <form class="row g-2 align-items-end" (ngSubmit)="saveBeta()" #bf="ngForm">
                  <div class="col-sm-5"><label class="form-label small" for="bu">Free until</label>
                    <input id="bu" type="date" class="form-control form-control-sm" name="beta_until" [(ngModel)]="betaUntil" [min]="today" required></div>
                  <div class="col-sm-7"><label class="form-label small" for="br">Reason</label>
                    <input id="br" class="form-control form-control-sm" name="reason" [(ngModel)]="betaReason" required minlength="5"></div>
                  <div class="col-12 d-flex gap-2">
                    <button class="btn btn-sm btn-brand" [disabled]="busy() || bf.invalid">{{ t.beta_until ? 'Change date' : 'Make beta tester' }}</button>
                    @if (t.beta_until) { <button type="button" class="btn btn-sm btn-outline-danger" (click)="endBeta()" data-action="end-beta">End beta</button> }
                  </div>
                </form>
              }
            </div></div>
          <div class="card mb-3"><div class="card-header bg-white fw-semibold">Feedback</div>
            <ul class="list-group list-group-flush" data-testid="tenant-feedback">
              @for (f of t.feedback; track f.id) {
                <li class="list-group-item small" [class.bg-light]="f.handled_at"><div style="white-space: pre-wrap">{{ f.message }}</div>
                  <div class="d-flex align-items-center"><span class="text-secondary me-auto">{{ f.author_name }} · {{ f.app === 'pos' ? 'POS' : 'Admin' }} · {{ f.created_at | date: 'short' }}</span>
                    @if (f.handled_at) { <span class="text-success"><i class="bi bi-check2"></i> {{ f.handled_by_name }}</span> }
                    @else if (session.can('tenants.notes')) { <button class="btn btn-sm btn-link text-brand p-0" (click)="handled(f)">Mark handled</button> }</div></li>
              } @empty { <li class="list-group-item small text-secondary">No feedback.</li> }
            </ul></div>
          <div class="card mb-3"><div class="card-header bg-white fw-semibold">Notes</div>
            <form class="card-body border-bottom" (ngSubmit)="addNote()" #nf="ngForm">
              <textarea class="form-control form-control-sm mb-2" rows="2" name="note" [(ngModel)]="note" required maxlength="4000"
                        placeholder="Visible to Tablyx staff only" aria-label="New note"></textarea>
              <button class="btn btn-sm btn-outline-brand" [disabled]="busy() || nf.invalid">Add note</button>
            </form>
            <ul class="list-group list-group-flush" data-testid="notes">
              @for (n of t.notes; track n.id) {
                <li class="list-group-item small"><div style="white-space: pre-wrap">{{ n.body }}</div>
                  <div class="text-secondary">{{ n.author_name }} · {{ n.created_at | date: 'medium' }}</div></li>
              } @empty { <li class="list-group-item small text-secondary">No notes.</li> }
            </ul></div>
          <div class="card mb-3"><div class="card-header bg-white fw-semibold">Locations</div>
            <ul class="list-group list-group-flush">
              @for (l of t.locations; track l.id) {
                <li class="list-group-item small d-flex"><span class="me-auto">{{ l.name }}</span>
                  <span class="text-secondary">{{ l.city }} {{ l.province }} @if (!l.is_active) { · inactive }</span></li>
              }
            </ul></div>
        </div>
      </div>

      @if (t.audit) {
        <div class="card"><div class="card-header bg-white fw-semibold">Platform activity on this restaurant</div>
          <div class="table-responsive"><table class="table table-sm small mb-0" data-testid="tenant-audit">
            <thead class="text-secondary"><tr><th>When</th><th>Who</th><th>What</th><th>Reason</th></tr></thead>
            <tbody>@for (a of t.audit; track a.id) {
              <tr><td class="text-nowrap">{{ a.created_at | date: 'short' }}</td><td>{{ a.actor_name }}</td><td>{{ a.action.replace('platform.', '') }}</td><td>{{ a.reason }}</td></tr>
            }</tbody></table></div></div>
      }
    } @else if (error()) { <div class="alert alert-danger mt-3">{{ error() }}</div> }
    @else { <div class="text-center p-5"><span class="spinner-border"></span></div> }

    @if (ask(); as a) {
      <app-modal [title]="a.title" (closed)="ask.set(null)">
        <p class="small">{{ a.text }}</p>
        <label class="form-label small" for="ar">Reason (recorded in the audit log)</label>
        <input id="ar" class="form-control" [(ngModel)]="askReason" minlength="5" autofocus data-testid="ask-reason">
        <div footer>
          <button class="btn btn-outline-secondary" (click)="ask.set(null)">Cancel</button>
          <button class="btn" [class]="a.danger ? 'btn-danger' : 'btn-brand'" [disabled]="busy() || askReason.trim().length < 5" (click)="confirm()" data-testid="ask-confirm">{{ a.confirm }}</button>
        </div>
      </app-modal>
    }`,
})
export class TenantPage implements OnInit {
  session = inject(PlatformSession);
  private api = inject(Api).platform;
  private toasts = inject(Toasts);
  id = input.required<string>();
  t = signal<TenantDetail | null>(null);
  plans = signal<Plan[]>([]);
  error = signal<string | null>(null);
  busy = signal(false);
  ask = signal<Ask | null>(null);
  askReason = '';
  badge = STATUS_BADGE;
  today = new Date().toISOString().slice(0, 10);
  newPlan = ''; planReason = ''; note = ''; betaUntil = ''; betaReason = '';
  ov = this.blankOverride();

  ngOnInit() {
    this.api.get<TenantDetail>(`/platform/tenants/${this.id()}`).then((t) => { this.t.set(t); this.betaUntil = t.beta_until ?? ''; }).catch((e) => this.error.set(toApiError(e).message));
    this.api.get<{ plans: Plan[] }>('/platform/plans').then((r) => this.plans.set(r.plans)).catch(() => undefined);
  }

  has(code: string) { return this.t()?.features.includes(code) ?? false; }
  overrideText(o: Override) {
    if (o.kind === 'feature') return 'Feature: ' + (this.t()?.features_all.find((f) => f.code === o.feature)?.label ?? o.feature);
    return `+${o.amount} ${o.amount === 1 ? o.kind.replace(/s$/, '') : o.kind}`;
  }
  private blankOverride() { return { kind: 'locations' as Override['kind'], amount: 1 as number | null, feature: '', ends_on: '', reason: '' }; }

  private async act(fn: () => Promise<TenantDetail>, done: string): Promise<boolean> {
    this.busy.set(true);
    try { const t = await fn(); this.t.set(t); this.toasts.success(done); return true; }
    catch (e) { this.toasts.error(e); return false; }
    finally { this.busy.set(false); }
  }

  async changePlan() {
    const t = await this.act(() => this.api.post<TenantDetail>(`/platform/tenants/${this.id()}/plan`, { plan_code: this.newPlan, reason: this.planReason }), 'Plan changed');
    if (!t) return;
    const over = this.t()?.over_limits ?? [];
    if (over.length) this.toasts.show(`Now over the ${over.map((l) => l.label).join(', ')} limit: everything keeps working, nothing more can be added.`, 'warning', 9000);
    this.newPlan = ''; this.planReason = '';
  }

  async addOverride() {
    const o = this.ov;
    const body = { kind: o.kind, reason: o.reason, ends_on: o.ends_on || null, ...(o.kind === 'feature' ? { feature: o.feature } : { amount: o.amount }) };
    if (await this.act(() => this.api.post<TenantDetail>(`/platform/tenants/${this.id()}/overrides`, body), 'Allowance added')) this.ov = this.blankOverride();
  }

  endOverride(o: Override) {
    this.open({ title: 'End this allowance', text: `${this.overrideText(o)} stops at once. Anything already added keeps working.`, confirm: 'End allowance',
      run: (reason) => this.api.post<TenantDetail>(`/platform/tenants/${this.id()}/overrides/${o.id}/end`, { reason }), done: 'Allowance ended' });
  }

  suspend() {
    this.open({ title: `Suspend ${this.t()?.name}`, danger: true, confirm: 'Suspend',
      text: 'Staff are signed out and cannot sign in, terminals and kitchen screens stop, and online ordering closes. Nothing is deleted; reactivating restores everything.',
      run: (reason) => this.api.post<TenantDetail>(`/platform/tenants/${this.id()}/suspend`, { reason }), done: 'Restaurant suspended' });
  }

  reactivate() {
    this.open({ title: `Reactivate ${this.t()?.name}`, confirm: 'Reactivate', text: 'The restaurant goes back to the status it had before the suspension.',
      run: (reason) => this.api.post<TenantDetail>(`/platform/tenants/${this.id()}/reactivate`, { reason }), done: 'Restaurant reactivated' });
  }

  async saveBeta() {
    if (await this.act(() => this.api.post<TenantDetail>(`/platform/tenants/${this.id()}/beta`, { beta_until: this.betaUntil, reason: this.betaReason }), 'Beta date saved')) this.betaReason = '';
  }

  endBeta() {
    this.open({ title: 'End the beta', confirm: 'End beta', danger: true,
      text: 'The restaurant stops being a beta tester now and follows its plan and normal billing.',
      run: (reason) => this.api.post<TenantDetail>(`/platform/tenants/${this.id()}/beta`, { beta_until: null, reason }), done: 'Beta ended' });
  }

  billingChanged(out: BillingOut) { this.t.update((t) => t ? { ...t, billing: out.billing, invoices: out.invoices } : t); }

  async handled(f: FeedbackRow) {
    try {
      const h = await this.api.post<FeedbackRow>(`/platform/tenants/${this.id()}/feedback/${f.id}/handled`);
      this.t.update((t) => t ? { ...t, feedback: t.feedback.map((x) => x.id === h.id ? { ...x, ...h } : x) } : t);
    } catch (e) { this.toasts.error(e); }
  }

  private open(a: Ask) { this.askReason = ''; this.ask.set(a); }
  async confirm() {
    const a = this.ask();
    if (a && (await this.act(() => a.run(this.askReason.trim()), a.done))) this.ask.set(null);
  }

  async addNote() {
    this.busy.set(true);
    try {
      const n = await this.api.post<TenantDetail['notes'][number]>(`/platform/tenants/${this.id()}/notes`, { body: this.note });
      this.t.update((t) => t ? { ...t, notes: [n, ...t.notes] } : t);
      this.note = '';
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
}
