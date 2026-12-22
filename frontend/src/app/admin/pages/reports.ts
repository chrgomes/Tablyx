import { DatePipe, DecimalPipe } from '@angular/common';
import { Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import type { ChartConfiguration } from 'chart.js';
import { CHANNELS, COMPARES, ComparisonPeriod, Dashboard, FinancialReport, KpiCard, OpsReport, PERIODS, SalesReport, SavedReport, StopRow, kpiText } from '../../core/analytics';
import { Api, openBlob, saveBlob } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { ChartView, KpiCardView, PALETTE, QUADRANT_COLOURS, ReportTablesView, SERIES, moneyTick } from '../../shared/kpi';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

type Tab = 'overview' | 'sales' | 'financial' | Ops;
type Ops = 'kitchen' | 'menu' | 'inventory' | 'foh' | 'labour' | 'locations' | 'customers';
const OPS: Record<Ops, { path: string; report: string; label: string; perm: string }> = {
  kitchen: { path: '/analytics/kitchen', report: 'kitchen', label: 'Kitchen', perm: 'analytics.view' },
  menu: { path: '/analytics/menu', report: 'menu', label: 'Menu engineering', perm: 'analytics.financial' },
  inventory: { path: '/analytics/inventory', report: 'inventory', label: 'Inventory', perm: 'analytics.financial' },
  foh: { path: '/analytics/front-of-house', report: 'front_of_house', label: 'Front of house', perm: 'analytics.view' },
  labour: { path: '/analytics/labour', report: 'labour', label: 'Labour', perm: 'analytics.labour' },
  locations: { path: '/analytics/locations', report: 'locations', label: 'Locations', perm: 'analytics.compare' },
  customers: { path: '/analytics/customers', report: 'customers', label: 'Customers', perm: 'analytics.customers' },
};
const TAB_REPORT: Record<string, string> = { overview: 'dashboard', sales: 'sales', financial: 'financial' };

/** Reports (Phase 7a): KPI cards with comparisons, sales trends, channel/category/item breakdowns and the financial
 * summary, for one location or several combined, with CSV, Excel and PDF exports of exactly what is on screen.
 * Phase 7b adds the operations reports: kitchen, menu engineering, inventory, front of house and labour. */
@Component({
  selector: 'app-reports',
  imports: [FormsModule, RouterLink, DatePipe, DecimalPipe, MoneyPipe, KpiCardView, ChartView, ReportTablesView],
  template: `
    <div class="d-flex flex-wrap align-items-center gap-2 mb-3">
      <h1 class="h3 mb-0 me-auto">Reports</h1>
      @if (saved().length) {
        <select class="form-select form-select-sm w-auto" aria-label="Saved views" data-testid="saved-views" (change)="openSaved($any($event.target).value); $any($event.target).value = ''">
          <option value="">Saved views…</option>
          @for (v of saved(); track v.id) { <option [value]="v.id">{{ v.name }}{{ v.mine ? '' : ' (' + v.owner + ')' }}</option> }
        </select>
      }
      <button class="btn btn-sm btn-outline-primary" (click)="saving.set(!saving())" data-testid="save-view"><i class="bi bi-bookmark-plus me-1"></i>Save view</button>
      @if (canExport) {
        <div class="btn-group btn-group-sm" role="group" aria-label="Export">
          <button class="btn btn-outline-secondary" (click)="export('csv')" [disabled]="busy()"><i class="bi bi-filetype-csv me-1"></i>CSV</button>
          <button class="btn btn-outline-secondary" (click)="export('xlsx')" [disabled]="busy()"><i class="bi bi-file-earmark-spreadsheet me-1"></i>Excel</button>
          <button class="btn btn-outline-secondary" (click)="export('pdf')" [disabled]="busy()"><i class="bi bi-file-earmark-pdf me-1"></i>PDF</button>
        </div>
      }
    </div>

    @if (saving()) {
      <div class="card mb-3 border-primary"><div class="card-body py-2">
        <form class="row g-2 align-items-end" (ngSubmit)="saveView()">
          <div class="col-md-4"><label class="form-label small mb-0" for="sv-name">Name this view</label>
            <input id="sv-name" class="form-control form-control-sm" name="name" [(ngModel)]="viewName" required maxlength="120" placeholder="e.g. Weekly sales, King Street"></div>
          <div class="col-auto form-check ms-2 mb-1"><input id="sv-shared" type="checkbox" class="form-check-input" name="shared" [(ngModel)]="viewShared">
            <label class="form-check-label small" for="sv-shared">Share with colleagues who can open it</label></div>
          <div class="col-auto"><button class="btn btn-sm btn-primary" [disabled]="!viewName.trim()">Save</button>
            <button type="button" class="btn btn-sm btn-link" (click)="saving.set(false)">Cancel</button></div>
          <div class="col-12 small text-secondary">Saved with this tab and filters; the period moves with the calendar. Schedule it by email under <a routerLink="/admin/analytics-settings" [queryParams]="{ tab: 'schedules' }">Analytics settings</a>.</div>
        </form>
      </div></div>
    }

    <div class="card mb-3"><div class="card-body py-2">
      <div class="row g-2 align-items-end">
        <div class="col-6 col-md-auto">
          <label class="form-label small mb-0" for="r-period">Period</label>
          <select id="r-period" class="form-select form-select-sm" [ngModel]="preset()" (ngModelChange)="set('preset', $event)">
            @for (p of periods; track p.value) { <option [value]="p.value">{{ p.label }}</option> }
          </select>
        </div>
        @if (preset() === 'custom') {
          <div class="col-6 col-md-auto"><label class="form-label small mb-0" for="r-start">From</label>
            <input id="r-start" type="date" class="form-control form-control-sm" [ngModel]="start()" (ngModelChange)="set('start', $event)"></div>
          <div class="col-6 col-md-auto"><label class="form-label small mb-0" for="r-end">To</label>
            <input id="r-end" type="date" class="form-control form-control-sm" [ngModel]="end()" (ngModelChange)="set('end', $event)"></div>
        }
        <div class="col-6 col-md-auto">
          <label class="form-label small mb-0" for="r-compare">Compare with</label>
          <select id="r-compare" class="form-select form-select-sm" [ngModel]="compare()" (ngModelChange)="set('compare', $event)">
            @for (c of compares; track c.value) { <option [value]="c.value">{{ c.label }}</option> }
            @if (periodsSaved().length) {
              <optgroup label="Saved periods">
                @for (p of periodsSaved(); track p.id) { <option [value]="'saved:' + p.id">{{ p.name }}</option> }
              </optgroup>
            }
          </select>
        </div>
        @if (compare() === 'custom') {
          <div class="col-6 col-md-auto"><label class="form-label small mb-0" for="r-cstart">Compare from</label>
            <input id="r-cstart" type="date" class="form-control form-control-sm" [ngModel]="cStart()" (ngModelChange)="set('cStart', $event)"></div>
          <div class="col-6 col-md-auto"><label class="form-label small mb-0" for="r-cend">Compare to</label>
            <input id="r-cend" type="date" class="form-control form-control-sm" [ngModel]="cEnd()" (ngModelChange)="set('cEnd', $event)"></div>
        }
        @if (canCompare && ctx.locations().length > 1 && tab() !== 'locations') {
          <div class="col-6 col-md-auto">
            <label class="form-label small mb-0" for="r-loc">Locations</label>
            <select id="r-loc" class="form-select form-select-sm" [ngModel]="scope()" (ngModelChange)="set('scope', $event)">
              <option value="current">{{ ctx.location()?.name }}</option>
              <option value="all">All locations combined</option>
            </select>
          </div>
        }
        <div class="col-12 col-md">
          <div class="small mb-1">Channels</div>
          <div class="d-flex flex-wrap gap-1">
            @for (c of channelOptions; track c.value) {
              <input type="checkbox" class="btn-check" [id]="'ch-' + c.value" [checked]="channels().includes(c.value)" (change)="toggleChannel(c.value)">
              <label class="btn btn-sm btn-outline-secondary py-0" [for]="'ch-' + c.value">{{ c.label }}</label>
            }
          </div>
        </div>
      </div>
    </div></div>

    <ul class="nav nav-tabs mb-3">
      <li class="nav-item"><button class="nav-link" [class.active]="tab() === 'overview'" (click)="set('tab', 'overview')">Overview</button></li>
      <li class="nav-item"><button class="nav-link" [class.active]="tab() === 'sales'" (click)="set('tab', 'sales')">Sales</button></li>
      @if (canFinancial) { <li class="nav-item"><button class="nav-link" [class.active]="tab() === 'financial'" (click)="set('tab', 'financial')">Financial</button></li> }
      @for (o of opsTabs; track o.key) {
        <li class="nav-item"><button class="nav-link" [class.active]="tab() === o.key" (click)="set('tab', o.key)" [attr.data-tab]="o.key">{{ o.label }}</button></li>
      }
    </ul>

    @if (error()) { <div class="alert alert-warning">{{ error() }}</div> }
    @if (meta(); as m) {
      <div class="small text-secondary mb-2" data-testid="report-meta">
        {{ m.locations.length > 1 ? m.locations.length + ' locations combined' : m.locations[0]?.name }} ·
        Business days {{ m.period.start | date: 'MMM d, y' }} to {{ m.period.end | date: 'MMM d, y' }}
        @if (m.period.partial) { <span class="badge text-bg-info">day in progress</span> }
        @if (m.comparison; as c) { · compared with {{ c.start | date: 'MMM d, y' }} to {{ c.end | date: 'MMM d, y' }}{{ m.period.partial ? ' at the same time of day' : '' }} }
        @if (busy()) { <span class="spinner-border spinner-border-sm ms-2"></span> }
      </div>
    }

    @switch (tab()) {
      @case ('overview') {
        @if (dash(); as d) {
          <div class="row g-3 mb-3">
            @for (c of d.cards; track c.key) { <div class="col-6 col-md-4 col-xl-3 col-xxl-2"><app-kpi-card [card]="c" /></div> }
          </div>
          <div class="row g-3 mb-3">
            <div class="col-xl-8"><div class="card h-100"><div class="card-header fw-semibold">Net sales by business day</div>
              <div class="card-body"><app-chart [config]="dailyChart()" label="Net sales by business day" /></div></div></div>
            <div class="col-xl-4"><div class="card h-100"><div class="card-header fw-semibold">Sales by channel</div>
              <div class="card-body"><app-chart [config]="shareChart('channel')" [height]="240" label="Net sales by channel" /></div></div></div>
          </div>
          <div class="row g-3 mb-3">
            <div class="col-xl-8"><div class="card h-100"><div class="card-header fw-semibold">Average net sales by hour <span class="small text-secondary fw-normal">per open day</span></div>
              <div class="card-body"><app-chart [config]="hourChart()" label="Average net sales by hour" /></div></div></div>
            <div class="col-xl-4"><div class="card h-100"><div class="card-header fw-semibold">Food, beverage and alcohol</div>
              <div class="card-body"><app-chart [config]="shareChart('class')" [height]="240" label="Net sales by sales class" /></div></div></div>
          </div>
          <div class="row g-3">
            <div class="col-lg-6">
              <div class="card h-100"><div class="card-header fw-semibold">Top items</div>
                <div class="table-responsive"><table class="table table-sm mb-0 small">
                  <thead><tr><th>Item</th><th class="text-end">Qty</th><th class="text-end">Net sales</th><th class="text-end">Share</th></tr></thead>
                  <tbody>@for (p of d.top_products; track p.name) {
                    <tr><td>{{ p.name }} <span class="text-secondary">· {{ p.category }}</span></td><td class="text-end">{{ p.quantity }}</td>
                      <td class="text-end">{{ p.net_cents | money }}</td><td class="text-end">{{ p.share_percent | number: '1.1-1' }}%</td></tr>
                  } @empty { <tr><td colspan="4" class="text-secondary">No sales in this period.</td></tr> }</tbody>
                </table></div></div>
            </div>
            <div class="col-lg-6">
              <div class="card h-100"><div class="card-header fw-semibold">{{ d.by_location ? 'By location' : 'Payment methods' }}</div>
                <div class="table-responsive"><table class="table table-sm mb-0 small">
                  @if (d.by_location) {
                    <thead><tr><th>Location</th><th class="text-end">Orders</th><th class="text-end">Net sales</th></tr></thead>
                    <tbody>@for (l of d.by_location; track l.location_id) {
                      <tr><td>{{ l.name }}</td><td class="text-end">{{ l.orders }}</td><td class="text-end">{{ l.net_cents | money }}</td></tr> }</tbody>
                  } @else {
                    <thead><tr><th>Method</th><th class="text-end">Payments</th><th class="text-end">Amount</th><th class="text-end">Tips</th></tr></thead>
                    <tbody>@for (p of d.payments; track p.method) {
                      <tr><td>{{ p.label }}</td><td class="text-end">{{ p.count }}</td><td class="text-end">{{ p.amount_cents | money }}</td><td class="text-end">{{ p.tips_cents | money }}</td></tr>
                    } @empty { <tr><td colspan="4" class="text-secondary">No payments in this period.</td></tr> }</tbody>
                  }
                </table></div></div>
            </div>
          </div>
        }
      }
      @case ('sales') {
        @if (sales(); as s) {
          <div class="card mb-3"><div class="card-header fw-semibold">Sales summary</div>
            <div class="table-responsive"><table class="table table-sm mb-0 small">
              <thead><tr><th>Figure</th><th class="text-end">Value</th>@if (s.comparison) { <th class="text-end">Previous</th><th class="text-end">Change</th> }<th>Note</th></tr></thead>
              <tbody>@for (k of s.totals; track k.key) {
                <tr [attr.data-kpi]="k.key"><td [title]="k.explanation">{{ k.label }}</td><td class="text-end fw-semibold">{{ text(k) }}</td>
                  @if (s.comparison) { <td class="text-end">{{ text(k, true) }}</td>
                    <td class="text-end" [class.text-success]="k.status === 'good'" [class.text-danger]="k.status === 'bad'">{{ k.change_percent === null ? (k.previous === 0 && k.value ? 'new' : '—') : (k.change_percent > 0 ? '+' : '') + k.change_percent + '%' }}</td> }
                  <td class="text-secondary">{{ k.note }}</td></tr>
              }</tbody>
            </table></div></div>
          <div class="row g-3 mb-3">
            <div class="col-lg-6"><div class="card h-100"><div class="card-header fw-semibold">By category</div>
              <div class="table-responsive"><table class="table table-sm mb-0 small">
                <thead><tr><th>Category</th><th class="text-end">Qty</th><th class="text-end">Gross</th><th class="text-end">Net</th><th class="text-end">Share</th></tr></thead>
                <tbody>@for (c of s.categories; track c.name) {
                  <tr><td>{{ c.name }}</td><td class="text-end">{{ c.quantity }}</td><td class="text-end">{{ c.gross_cents | money }}</td>
                    <td class="text-end">{{ c.net_cents | money }}</td><td class="text-end">{{ c.share_percent | number: '1.1-1' }}%</td></tr>
                } @empty { <tr><td colspan="5" class="text-secondary">No sales in this period.</td></tr> }</tbody>
              </table></div></div></div>
            <div class="col-lg-6"><div class="card h-100"><div class="card-header fw-semibold">By channel</div>
              <div class="table-responsive"><table class="table table-sm mb-0 small">
                <thead><tr><th>Channel</th><th class="text-end">Orders</th><th class="text-end">Net</th><th class="text-end">Share</th>@if (s.comparison) { <th class="text-end">Previous</th> }</tr></thead>
                <tbody>@for (c of s.channels; track c.channel) {
                  <tr><td>{{ c.label }}</td><td class="text-end">{{ c.orders }}</td><td class="text-end">{{ c.net_cents | money }}</td>
                    <td class="text-end">{{ c.share_percent | number: '1.1-1' }}%</td>@if (s.comparison) { <td class="text-end">{{ (c.compare_net_cents ?? 0) | money }}</td> }</tr>
                }</tbody>
              </table></div></div></div>
          </div>
          @if (s.by_stop) {
            <div class="card mb-3" data-test="by-stop"><div class="card-header fw-semibold"><i class="bi bi-truck me-1"></i>By stop</div>
              <div class="table-responsive"><table class="table table-sm mb-0 small">
                <thead><tr><th>Stop</th><th>When</th><th class="text-end">Orders</th><th class="text-end">Net sales</th><th class="text-end">Tips</th><th class="text-end">Average</th>
                  @if (stopLabour(s.by_stop)) { <th class="text-end">Labour</th><th class="text-end">Labour %</th> }<th>Top items</th></tr></thead>
                <tbody>@for (r of s.by_stop; track r.stop_id) {
                  <tr><td class="fw-semibold">{{ r.place_name }}@if (r.address) { <div class="fw-normal text-secondary">{{ r.address }}</div> }</td>
                    <td class="text-nowrap">@if (r.starts_at) { {{ r.starts_at | date: 'EEE MMM d, h:mm a' }}–{{ r.ends_at | date: 'h:mm a' }} } @else { — }</td>
                    <td class="text-end">{{ r.orders }}</td><td class="text-end">{{ r.net_cents | money }}</td><td class="text-end">{{ r.tips_cents | money }}</td>
                    <td class="text-end">{{ r.average_cents === null ? '—' : (r.average_cents | money) }}</td>
                    @if (stopLabour(s.by_stop)) {
                      <td class="text-end text-nowrap" [attr.data-test]="'stop-labour-' + r.place_name">{{ (r.labour_cents ?? 0) | money }}<div class="text-secondary">{{ (r.labour_hours ?? 0).toFixed(1) }} h</div></td>
                      <td class="text-end">{{ r.labour_percent === null || r.labour_percent === undefined ? '—' : r.labour_percent + '%' }}</td>
                    }
                    <td>@for (i of r.top_items; track i.name; let last = $last) { {{ i.quantity }} {{ i.name }}@if (!last) {, } }</td></tr>
                } @empty { <tr><td [attr.colspan]="stopLabour(s.by_stop) ? 9 : 7" class="text-secondary">No sales in this period.</td></tr> }</tbody>
                @if (s.by_stop.length) {
                  <tfoot><tr class="fw-semibold"><td colspan="2">Total</td><td class="text-end">{{ stopSum(s.by_stop, 'orders') }}</td>
                    <td class="text-end">{{ stopSum(s.by_stop, 'net_cents') | money }}</td><td class="text-end">{{ stopSum(s.by_stop, 'tips_cents') | money }}</td><td></td>
                    @if (stopLabour(s.by_stop)) { <td class="text-end">{{ stopSum(s.by_stop, 'labour_cents') | money }}</td><td></td> }<td></td></tr></tfoot>
                }
              </table></div></div>
          }
          @if (s.employees) {
            <div class="card mb-3"><div class="card-header fw-semibold">By server</div>
              <div class="table-responsive"><table class="table table-sm mb-0 small">
                <thead><tr><th>Server</th><th class="text-end">Orders</th><th class="text-end">Net sales</th><th class="text-end">Average</th></tr></thead>
                <tbody>@for (e of s.employees; track e.employee_id) {
                  <tr><td>{{ e.name }}</td><td class="text-end">{{ e.orders }}</td><td class="text-end">{{ e.net_cents | money }}</td><td class="text-end">{{ e.average_cents === null ? '—' : (e.average_cents | money) }}</td></tr>
                } @empty { <tr><td colspan="4" class="text-secondary">No sales in this period.</td></tr> }</tbody>
              </table></div></div>
          }
          <div class="card"><div class="card-header fw-semibold">All items</div>
            <div class="table-responsive"><table class="table table-sm table-hover mb-0 small">
              <thead><tr><th>Item</th><th>Category</th><th>Class</th><th class="text-end">Qty</th><th class="text-end">Gross</th><th class="text-end">Net</th><th class="text-end">Share</th></tr></thead>
              <tbody>@for (p of s.products; track p.name) {
                <tr><td>{{ p.name }}</td><td>{{ p.category }}</td><td class="text-capitalize">{{ p.sales_class }}</td><td class="text-end">{{ p.quantity }}</td>
                  <td class="text-end">{{ p.gross_cents | money }}</td><td class="text-end">{{ p.net_cents | money }}</td><td class="text-end">{{ p.share_percent | number: '1.1-1' }}%</td></tr>
              } @empty { <tr><td colspan="7" class="text-secondary">No sales in this period.</td></tr> }</tbody>
            </table></div></div>
        }
      }
      @case ('financial') {
        @if (fin(); as f) {
          @for (n of f.notes; track $index) { <div class="alert alert-light border small"><i class="bi bi-info-circle me-1"></i>{{ n }}</div> }
          <div class="row g-3 mb-3">
            @for (c of f.totals; track c.key) { <div class="col-6 col-md-4 col-xl-3"><app-kpi-card [card]="c" /></div> }
          </div>
          @if (f.labour_by_department?.length) {
            <div class="card"><div class="card-header fw-semibold">Labour by department</div>
              <table class="table table-sm mb-0 small">
                <thead><tr><th>Department</th><th class="text-end">Hours</th><th class="text-end">Cost</th></tr></thead>
                <tbody>@for (d of f.labour_by_department; track d.department) {
                  <tr><td>{{ d.label }}</td><td class="text-end">{{ d.hours | number: '1.1-1' }}</td><td class="text-end">{{ d.cost_cents | money }}</td></tr> }</tbody>
              </table></div>
          }
        }
      }
      @default {
        @if (ops(); as o) {
          <div class="row g-2 mb-3">
            @for (c of o.totals; track c.key) { <div class="col-6 col-md-4 col-xl-3 col-xxl-2"><app-kpi-card [card]="c" /></div> }
          </div>
          @if (opsChart(); as ch) {
            <div class="card mb-3"><div class="card-header py-2"><strong>{{ ch.title }}</strong></div>
              <div class="card-body"><app-chart [config]="ch.config" [height]="ch.height" [label]="ch.title" /></div></div>
          }
          @if (o.note) { <div class="alert alert-light border small" data-testid="report-note"><i class="bi bi-info-circle me-1"></i>{{ o.note }}</div> }
          <app-report-tables [summary]="o.summary" [tables]="o.tables" />
        }
      }
    }`,
})
export class ReportsPage {
  stopSum(rows: StopRow[], key: 'orders' | 'net_cents' | 'tips_cents' | 'labour_cents') { return rows.reduce((a, r) => a + (r[key] ?? 0), 0); }
  stopLabour(rows: StopRow[]) { return rows.some((r) => r.labour_cents !== null && r.labour_cents !== undefined); }
  private api = inject(Api).admin;
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private toasts = inject(Toasts);
  private session = inject(AdminSession);
  ctx = inject(AdminContext);
  periods = PERIODS;
  compares = COMPARES;
  channelOptions = CHANNELS;
  canCompare = this.session.has('analytics.compare');
  canFinancial = this.session.has('analytics.financial');
  canExport = this.session.has('analytics.export');
  opsTabs = (Object.keys(OPS) as Ops[]).filter((k) => this.session.has(OPS[k].perm)).map((k) => ({ key: k, label: OPS[k].label }));

  // filters live in the URL so a report can be bookmarked or shared with a colleague
  private qp = signal(this.route.snapshot.queryParamMap);
  preset = computed(() => this.qp().get('period') ?? 'last_7_days');
  start = computed(() => this.qp().get('start') ?? '');
  end = computed(() => this.qp().get('end') ?? '');
  compare = computed(() => this.qp().get('compare') ?? 'previous');
  cStart = computed(() => this.qp().get('compare_start') ?? '');
  cEnd = computed(() => this.qp().get('compare_end') ?? '');
  scope = computed(() => this.qp().get('scope') ?? 'current');
  channels = computed(() => this.qp().getAll('channel'));
  tab = computed<Tab>(() => {
    const t = (this.qp().get('tab') ?? 'overview') as Tab;
    if (t === 'financial' && !this.canFinancial) return 'overview';
    if (t in OPS && !this.opsTabs.some((o) => o.key === t)) return 'overview';
    return t;
  });

  dash = signal<Dashboard | null>(null);
  sales = signal<SalesReport | null>(null);
  fin = signal<FinancialReport | null>(null);
  opsData = signal<Partial<Record<Ops, OpsReport>>>({});
  ops = computed(() => this.opsData()[this.tab() as Ops] ?? null);
  busy = signal(false);
  error = signal<string | null>(null);
  meta = computed(() => {
    const t = this.tab();
    return t === 'overview' ? this.dash() : t === 'sales' ? this.sales() : t === 'financial' ? this.fin() : this.ops();
  });
  private seq = 0;
  saved = signal<SavedReport[]>([]);
  periodsSaved = signal<ComparisonPeriod[]>([]);
  saving = signal(false);
  viewName = '';
  viewShared = false;

  constructor() {
    this.route.queryParamMap.subscribe((m) => this.qp.set(m));
    void this.loadSaved();
    this.api.get<ComparisonPeriod[]>('/analytics/comparison-periods').then((p) => this.periodsSaved.set(p)).catch(() => undefined);
    effect(() => {
      const params = this.params();
      const tab = this.tab();
      if (!params) return;
      untracked(() => void this.load(tab, params));
    });
  }

  private static readonly KEYS: Record<string, string> = {
    preset: 'period', start: 'start', end: 'end', compare: 'compare', cStart: 'compare_start', cEnd: 'compare_end', scope: 'scope', tab: 'tab',
  };

  set(field: string, value: string) {
    if (field === 'compare' && value.startsWith('saved:')) {  // a saved comparison period fills the custom dates
      const p = this.periodsSaved().find((x) => x.id === value.slice(6));
      if (p) this.router.navigate([], { queryParams: { compare: 'custom', compare_start: p.start_day, compare_end: p.end_day }, queryParamsHandling: 'merge', replaceUrl: true });
      return;
    }
    this.router.navigate([], { queryParams: { [ReportsPage.KEYS[field]]: value || null }, queryParamsHandling: 'merge', replaceUrl: true });
  }

  toggleChannel(ch: string) {
    const cur = this.channels();
    const next = cur.includes(ch) ? cur.filter((c) => c !== ch) : [...cur, ch];
    this.router.navigate([], { queryParams: { channel: next.length ? next : null }, queryParamsHandling: 'merge', replaceUrl: true });
  }

  /** The API query, or null while a custom range is incomplete. */
  params = computed(() => {
    const loc = this.ctx.location();
    if (!loc) return null;
    if (this.preset() === 'custom' && (!this.start() || !this.end())) return null;
    if (this.compare() === 'custom' && (!this.cStart() || !this.cEnd())) return null;
    return {
      location_id: (this.scope() === 'all' || this.tab() === 'locations') && this.canCompare ? [] : [loc.id],
      period: this.preset(), start: this.preset() === 'custom' ? this.start() : null, end: this.preset() === 'custom' ? this.end() : null,
      compare: this.compare(), compare_start: this.compare() === 'custom' ? this.cStart() : null,
      compare_end: this.compare() === 'custom' ? this.cEnd() : null, channel: this.channels(),
    } as Record<string, string | string[] | null>;
  });

  private async load(tab: Tab, params: Record<string, string | string[] | null>) {
    const n = ++this.seq;
    this.busy.set(true);
    try {
      const path = tab in OPS ? OPS[tab as Ops].path
        : { overview: '/analytics/dashboard', sales: '/analytics/sales', financial: '/analytics/financial' }[tab as 'overview'];
      const data = await this.api.get<Dashboard & SalesReport & FinancialReport & OpsReport>(path, params);
      if (n !== this.seq) return;
      this.error.set(null);
      if (tab === 'overview') this.dash.set(data); else if (tab === 'sales') this.sales.set(data);
      else if (tab === 'financial') this.fin.set(data); else this.opsData.update((d) => ({ ...d, [tab]: data }));
    } catch (e) {
      if (n === this.seq) this.error.set((e as { message?: string }).message ?? 'Could not load the report');
    } finally { if (n === this.seq) this.busy.set(false); }
  }

  async export(format: 'csv' | 'xlsx' | 'pdf') {
    const params = this.params();
    if (!params) return;
    const t = this.tab();
    const report = t in OPS ? OPS[t as Ops].report : TAB_REPORT[t];
    this.busy.set(true);
    try {
      const b = await this.api.blob('/analytics/export', { ...params, report, format });
      const name = `${report}-${this.meta()?.period.start ?? ''}-${this.meta()?.period.end ?? ''}.${format}`;
      if (format === 'pdf') openBlob(b, name); else saveBlob(b, name);
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  private async loadSaved() {
    try { this.saved.set(await this.api.get<SavedReport[]>('/analytics/saved-reports')); } catch { /* optional */ }
  }

  /** Save the current tab and filters as a named view (Phase 7c). */
  async saveView() {
    const p = this.params();
    if (!p) return;
    const t = this.tab();
    const query = {
      location_ids: p['location_id'] as string[], preset: this.preset(), start: p['start'], end: p['end'],
      compare: this.compare() === 'custom' ? 'previous' : this.compare(), channels: this.channels(),
    };
    try {
      await this.api.post('/analytics/saved-reports', { name: this.viewName.trim(), report: t in OPS ? OPS[t as Ops].report : TAB_REPORT[t], query, shared: this.viewShared });
      this.toasts.success('View saved');
      this.saving.set(false);
      this.viewName = '';
      await this.loadSaved();
    } catch (e) { this.toasts.error(e); }
  }

  openSaved(id: string) {
    const v = this.saved().find((x) => x.id === id);
    if (!v) return;
    const tab = Object.entries(TAB_REPORT).find(([, r]) => r === v.report)?.[0]
      ?? (Object.keys(OPS) as Ops[]).find((k) => OPS[k].report === v.report) ?? 'overview';
    const q = v.query;
    const loc = q.location_ids.length === 1 ? q.location_ids[0] : null;
    if (loc && loc !== this.ctx.location()?.id) this.ctx.selectLocation(loc);
    this.router.navigate([], { replaceUrl: true, queryParams: {
      tab, period: q.preset, start: q.start || null, end: q.end || null, compare: q.compare,
      scope: q.location_ids.length === 1 ? null : 'all', channel: q.channels.length ? q.channels : null } });
  }

  text(k: KpiCard, previous = false) { return kpiText(previous ? k.previous : k.value, k.unit); }

  dailyChart = computed<ChartConfiguration>(() => {
    const d = this.dash();
    const rows = d?.daily ?? [];
    const cmp = !!d?.comparison;
    const fmt = (s: string) => new Date(s + 'T12:00:00').toLocaleDateString('en-CA', { month: 'short', day: 'numeric', weekday: rows.length <= 14 ? 'short' : undefined });
    return {
      type: rows.length > 45 ? 'line' : 'bar',
      data: {
        labels: rows.map((r) => fmt(r.day)),
        datasets: [
          { label: 'This period', data: rows.map((r) => r.net_cents), backgroundColor: SERIES.current, borderColor: SERIES.current },
          ...(cmp ? [{ label: 'Comparison', data: rows.map((r) => r.compare_net_cents ?? null), backgroundColor: SERIES.compare, borderColor: SERIES.compare }] : []),
        ],
      },
      options: { scales: { y: { ticks: { callback: moneyTick } } },
        plugins: { tooltip: { callbacks: {
          title: (items) => {
            const r = rows[items[0].dataIndex];
            return items[0].datasetIndex === 1 && r.compare_day ? fmt(r.compare_day) : fmt(r.day);
          },
          label: (c) => `${c.dataset.label}: ${moneyTick(c.parsed.y ?? 0)}` } } } },
    } as ChartConfiguration;
  });

  hourChart = computed<ChartConfiguration>(() => {
    const rows = this.dash()?.hourly ?? [];
    const used = rows.filter((r) => r.net_cents);
    const from = Math.min(...(used.length ? used.map((r) => r.hour) : [11]), 11);
    const to = Math.max(...(used.length ? used.map((r) => r.hour) : [22]), 22);
    const span = rows.filter((r) => r.hour >= from && r.hour <= to);
    return {
      type: 'bar',
      data: { labels: span.map((r) => `${((r.hour + 11) % 12) + 1}${r.hour < 12 ? 'a' : 'p'}`),
        datasets: [{ label: 'Average net sales', data: span.map((r) => r.net_cents), backgroundColor: SERIES.current }] },
      options: { scales: { y: { ticks: { callback: moneyTick } } }, plugins: { legend: { display: false },
        tooltip: { callbacks: { label: (c) => moneyTick(c.parsed.y ?? 0) } } } },
    };
  });

  shareChart(kind: 'channel' | 'class'): ChartConfiguration {
    const d = this.dash();
    const rows = kind === 'channel'
      ? (d?.channels ?? []).filter((r) => r.net_cents).map((r) => ({ label: r.label, v: r.net_cents }))
      : (d?.sales_classes ?? []).filter((r) => r.net_cents).map((r) => ({ label: r.label, v: r.net_cents }));
    return {
      type: 'doughnut',
      data: { labels: rows.length ? rows.map((r) => r.label) : ['No sales'],
        datasets: [{ data: rows.length ? rows.map((r) => r.v) : [1], backgroundColor: rows.length ? PALETTE : ['#e9ecef'] }] },
      options: { plugins: { legend: { position: 'bottom' }, tooltip: { enabled: rows.length > 0,
        callbacks: { label: (c) => `${c.label}: ${moneyTick(c.parsed as unknown as number)}` } } } },
    };
  }

  /** One chart per operations report: kitchen times by station, the menu engineering map, scheduled vs actual hours. */
  opsChart = computed<{ title: string; config: ChartConfiguration; height: number } | null>(() => {
    const o = this.ops();
    if (!o) return null;
    const table = (k: string) => o.tables.find((t) => t.key === k)?.rows ?? [];
    const num = (v: unknown) => (typeof v === 'number' ? v : 0);
    switch (this.tab()) {
      case 'kitchen': {
        const rows = table('stations');
        if (!rows.length) return null;
        return { title: 'Ticket times by station (minutes)', height: 220, config: { type: 'bar',
          data: { labels: rows.map((r) => String(r['station'])), datasets: [
            { label: 'Average', data: rows.map((r) => num(r['average_minutes'])), backgroundColor: SERIES.current },
            { label: '9 in 10 within', data: rows.map((r) => num(r['p90_minutes'])), backgroundColor: SERIES.compare }] } } };
      }
      case 'menu': {
        const rows = table('engineering');
        if (!rows.length) return null;
        const quads = ['Star', 'Plowhorse', 'Puzzle', 'Dog'];
        return { title: 'Menu engineering: popularity (mix % of its category) against margin per item', height: 320, config: { type: 'scatter',
          data: { datasets: quads.map((q) => ({ label: q, backgroundColor: QUADRANT_COLOURS[q], pointRadius: 6,
            data: rows.filter((r) => r['quadrant'] === q).map((r) => ({ x: num(r['mix_percent']), y: num(r['unit_margin_cents']), item: r['item'] })) })) },
          options: { scales: { x: { title: { display: true, text: 'Mix % of category' }, min: 0, max: 100 },
            y: { title: { display: true, text: 'Margin per item' }, ticks: { callback: moneyTick } } },
            plugins: { tooltip: { callbacks: { label: (c) => {
              const p = c.raw as { x: number; y: number; item: string };
              return `${p.item}: ${p.x}% of category, ${moneyTick(p.y)} margin`;
            } } } } } } as ChartConfiguration };
      }
      case 'labour': {
        const rows = table('employees').filter((r) => num(r['scheduled_hours']) || num(r['actual_hours']));
        if (!rows.length) return null;
        return { title: 'Scheduled and actual hours', height: Math.max(180, rows.length * 28), config: { type: 'bar',
          data: { labels: rows.map((r) => String(r['employee'])), datasets: [
            { label: 'Scheduled', data: rows.map((r) => num(r['scheduled_hours'])), backgroundColor: SERIES.compare },
            { label: 'Actual', data: rows.map((r) => num(r['actual_hours'])), backgroundColor: SERIES.current }] },
          options: { indexAxis: 'y' } } };
      }
      case 'customers': {
        const rows = table('weeks');
        if (!rows.length) return null;
        return { title: 'New and returning customers by week', height: 220, config: { type: 'bar',
          data: { labels: rows.map((r) => String(r['week'])), datasets: [
            { label: 'New', data: rows.map((r) => num(r['new'])), backgroundColor: SERIES.current },
            { label: 'Returning', data: rows.map((r) => num(r['returning'])), backgroundColor: PALETTE[1] }] },
          options: { scales: { x: { stacked: true }, y: { stacked: true, ticks: { precision: 0 } } } } } };
      }
      default: return null;
    }
  });
}
