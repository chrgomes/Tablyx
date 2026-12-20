import { Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { PlatformSession } from '../../core/platform-session';
import { Toasts } from '../../shared/toast';
import { BILLING_LABEL, FLAG_TEXT, Overview, STATUS_BADGE } from '../platform-models';

@Component({
  selector: 'app-platform-home',
  imports: [RouterLink],
  template: `
    <div class="d-flex align-items-center mb-3">
      <h1 class="h4 mb-0 me-auto">Welcome, {{ session.me()?.name }}</h1>
      @if (session.can('tenants.status')) { <a class="btn btn-brand" routerLink="/platform/tenants/new"><i class="bi bi-plus-lg me-1"></i>Set up a restaurant</a> }
    </div>
    @if (o(); as o) {
      <div class="row g-3 mb-4">
        <div class="col-6 col-lg-3"><a class="card h-100 text-decoration-none" routerLink="/platform/tenants"><div class="card-body">
          <div class="small text-secondary">Restaurants</div><div class="fs-3 fw-semibold" data-testid="tenant-count">{{ o.tenants }}</div></div></a></div>
        <div class="col-6 col-lg-3"><a class="card h-100 text-decoration-none" routerLink="/platform/tenants" [queryParams]="{ beta: 'true' }"><div class="card-body">
          <div class="small text-secondary">Beta testers</div><div class="fs-3 fw-semibold" data-testid="beta-count">{{ o.beta }}</div></div></a></div>
        <div class="col-6 col-lg-3"><a class="card h-100 text-decoration-none" routerLink="/platform/feedback"><div class="card-body">
          <div class="small text-secondary">Feedback to read</div><div class="fs-3 fw-semibold" data-testid="feedback-count">{{ o.open_feedback }}</div></div></a></div>
        @for (s of statuses; track s) {
          <div class="col-6 col-lg-3"><a class="card h-100 text-decoration-none" routerLink="/platform/tenants" [queryParams]="{ status: s }"><div class="card-body">
            <div class="small text-secondary text-capitalize">{{ s }}</div><div class="fs-3 fw-semibold">{{ o.by_status[s] ?? 0 }}</div></div></a></div>
        }
      </div>
      @if (o.by_billing; as bb) {
        <div class="row g-3 mb-4" data-testid="billing-counts">
          @for (k of billingKeys; track k) {
            <div class="col-6 col-lg"><a class="card h-100 text-decoration-none" routerLink="/platform/tenants" [queryParams]="{ billing: k }" [attr.data-billing]="k"><div class="card-body py-2">
              <div class="small text-secondary">{{ billingLabel[k] }}</div><div class="fs-4 fw-semibold" [class.text-danger]="k === 'read_only' && bb[k]" [class.text-warning-emphasis]="k === 'past_due' && bb[k]">{{ bb[k] ?? 0 }}</div></div></a></div>
          }
        </div>
      }
      <div class="row g-3">
        <div class="col-lg-4">
          <div class="card h-100"><div class="card-header bg-white fw-semibold">By plan</div>
            <ul class="list-group list-group-flush">
              @for (p of plans(); track p[0]) {
                <a class="list-group-item list-group-item-action d-flex" routerLink="/platform/tenants" [queryParams]="{ plan: p[0] }">
                  <span class="text-capitalize me-auto">{{ p[0] }}</span><span class="fw-semibold">{{ p[1] }}</span></a>
              }
            </ul></div>
        </div>
        <div class="col-lg-8">
          <div class="card h-100"><div class="card-header bg-white d-flex">
            <span class="fw-semibold me-auto">Needs attention ({{ o.attention }})</span>
            <a class="small text-brand" routerLink="/platform/tenants" [queryParams]="{ attention: 'true' }">See all</a></div>
            <ul class="list-group list-group-flush" data-testid="attention">
              @for (t of o.attention_tenants; track t.id) {
                <a class="list-group-item list-group-item-action" [routerLink]="['/platform/tenants', t.id]">
                  <div class="d-flex"><span class="me-auto fw-semibold">{{ t.name }}</span><span class="badge" [class]="badge[t.status]">{{ t.status }}</span></div>
                  <div class="small text-secondary">{{ t.plan_name }} · @for (f of t.flags; track f) { <span class="me-2">{{ flagText[f] ?? f }}</span> }</div>
                </a>
              } @empty { <li class="list-group-item text-secondary small">Nothing needs attention.</li> }
            </ul></div>
        </div>
      </div>
    } @else { <div class="text-center p-5"><span class="spinner-border"></span></div> }`,
})
export class PlatformHomePage {
  session = inject(PlatformSession);
  private api = inject(Api).platform;
  private toasts = inject(Toasts);
  o = signal<Overview | null>(null);
  statuses = ['active', 'trial'];
  badge = STATUS_BADGE;
  flagText = FLAG_TEXT;
  billingLabel = BILLING_LABEL;
  billingKeys = ['trialing', 'active', 'past_due', 'read_only', 'beta'];
  plans = () => Object.entries(this.o()?.by_plan ?? {});

  constructor() { this.api.get<Overview>('/platform/overview').then((o) => this.o.set(o)).catch((e) => this.toasts.error(e)); }
}
