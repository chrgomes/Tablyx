import { DatePipe } from '@angular/common';
import { Component, OnDestroy, computed, effect, inject, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import type { ChartConfiguration } from 'chart.js';
import { Today } from '../../core/analytics';
import { Api } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { Device, DiningTable, Employee, Menu, TaxRate } from '../../core/models';
import { ChartView, KpiCardView, PALETTE, SERIES, moneyTick } from '../../shared/kpi';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

interface Step { done: boolean; label: string; link: string; hint: string; }
const REFRESH_MS = 30_000;

/** The live Today dashboard (Phase 7a): the business day in progress at the selected location, refreshed every 30 seconds,
 * compared with the same weekday last week at the same time of day. The setup checklist stays until setup is done. */
@Component({
  selector: 'app-dashboard',
  imports: [RouterLink, MoneyPipe, DatePipe, KpiCardView, ChartView],
  template: `
    <div class="d-flex flex-wrap align-items-end gap-2 mb-3">
      <div class="me-auto">
        <h1 class="h3 mb-0">Today</h1>
        <div class="text-secondary small">
          {{ ctx.location()?.name }}
          @if (data(); as d) {
            · Business day {{ d.business_day | date: 'EEE MMM d' }}
            @if (d.opens_at) { · {{ d.opens_at | date: 'h:mm a' : offset() }} to {{ d.closes_at | date: 'h:mm a' : offset() }} } @else { · closed today }
            · compared with {{ d.compare_day | date: 'EEE MMM d' }} at the same time
          }
        </div>
      </div>
      @if (canView) {
        <span class="small text-secondary" aria-live="polite">
          @if (loading()) { <span class="spinner-border spinner-border-sm me-1"></span> }
          @if (updated()) { Updated {{ updated() | date: 'h:mm:ss a' }} }
        </span>
        <button class="btn btn-sm btn-outline-secondary" (click)="refresh()" aria-label="Refresh"><i class="bi bi-arrow-clockwise"></i></button>
        <a class="btn btn-sm btn-outline-primary" routerLink="/admin/reports"><i class="bi bi-graph-up me-1"></i>Reports</a>
      }
    </div>

    @if (!canView) {
      <div class="alert alert-secondary">Welcome, {{ session.me()?.first_name }}. Your role does not include sales analytics.</div>
    } @else if (error()) {
      <div class="alert alert-warning">{{ error() }}</div>
    }

    @if (data(); as d) {
      <div class="row g-3 mb-3">
        @for (c of d.cards; track c.key) { <div class="col-6 col-md-4 col-xl-2"><app-kpi-card [card]="c" /></div> }
      </div>

      <div class="row g-3 mb-3">
        <div class="col-lg-8">
          <div class="card h-100"><div class="card-header fw-semibold">Sales by hour <span class="small text-secondary fw-normal">today vs {{ d.compare_day | date: 'EEE MMM d' }}</span></div>
            <div class="card-body"><app-chart [config]="hourChart()" label="Net sales by hour today compared with last week" /></div></div>
        </div>
        <div class="col-lg-4">
          <div class="card h-100"><div class="card-header fw-semibold">Needs attention</div>
            @if (d.attention.length) {
              <ul class="list-group list-group-flush">
                @for (a of d.attention; track $index) {
                  <li class="list-group-item d-flex gap-2 small">
                    <i class="bi" [class]="a.severity === 'critical' ? 'bi-exclamation-octagon-fill text-danger' : a.severity === 'warning' ? 'bi-exclamation-triangle-fill text-warning' : 'bi-info-circle text-primary'"></i>
                    <span class="me-auto">{{ a.text }}@if (a.detail) { <span class="d-block text-secondary">{{ a.detail }}</span> }</span>
                    @if (a.alert_id) { <button class="btn btn-link btn-sm p-0 text-nowrap" (click)="acknowledge(a.alert_id)" data-ack>Acknowledge</button> }
                    @else if (a.insight_id) { <button class="btn btn-link btn-sm p-0 text-nowrap" (click)="acknowledgeInsight(a.insight_id)" data-ack-insight>Acknowledge</button> }
                    @else { <a [routerLink]="a.link" class="text-nowrap">Open</a> }
                  </li>
                }
              </ul>
            } @else { <div class="card-body text-secondary small"><i class="bi bi-check-circle text-success me-1"></i>Nothing needs attention right now.</div> }
          </div>
        </div>
      </div>

      <div class="row g-3 mb-3">
        <div class="col-md-6 col-xl-3">
          <div class="card h-100"><div class="card-header fw-semibold">Right now</div>
            <ul class="list-group list-group-flush small">
              <li class="list-group-item d-flex"><span class="me-auto">Open checks</span><b>{{ d.open_checks.count }}</b></li>
              <li class="list-group-item d-flex"><span class="me-auto">Open check value</span><b>{{ d.open_checks.total_cents | money }}</b></li>
              <li class="list-group-item d-flex"><span class="me-auto">Tables in use</span><b>{{ d.tables.in_use }} / {{ d.tables.total }}</b></li>
              <li class="list-group-item d-flex"><span class="me-auto">Staff on the clock</span><b>{{ d.staff.on_clock }}</b></li>
              <li class="list-group-item d-flex"><span class="me-auto">On break</span><b>{{ d.staff.on_break }}</b></li>
            </ul>
          </div>
        </div>
        <div class="col-md-6 col-xl-3">
          <div class="card h-100"><div class="card-header fw-semibold">Kitchen</div>
            <div class="card-body small">
              <div class="d-flex mb-2"><span class="me-auto">Open tickets</span><b>{{ d.kitchen.open_tickets }}</b></div>
              <div class="d-flex mb-2"><span class="me-auto">Late (over {{ d.kitchen.late_after_minutes }} min)</span>
                <b [class.text-danger]="d.kitchen.late_tickets">{{ d.kitchen.late_tickets }}</b></div>
              @for (s of d.kitchen.stations; track s.station) {
                <div class="d-flex border-top pt-1 mt-1"><span class="me-auto">{{ s.station }}</span>
                  <span>{{ s.open }} open · {{ s.average_age_minutes }} min avg</span></div>
              } @empty { <div class="text-secondary">No tickets on the line.</div> }
            </div>
          </div>
        </div>
        <div class="col-md-6 col-xl-3">
          <div class="card h-100"><div class="card-header fw-semibold">Channels</div>
            <div class="card-body">
              @if (activeChannels().length) { <app-chart [config]="channelChart()" [height]="180" label="Net sales by channel today" /> }
              @else { <div class="text-secondary small">No sales yet today.</div> }
            </div>
          </div>
        </div>
        <div class="col-md-6 col-xl-3">
          <div class="card h-100"><div class="card-header fw-semibold">Top items</div>
            <ul class="list-group list-group-flush small">
              @for (p of d.top_products; track p.name) {
                <li class="list-group-item d-flex"><span class="me-auto">{{ p.quantity }} × {{ p.name }}</span><b>{{ p.net_cents | money }}</b></li>
              } @empty { <li class="list-group-item text-secondary">No items sold yet today.</li> }
            </ul>
          </div>
        </div>
      </div>

      @if (d.upcoming.length) {
        <div class="card mb-3"><div class="card-header fw-semibold">Coming up</div>
          <ul class="list-group list-group-flush small">
            @for (u of d.upcoming; track $index) {
              <li class="list-group-item d-flex gap-3">
                <span class="text-nowrap fw-semibold">{{ u.at | date: (u.kind === 'catering' ? 'EEE h:mm a' : 'h:mm a') : offset() }}</span>
                <span class="me-auto">{{ u.title }} <span class="text-secondary">· {{ u.detail }}</span></span>
                <span class="badge text-bg-light">{{ u.status }}</span><a [routerLink]="u.link">Open</a>
              </li>
            }
          </ul>
        </div>
      }
    }

    @if (steps().length) {
      <div class="card">
        <div class="card-header fw-semibold">Set up {{ ctx.location()?.name }}</div>
        <ul class="list-group list-group-flush">
          @for (s of steps(); track s.label) {
            <li class="list-group-item d-flex align-items-center">
              <i class="bi fs-5 me-3" [class]="s.done ? 'bi-check-circle-fill text-success' : 'bi-circle text-secondary'"></i>
              <div class="me-auto"><div [class.text-decoration-line-through]="s.done">{{ s.label }}</div>
                <div class="small text-secondary">{{ s.hint }}</div></div>
              @if (!s.done) { <a class="btn btn-sm btn-outline-primary" [routerLink]="s.link">Open</a> }
            </li>
          }
        </ul>
      </div>
    }`,
})
export class DashboardPage implements OnDestroy {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  session = inject(AdminSession);
  ctx = inject(AdminContext);
  canView = this.session.has('analytics.view');
  data = signal<Today | null>(null);
  error = signal<string | null>(null);
  loading = signal(false);
  updated = signal<Date | null>(null);
  steps = signal<Step[]>([]);
  private timer: ReturnType<typeof setInterval> | null = null;

  /** Times shown in the location's own time zone, whatever the browser's. */
  offset = computed(() => {
    const tz = this.data()?.location.timezone;
    if (!tz) return undefined;
    const part = new Intl.DateTimeFormat('en-CA', { timeZone: tz, timeZoneName: 'longOffset' }).formatToParts(new Date())
      .find((p) => p.type === 'timeZoneName')?.value ?? 'GMT';
    return part === 'GMT' ? '+0000' : part.replace('GMT', '').replace(':', '');
  });
  activeChannels = computed(() => (this.data()?.channels ?? []).filter((c) => c.orders || c.net_cents));

  hourChart = computed<ChartConfiguration>(() => {
    const d = this.data();
    const rows = (d?.hourly ?? []);
    const used = rows.filter((r) => r.net_cents || r.compare_net_cents);
    const from = Math.min(...(used.length ? used.map((r) => r.hour) : [11]), 11);
    const to = Math.max(...(used.length ? used.map((r) => r.hour) : [22]), 22);
    const span = rows.filter((r) => r.hour >= from && r.hour <= to);
    const label = (h: number) => `${((h + 11) % 12) + 1}${h < 12 ? 'a' : 'p'}`;
    return {
      type: 'bar',
      data: {
        labels: span.map((r) => label(r.hour)),
        datasets: [
          { label: 'Today', data: span.map((r) => r.net_cents), backgroundColor: SERIES.current },
          { label: 'Same day last week', data: span.map((r) => r.compare_net_cents ?? 0), backgroundColor: SERIES.compare },
        ],
      },
      options: { scales: { y: { ticks: { callback: moneyTick } } },
        plugins: { tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${moneyTick(c.parsed.y ?? 0)}` } } } },
    };
  });

  channelChart = computed<ChartConfiguration>(() => {
    const rows = this.activeChannels();
    return {
      type: 'doughnut',
      data: { labels: rows.map((r) => r.label), datasets: [{ data: rows.map((r) => r.net_cents), backgroundColor: PALETTE }] },
      options: { plugins: { legend: { position: 'right' }, tooltip: { callbacks: { label: (c) => `${c.label}: ${moneyTick(c.parsed as unknown as number)}` } } } },
    };
  });

  constructor() {
    effect(() => {
      const loc = this.ctx.location();
      if (!loc) return;
      untracked(() => { this.data.set(null); void this.refresh(); void this.loadSteps(loc.id); });
    });
    if (this.canView) this.timer = setInterval(() => { if (!document.hidden) void this.refresh(); }, REFRESH_MS);
  }

  ngOnDestroy() { if (this.timer) clearInterval(this.timer); }

  async acknowledge(id: string) {
    try {
      await this.api.post(`/analytics/alerts/${id}/acknowledge`);
      this.data.update((d) => d ? { ...d, attention: d.attention.filter((a) => a.alert_id !== id) } : d);
    } catch (e) { this.toasts.error(e); }
  }

  async acknowledgeInsight(id: string) {
    try {
      await this.api.post(`/analytics/insights/${id}/acknowledge`);
      this.data.update((d) => d ? { ...d, attention: d.attention.filter((a) => a.insight_id !== id) } : d);
    } catch (e) { this.toasts.error(e); }
  }

  async refresh() {
    const loc = this.ctx.location();
    if (!loc || !this.canView || this.loading()) return;
    this.loading.set(true);
    try {
      this.data.set(await this.api.get<Today>('/analytics/today', { location_id: loc.id }));
      this.error.set(null);
      this.updated.set(new Date());
    } catch (e) {
      this.error.set((e as { message?: string }).message ?? 'Could not load today\u2019s figures');
    } finally { this.loading.set(false); }
  }

  private async loadSteps(locId: string) {
    const can = (p: string) => this.session.has(p);
    try {
      const [rates, menus, employees, devices, tables] = await Promise.all([
        this.api.get<TaxRate[]>(`/locations/${locId}/tax-rates`),
        this.api.get<Menu[]>('/menus'),
        can('employees.manage') ? this.api.get<Employee[]>('/employees') : Promise.resolve(null),
        can('devices.manage') ? this.api.get<Device[]>('/devices', { location_id: locId }) : Promise.resolve(null),
        this.api.get<DiningTable[]>(`/locations/${locId}/tables`),
      ]);
      const menuHere = menus.some((m) => m.is_active && m.location_ids.includes(locId) && m.categories.some((c) => c.product_ids.length));
      const steps: Step[] = [
        { done: rates.length > 0 && rates.every((r) => !r.needs_review), label: 'Confirm sales tax rates', link: '/admin/locations',
          hint: 'Default provincial rates were added; review them with your accountant.' },
        { done: menuHere, label: 'Build a menu for this location', link: '/admin/menus', hint: 'Create products, put them in categories, and offer the menu here.' },
        { done: tables.length > 0, label: 'Lay out your tables', link: '/admin/tables', hint: 'Needed for dine-in service.' },
        { done: (employees?.filter((e) => e.has_pin).length ?? 2) > 1, label: 'Add staff with PINs', link: '/admin/employees', hint: 'Each person signs in to the POS with their own PIN.' },
        { done: devices === null || devices.some((d) => d.status === 'active'), label: 'Register a POS terminal', link: '/admin/devices', hint: 'Do this on the tablet or computer that will take orders.' },
      ];
      this.steps.set(steps.every((s) => s.done) ? [] : steps);
    } catch { this.steps.set([]); }
  }
}
