import { DatePipe, DecimalPipe, PercentPipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Api, saveBlob } from '../../core/api';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { STATUS_BADGE } from '../platform-models';

interface Reports {
  generated_at: string; months: number; tenants: number;
  by_status: { status: string; tenants: number }[];
  by_plan: { plan_code: string; plan_name: string; tenants: number; live: number; paying: number }[];
  signups: { month: string; signups: number; beta: number }[];
  trials: { started: number; converted: number; trialing: number; lapsed: number; rate: number | null;
            by_month: { month: string; started: number; converted: number; trialing: number; lapsed: number }[] };
  mrr: { month: string; mrr_cents: number; paying_tenants: number }[]; mrr_current_cents: number; revenue_note: string;
  cancellations: { month: string; subscriptions_ended: number; suspended: number }[]; cancelled_now: number;
  largest: { tenant_id: string; name: string; plan_code: string; status: string; orders_30d: number;
             sales_30d_cents: number | null; locations: number; last_order_at: string | null }[];
  usage_day: string | null;
}

/** Platform reports (Phase 8c): status and plans, sign-ups, trial conversion, recurring revenue, cancellations and the
 *  largest restaurants. Each table exports to CSV. */
@Component({
  selector: 'app-platform-reports',
  imports: [DatePipe, DecimalPipe, PercentPipe, MoneyPipe, FormsModule, RouterLink],
  template: `
    <div class="d-flex flex-wrap align-items-center gap-2 mb-3">
      <h1 class="h4 mb-0 me-auto">Reports</h1>
      <label class="small text-secondary" for="rm">Months</label>
      <select id="rm" class="form-select w-auto" [(ngModel)]="months" (change)="load()">
        <option [ngValue]="3">3</option><option [ngValue]="6">6</option><option [ngValue]="12">12</option><option [ngValue]="24">24</option></select>
    </div>
    @if (r(); as r) {
      <div class="row g-3 mb-3">
        <div class="col-6 col-lg-3"><div class="card h-100"><div class="card-body">
          <div class="small text-secondary">Restaurants</div><div class="fs-3 fw-semibold">{{ r.tenants }}</div></div></div></div>
        <div class="col-6 col-lg-3"><div class="card h-100"><div class="card-body">
          <div class="small text-secondary">MRR (before tax)</div><div class="fs-3 fw-semibold" data-testid="mrr-now">{{ r.mrr_current_cents | money }}</div></div></div></div>
        <div class="col-6 col-lg-3"><div class="card h-100"><div class="card-body">
          <div class="small text-secondary">Trial to paid</div>
          <div class="fs-3 fw-semibold" data-testid="trial-rate">{{ r.trials.rate === null ? '—' : (r.trials.rate | percent: '1.0-1') }}</div>
          <div class="small text-secondary">{{ r.trials.converted }} of {{ r.trials.converted + r.trials.lapsed }} decided · {{ r.trials.trialing }} on trial</div></div></div></div>
        <div class="col-6 col-lg-3"><div class="card h-100"><div class="card-body">
          <div class="small text-secondary">Cancelled</div><div class="fs-3 fw-semibold">{{ r.cancelled_now }}</div></div></div></div>
      </div>
      <p class="small text-secondary"><i class="bi bi-info-circle me-1"></i>{{ r.revenue_note }}</p>

      <div class="row g-3">
        <div class="col-lg-6">
          <div class="card h-100"><div class="card-header bg-white d-flex align-items-center"><span class="fw-semibold me-auto">By status</span>
            <button class="btn btn-sm btn-outline-secondary" (click)="csv('status')"><i class="bi bi-download me-1"></i>CSV</button></div>
            <ul class="list-group list-group-flush">
              @for (s of r.by_status; track s.status) {
                <li class="list-group-item d-flex"><span class="badge text-capitalize me-auto" [class]="badge[s.status]">{{ s.status }}</span>{{ s.tenants }}</li>
              }
            </ul></div>
        </div>
        <div class="col-lg-6">
          <div class="card h-100"><div class="card-header bg-white d-flex align-items-center"><span class="fw-semibold me-auto">By plan</span>
            <button class="btn btn-sm btn-outline-secondary" (click)="csv('plans')"><i class="bi bi-download me-1"></i>CSV</button></div>
            <table class="table table-sm mb-0"><thead class="small text-secondary"><tr><th>Plan</th><th class="text-end">All</th><th class="text-end">Live</th><th class="text-end">Paying</th></tr></thead>
              <tbody>@for (p of r.by_plan; track p.plan_code) {
                <tr><td>{{ p.plan_name }}</td><td class="text-end">{{ p.tenants }}</td><td class="text-end">{{ p.live }}</td><td class="text-end">{{ p.paying }}</td></tr>
              }</tbody></table></div>
        </div>
        <div class="col-lg-6">
          <div class="card h-100"><div class="card-header bg-white d-flex align-items-center"><span class="fw-semibold me-auto">Recurring revenue</span>
            <button class="btn btn-sm btn-outline-secondary" (click)="csv('mrr')" data-testid="csv-mrr"><i class="bi bi-download me-1"></i>CSV</button></div>
            <table class="table table-sm mb-0" data-testid="report-mrr"><thead class="small text-secondary"><tr><th>Month</th><th class="text-end">MRR</th><th class="text-end">Paying</th></tr></thead>
              <tbody>@for (m of r.mrr; track m.month) {
                <tr><td>{{ m.month | date: 'MMM y' }}</td><td class="text-end">{{ m.mrr_cents | money }}</td><td class="text-end">{{ m.paying_tenants }}</td></tr>
              }</tbody></table></div>
        </div>
        <div class="col-lg-6">
          <div class="card h-100"><div class="card-header bg-white d-flex align-items-center"><span class="fw-semibold me-auto">Sign-ups and trials</span>
            <button class="btn btn-sm btn-outline-secondary me-1" (click)="csv('signups')"><i class="bi bi-download me-1"></i>Sign-ups</button>
            <button class="btn btn-sm btn-outline-secondary" (click)="csv('trials')"><i class="bi bi-download me-1"></i>Trials</button></div>
            <table class="table table-sm mb-0" data-testid="report-signups"><thead class="small text-secondary"><tr><th>Month</th><th class="text-end">Sign-ups</th><th class="text-end">Beta</th>
              <th class="text-end">Trials</th><th class="text-end">Paid</th><th class="text-end">Lapsed</th></tr></thead>
              <tbody>@for (m of r.signups; track m.month; let i = $index) {
                <tr><td>{{ m.month | date: 'MMM y' }}</td><td class="text-end">{{ m.signups }}</td><td class="text-end">{{ m.beta }}</td>
                  <td class="text-end">{{ r.trials.by_month[i].started }}</td><td class="text-end">{{ r.trials.by_month[i].converted }}</td>
                  <td class="text-end">{{ r.trials.by_month[i].lapsed }}</td></tr>
              }</tbody></table></div>
        </div>
        <div class="col-lg-6">
          <div class="card h-100"><div class="card-header bg-white d-flex align-items-center"><span class="fw-semibold me-auto">Cancellations</span>
            <button class="btn btn-sm btn-outline-secondary" (click)="csv('cancellations')"><i class="bi bi-download me-1"></i>CSV</button></div>
            <table class="table table-sm mb-0"><thead class="small text-secondary"><tr><th>Month</th><th class="text-end">Subscriptions ended</th><th class="text-end">Suspended</th></tr></thead>
              <tbody>@for (m of r.cancellations; track m.month) {
                <tr><td>{{ m.month | date: 'MMM y' }}</td><td class="text-end">{{ m.subscriptions_ended }}</td><td class="text-end">{{ m.suspended }}</td></tr>
              }</tbody></table></div>
        </div>
        <div class="col-lg-6">
          <div class="card h-100"><div class="card-header bg-white d-flex align-items-center"><span class="fw-semibold me-auto">Largest restaurants (30 days)</span>
            <button class="btn btn-sm btn-outline-secondary" (click)="csv('largest')"><i class="bi bi-download me-1"></i>CSV</button></div>
            <table class="table table-sm mb-0" data-testid="report-largest"><thead class="small text-secondary"><tr><th>Restaurant</th><th class="text-end">Orders</th><th class="text-end">Sales</th></tr></thead>
              <tbody>@for (t of r.largest; track t.tenant_id) {
                <tr><td><a class="text-brand" [routerLink]="['/platform/tenants', t.tenant_id]">{{ t.name }}</a></td>
                  <td class="text-end">{{ t.orders_30d | number }}</td>
                  <td class="text-end">{{ t.sales_30d_cents === null ? '—' : (t.sales_30d_cents | money) }}</td></tr>
              }</tbody></table>
            @if (r.usage_day) { <div class="card-footer small text-secondary">Sales from the nightly counts of {{ r.usage_day | date: 'mediumDate' }}.</div> }
          </div>
        </div>
      </div>
    } @else { <div class="text-center p-5"><span class="spinner-border"></span></div> }`,
})
export class PlatformReportsPage {
  private api = inject(Api).platform;
  private toasts = inject(Toasts);
  r = signal<Reports | null>(null);
  months = 12;
  badge = STATUS_BADGE;

  constructor() { void this.load(); }

  async load() {
    try { this.r.set(await this.api.get<Reports>('/platform/reports/summary', { months: this.months })); } catch (e) { this.toasts.error(e); }
  }

  async csv(report: string) {
    try {
      const b = await this.api.blob(`/platform/reports/${report}.csv`, { months: this.months });
      saveBlob(b, `tablyx-${report}-${new Date().toISOString().slice(0, 10)}.csv`);
    } catch (e) { this.toasts.error(e); }
  }
}
