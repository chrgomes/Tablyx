import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { LimitBars, LimitUse } from '../../shared/limit-bars';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';

interface PlanOption {
  code: string; name: string; description: string | null; price_cents: number; extra_location_price_cents: number;
  included_locations: number | null; max_locations: number | null; max_devices: number | null; devices_per_location: number | null;
  max_staff: number | null; features: string[]; current: boolean;
}
interface Subscription {
  plan: { code: string; name: string; price_cents: number }; features: string[]; limits: LimitUse[]; status: string;
  feature_labels: Record<string, string>; plans: PlanOption[]; beta_until: string | null;
}

/** The restaurant's plan (Phase 8a): usage against its limits, its features, and the other plans. Until online billing
 *  arrives (8b), plan changes are made by Tablyx. */
@Component({
  selector: 'app-plan',
  imports: [LimitBars, MoneyPipe, DatePipe, RouterLink],
  template: `
    <h1 class="h4 mb-3">Plan & limits</h1>
    @if (s(); as s) {
      @if (wanted(); as f) {
        <div class="alert alert-warning" data-testid="feature-needed"><strong>{{ s.feature_labels[f] ?? f }}</strong> is not in your {{ s.plan.name }} plan.
          The plans that include it are marked below.</div>
      }
      <div class="row g-3 mb-4">
        <div class="col-lg-5"><div class="card h-100"><div class="card-body">
          <div class="small text-secondary">Your plan</div>
          <div class="fs-4 fw-semibold" data-testid="current-plan">{{ s.plan.name }}</div>
          <div class="small text-secondary mb-3 text-capitalize">{{ s.status }}</div>
          @if (s.beta_until) {
            <div class="alert alert-info py-2 small" data-testid="beta-note"><i class="bi bi-stars me-1"></i><strong>Beta tester:</strong>
              free until {{ s.beta_until | date: 'longDate' }}. Thank you for helping us test Tablyx.</div>
          }
          <app-limit-bars [limits]="s.limits" />
        </div></div></div>
        <div class="col-lg-7"><div class="card h-100"><div class="card-body">
          <h2 class="h6">Included</h2>
          <ul class="list-unstyled mb-0">
            @for (f of featureCodes(); track f) {
              <li class="mb-1" [attr.data-feature]="f"><i class="bi me-2" [class]="s.features.includes(f) ? 'bi-check-circle-fill text-success' : 'bi-lock text-secondary'"></i>
                <span [class.text-secondary]="!s.features.includes(f)">{{ s.feature_labels[f] }}</span></li>
            }
            <li class="mb-1"><i class="bi bi-check-circle-fill text-success me-2"></i>Point of sale, kitchen screens, payments, menus, inventory, staff and reports</li>
          </ul>
        </div></div></div>
      </div>
      <h2 class="h5 mb-3">Plans</h2>
      <div class="row g-3" data-testid="plan-options">
        @for (p of s.plans; track p.code) {
          <div class="col-md-4"><div class="card h-100" [class.border-2]="p.current" [style.border-color]="p.current ? 'var(--tx-orange)' : null" [attr.data-plan]="p.code">
            <div class="card-body">
              <div class="d-flex"><h3 class="h5 me-auto">{{ p.name }}</h3>@if (p.current) { <span class="badge text-bg-warning">Current</span> }
                @else if (wanted() && p.features.includes(wanted()!)) { <span class="badge text-bg-success">Includes it</span> }</div>
              <div class="small text-secondary">{{ p.description }}</div>
              <div class="fs-4 fw-semibold mt-2">{{ p.price_cents | money }}<span class="fs-6 fw-normal text-secondary"> / month</span></div>
              @if (p.extra_location_price_cents) { <div class="small">+ {{ p.extra_location_price_cents | money }} per location after {{ p.included_locations }}</div> }
              <ul class="small mt-3 mb-0">
                <li>{{ p.max_locations ?? 'Unlimited' }} location{{ p.max_locations === 1 ? '' : 's' }}</li>
                <li>{{ p.max_devices ?? (p.devices_per_location ? p.devices_per_location + ' per location' : 'Unlimited') }} devices and screens</li>
                <li>{{ p.max_staff ?? 'Unlimited' }} staff accounts</li>
                @for (f of p.features; track f) { <li>{{ s.feature_labels[f] }}</li> }
              </ul>
            </div></div></div>
        }
      </div>
      <p class="small text-secondary mt-3">Prices in CAD per month, before tax. To pay or change your plan, see <a routerLink="/admin/billing">Billing</a> (owners) or contact Tablyx support. Moving to a smaller plan never deletes
        anything: if you are over a limit, everything you have keeps working, but you cannot add more.</p>
    } @else { <div class="text-center p-5"><span class="spinner-border"></span></div> }`,
})
export class PlanPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  s = signal<Subscription | null>(null);
  wanted = signal<string | null>(inject(ActivatedRoute).snapshot.queryParamMap.get('feature'));
  featureCodes = () => Object.keys(this.s()?.feature_labels ?? {});

  constructor() { this.api.get<Subscription>('/subscription').then((s) => this.s.set(s)).catch((e) => this.toasts.error(e)); }
}
