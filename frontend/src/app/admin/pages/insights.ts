import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import type { ChartConfiguration } from 'chart.js';
import { Evidence, ForecastReport, Insight, InsightsResponse, SalesForecast, cellText } from '../../core/analytics';
import { Api, openBlob, saveBlob } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { ChartView, ReportTablesView, SERIES, moneyTick } from '../../shared/kpi';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

type Tab = 'insights' | 'sales' | 'staffing' | 'inventory';

/** Insights and forecasts (Phase 7d): patterns and unusual results in the location's own data, each explained by its
 * figures, and forecasts of sales, staffing and stock use. Calculated in Tablyx; nothing is ever changed automatically. */
@Component({
  selector: 'app-insights',
  imports: [DatePipe, RouterLink, ChartView, ReportTablesView],
  template: `
    <div class="d-flex flex-wrap align-items-center gap-2 mb-2">
      <h1 class="h3 mb-0 me-auto">Insights &amp; forecasts</h1>
      <span class="small text-secondary">{{ ctx.location()?.name }}</span>
      @if (canExport && tab() !== 'insights') {
        <div class="btn-group btn-group-sm" role="group" aria-label="Export">
          <button class="btn btn-outline-secondary" (click)="export('csv')">CSV</button>
          <button class="btn btn-outline-secondary" (click)="export('xlsx')">Excel</button>
          <button class="btn btn-outline-secondary" (click)="export('pdf')">PDF</button>
        </div>
      }
    </div>
    <div class="alert alert-light border small py-2"><i class="bi bi-shield-check me-1"></i>
      Estimates and suggestions from this location's own sales, kitchen, staff and stock records. Nothing here changes prices, schedules, purchase orders or settings.</div>

    <ul class="nav nav-tabs mb-3 flex-nowrap overflow-auto">
      @for (t of tabs; track t.key) {
        <li class="nav-item"><button class="nav-link text-nowrap" [class.active]="tab() === t.key" (click)="go(t.key)" [attr.data-tab]="t.key">{{ t.label }}</button></li>
      }
    </ul>
    @if (busy()) { <div class="spinner-border spinner-border-sm mb-2"></div> }

    @switch (tab()) {
      @case ('insights') {
        @if (ins(); as d) {
          @if (d.summary; as s) {
            <div class="card mb-3" data-testid="daily-summary"><div class="card-body py-2">
              <div class="small text-secondary">Last business day, {{ s.business_day | date: 'EEEE MMM d' }}</div>
              <div>@for (p of s.parts; track $index) { {{ p.text }}{{ $last ? '.' : ' · ' }} }</div>
              <div class="small text-secondary">{{ s.note }}</div>
            </div></div>
          }
          @if (d.anomalies.length) {
            <h2 class="h6 text-secondary text-uppercase small">Unusual days</h2>
            <div class="list-group mb-3" data-testid="anomalies">
              @for (a of d.anomalies; track a.id) {
                <div class="list-group-item" [attr.data-anomaly]="a.subject">
                  <div class="d-flex gap-2 align-items-start">
                    <i class="bi fs-5" [class]="icon(a.severity)"></i>
                    <div class="me-auto"><div class="fw-semibold">{{ a.title }}</div><div class="small">{{ a.detail }}</div>
                      @if (a.drill) { <a class="small" [routerLink]="path(a.drill)" [queryParams]="query(a.drill)">See the report</a> }
                    </div>
                    @if (!a.acknowledged_at) { <button class="btn btn-sm btn-outline-primary text-nowrap" (click)="ack(a)">Acknowledge</button> }
                    @else { <span class="small text-success text-nowrap"><i class="bi bi-check2"></i> Acknowledged</span> }
                  </div>
                </div>
              }
            </div>
          }
          <h2 class="h6 text-secondary text-uppercase small">Patterns and suggestions</h2>
          <div class="row g-3" data-testid="insights">
            @for (i of d.insights; track $index) {
              <div class="col-12 col-lg-6">
                <div class="card h-100" [attr.data-insight]="i.kind"><div class="card-body">
                  <div class="d-flex gap-2"><i class="bi fs-5" [class]="icon(i.severity)"></i><h3 class="h6 mb-1">{{ i.title }}</h3></div>
                  <p class="small mb-2">{{ i.detail }}</p>
                  @if (list(i.evidence).length) {
                    <div class="d-flex flex-wrap gap-3 small mb-2">
                      @for (e of list(i.evidence); track e.label) { <div><span class="text-secondary">{{ e.label }}</span><br><b>{{ ev(e) }}</b></div> }
                    </div>
                  }
                  @if (i.drill) { <a class="small" [routerLink]="path(i.drill)" [queryParams]="query(i.drill)">See the data</a> }
                </div></div>
              </div>
            } @empty {
              <div class="col-12 text-secondary small"><i class="bi bi-check-circle text-success me-1"></i>Nothing stands out in the last four weeks. Patterns need a few weeks of sales to show.</div>
            }
          </div>
          <p class="small text-secondary mt-3">{{ d.method }}</p>
        }
      }
      @case ('sales') {
        @if (sales(); as s) {
          @if (s.note) { <div class="alert alert-warning small py-2" data-testid="forecast-note">{{ s.note }}</div> }
          @if (salesChart(); as cfg) {
            <div class="card mb-3"><div class="card-header py-2 d-flex flex-wrap gap-2"><strong class="me-auto">Net sales: last 4 weeks and forecast</strong>
              <span class="small text-secondary">Shaded: the range most days fall within</span></div>
              <div class="card-body"><app-chart [config]="cfg" [height]="280" label="Net sales and forecast" /></div></div>
          }
          <div class="card mb-3" data-testid="backtest"><div class="card-body py-2 small">
            <b>How good is it?</b>
            @if (s.backtest.error_percent !== null) {
              Over the last {{ s.backtest.days }} open days, each forecast from the days before it was off by {{ s.backtest.error_percent }}% on average;
              simply repeating the same day last week was off by {{ s.backtest.naive_error_percent }}%.
              @if (s.backtest.error_percent === s.backtest.naive_error_percent) { <span class="text-secondary">About the same: the weekly pattern is very regular.</span> }
              @else if (s.backtest.beats_naive) { <span class="text-success">The forecast did better.</span> }
              @else { <span class="text-warning-emphasis">The simple baseline did as well or better in this period, so treat the forecast with care.</span> }
              @if (s.accuracy.days) { Stored day-ahead forecasts were off by {{ s.accuracy.error_percent }}% over {{ s.accuracy.days }} days. }
            } @else { Not enough history to test the method yet. }
            <div class="text-secondary">{{ s.method }}. Holidays and local events are not known to the forecast: adjust for them yourself.</div>
          </div></div>
          <app-report-tables [summary]="s.summary" [tables]="s.tables" />
        }
      }
      @case ('staffing') {
        @if (staffing(); as st) {
          <div class="d-flex flex-wrap gap-1 mb-2" role="group" aria-label="Day">
            @for (r of staffDays(); track r.day) {
              <button class="btn btn-sm" [class.btn-primary]="r.day === st.day" [class.btn-outline-secondary]="r.day !== st.day" [disabled]="!r.open" (click)="pickDay(r.day)">{{ r.day | date: 'EEE d' }}</button>
            }
          </div>
          @if (staffChart(); as cfg) {
            <div class="card mb-3"><div class="card-header py-2"><strong>{{ st.day | date: 'EEEE MMM d' }}: suggested and scheduled staff by hour</strong></div>
              <div class="card-body"><app-chart [config]="cfg" [height]="240" label="Staff by hour" /></div></div>
          }
          <app-report-tables [summary]="st.summary" [tables]="st.tables" />
        }
      }
      @case ('inventory') {
        @if (stock(); as iv) {
          @if (iv.note) { <div class="alert alert-warning small py-2">{{ iv.note }}</div> }
          <app-report-tables [summary]="iv.summary" [tables]="iv.tables" />
          <a class="small" routerLink="/admin/inventory">Inventory and purchase orders</a>
        }
      }
    }`,
})
export class InsightsPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private session = inject(AdminSession);
  ctx = inject(AdminContext);
  canExport = this.session.has('analytics.export');
  tabs = [
    { key: 'insights' as Tab, label: 'Insights', ok: true },
    { key: 'sales' as Tab, label: 'Sales forecast', ok: true },
    { key: 'staffing' as Tab, label: 'Staffing', ok: this.session.has('analytics.labour') },
    { key: 'inventory' as Tab, label: 'Inventory demand', ok: this.session.has('analytics.financial') || this.session.has('inventory.manage') },
  ].filter((t) => t.ok);

  private qp = signal(this.route.snapshot.queryParamMap);
  tab = computed<Tab>(() => {
    const t = this.qp().get('tab') as Tab;
    return this.tabs.some((x) => x.key === t) ? t : 'insights';
  });
  day = signal<string | null>(null);

  ins = signal<InsightsResponse | null>(null);
  sales = signal<SalesForecast | null>(null);
  staffing = signal<ForecastReport | null>(null);
  stock = signal<ForecastReport | null>(null);
  busy = signal(false);
  private seq = 0;

  constructor() {
    this.route.queryParamMap.subscribe((m) => this.qp.set(m));
    effect(() => {
      const loc = this.ctx.location()?.id;
      const tab = this.tab();
      const day = this.day();
      if (loc) untracked(() => void this.load(tab, loc, day));
    });
  }

  go(t: Tab) { this.router.navigate([], { queryParams: { tab: t === 'insights' ? null : t }, queryParamsHandling: 'merge', replaceUrl: true }); }
  pickDay(d: string) { this.day.set(d); }

  private async load(tab: Tab, location_id: string, day: string | null) {
    const n = ++this.seq;
    this.busy.set(true);
    try {
      if (tab === 'insights') this.ins.set(await this.api.get<InsightsResponse>('/analytics/insights', { location_id }));
      else if (tab === 'sales') this.sales.set(await this.api.get<SalesForecast>('/analytics/forecast/sales', { location_id }));
      else if (tab === 'staffing') this.staffing.set(await this.api.get<ForecastReport>('/analytics/forecast/staffing', { location_id, day }));
      else this.stock.set(await this.api.get<ForecastReport>('/analytics/forecast/inventory', { location_id }));
    } catch (e) { this.toasts.error(e); } finally { if (n === this.seq) this.busy.set(false); }
  }

  async ack(a: Insight) {
    if (!a.id) return;
    try {
      await this.api.post(`/analytics/insights/${a.id}/acknowledge`);
      this.ins.update((d) => d ? { ...d, anomalies: d.anomalies.map((x) => x.id === a.id ? { ...x, acknowledged_at: new Date().toISOString() } : x) } : d);
    } catch (e) { this.toasts.error(e); }
  }

  async export(format: 'csv' | 'xlsx' | 'pdf') {
    const loc = this.ctx.location();
    if (!loc) return;
    const kind = this.tab();
    try {
      const b = await this.api.blob('/analytics/forecast/export', { location_id: loc.id, kind, format });
      const name = `forecast-${kind}.${format}`;
      if (format === 'pdf') openBlob(b, name); else saveBlob(b, name);
    } catch (e) { this.toasts.error(e); }
  }

  staffDays = computed(() => (this.staffing()?.tables.find((t) => t.key === 'staffing')?.rows ?? [])
    .map((r) => ({ day: String(r['day']), open: r['advice'] !== 'Closed' })));

  /** The last four weeks of actual net sales, then the forecast with its range as a shaded band. */
  salesChart = computed<ChartConfiguration | null>(() => {
    const s = this.sales();
    if (!s || (!s.actual.length && !s.enough_history)) return null;
    const labels = [...s.actual.map((a) => a.day), ...s.days.map((d) => d.day)];
    const pad = (n: number) => Array<number | null>(n).fill(null);
    const fc = s.days.map((d) => d.forecast_cents);
    return { type: 'line', data: { labels, datasets: [
      { label: 'Actual', data: [...s.actual.map((a) => a.net_cents), ...pad(s.days.length)], borderColor: SERIES.current, backgroundColor: SERIES.current, pointRadius: 2 },
      { label: 'High', data: [...pad(s.actual.length), ...s.days.map((d) => d.high_cents)], borderColor: 'transparent', pointRadius: 0, fill: '+1', backgroundColor: 'rgba(253,126,20,0.15)' },
      { label: 'Low', data: [...pad(s.actual.length), ...s.days.map((d) => d.low_cents)], borderColor: 'transparent', pointRadius: 0, fill: false },
      { label: 'Forecast', data: [...pad(s.actual.length), ...fc], borderColor: '#fd7e14', backgroundColor: '#fd7e14', borderDash: [5, 4], pointRadius: 2 },
    ] }, options: {
      spanGaps: false, scales: { y: { ticks: { callback: moneyTick } } },
      plugins: { legend: { labels: { filter: (i) => i.text !== 'High' && i.text !== 'Low' } },
        tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${moneyTick(Number(c.raw))}` } } } } } as ChartConfiguration;
  });

  staffChart = computed<ChartConfiguration | null>(() => {
    const rows = this.staffing()?.tables.find((t) => t.key === 'hourly')?.rows ?? [];
    if (!rows.some((r) => r['suggested_staff'] !== null || Number(r['scheduled_staff']))) return null;
    return { type: 'bar', data: { labels: rows.map((r) => String(r['hour'])), datasets: [
      { label: 'Suggested staff', data: rows.map((r) => Number(r['suggested_staff'] ?? 0)), backgroundColor: SERIES.current },
      { label: 'Scheduled staff', data: rows.map((r) => Number(r['scheduled_staff'] ?? 0)), backgroundColor: SERIES.compare },
    ] }, options: { scales: { y: { beginAtZero: true } } } };
  });

  list(e: Insight['evidence']): Evidence[] { return Array.isArray(e) ? e : []; }
  ev(e: Evidence) { return e.unit === 'points' ? `${e.value! > 0 ? '+' : ''}${e.value} pts` : cellText(e.value, e.unit) || '—'; }
  path(d: string) { return d.split('?')[0]; }
  query(d: string) { return Object.fromEntries(new URLSearchParams(d.split('?')[1] ?? '')); }
  icon(s: string) { return s === 'critical' ? 'bi-exclamation-octagon-fill text-danger' : s === 'warning' ? 'bi-exclamation-triangle-fill text-warning' : 'bi-lightbulb text-primary'; }
}
