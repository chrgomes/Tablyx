import { DatePipe } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import {
  AlertRule, ComparisonPeriod, KpiDefinition, KpiTarget, KpiUnit, MarketingSpend, Person, REPORT_NAMES, SavedReport, Schedule,
  TargetChange, WEEKDAYS, kpiText,
} from '../../core/analytics';
import { Api } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

type Tab = 'targets' | 'alerts' | 'schedules' | 'kpis' | 'mine' | 'marketing' | 'periods';

/** Amounts are typed in dollars and stored in cents; everything else as typed. */
const toInput = (v: number | null, unit: KpiUnit) => (v === null ? '' : unit === 'cents' ? String(v / 100) : String(v));
const fromInput = (s: string | number, unit: KpiUnit) => (unit === 'cents' ? Math.round(Number(s) * 100) : Number(s));

/** Analytics settings (Phase 7c): KPI targets with their change history, alert rules, scheduled report emails,
 * the business's KPI names, visibility and order, the user's own dashboard cards, marketing spend and saved
 * comparison periods. Changes that affect everyone need analytics.manage; the rest are each user's own. */
@Component({
  selector: 'app-analytics-settings',
  imports: [FormsModule, DatePipe, RouterLink],
  template: `
    <h1 class="h3 mb-3">Analytics settings</h1>
    <ul class="nav nav-tabs mb-3">
      @for (t of tabs; track t.key) {
        <li class="nav-item"><button class="nav-link" [class.active]="tab() === t.key" (click)="go(t.key)" [attr.data-tab]="t.key">{{ t.label }}</button></li>
      }
    </ul>

    @switch (tab()) {
      @case ('targets') {
        <p class="small text-secondary">Targets appear on KPI cards as met or missed. Amounts and counts (net sales, transactions, waste…) are
          <strong>per open business day</strong> and scale with the period; rates, averages and times apply as they are. A location's own
          target wins over the one for all locations.</p>
        @if (canManage) {
          <form class="row g-2 align-items-end mb-3" (ngSubmit)="saveTarget()" data-testid="target-form">
            <div class="col-md-4"><label class="form-label small mb-0" for="t-kpi">KPI</label>
              <select id="t-kpi" class="form-select form-select-sm" name="kpi" [(ngModel)]="tKey" required>
                <option value="" disabled>Choose…</option>
                @for (k of trackedKpis(); track k.key) { @if (k.better) { <option [value]="k.key">{{ k.label }}</option> } }
              </select></div>
            <div class="col-md-3"><label class="form-label small mb-0" for="t-loc">Applies to</label>
              <select id="t-loc" class="form-select form-select-sm" name="loc" [(ngModel)]="tLoc">
                @if (session.allLocations()) { <option value="">All locations</option> }
                @for (l of ctx.locations(); track l.id) { <option [value]="l.id">{{ l.name }}</option> }
              </select></div>
            <div class="col-md-3"><label class="form-label small mb-0" for="t-val">Target {{ unitHint(kpi(tKey)) }}</label>
              <input id="t-val" type="number" step="any" class="form-control form-control-sm" name="val" [(ngModel)]="tVal" required></div>
            <div class="col-auto"><button class="btn btn-sm btn-primary" [disabled]="!tKey || tVal === ''">Set target</button></div>
          </form>
        }
        <table class="table table-sm small" data-testid="targets">
          <thead><tr><th>KPI</th><th>Applies to</th><th class="text-end">Target</th><th>Changed</th><th></th></tr></thead>
          <tbody>@for (t of targets(); track t.id) {
            <tr><td>{{ label(t.kpi_key) }}</td><td>{{ locName(t.location_id) }}</td>
              <td class="text-end">{{ fmt(t.value, t.unit) }}{{ t.per_day ? ' a day' : '' }}</td>
              <td class="text-secondary">{{ t.updated_at | date: 'MMM d, y' }}{{ t.updated_by ? ' by ' + t.updated_by : '' }}</td>
              <td class="text-end">@if (canManage) { <button class="btn btn-link btn-sm p-0 text-danger" (click)="removeTarget(t)">Remove</button> }</td></tr>
          } @empty { <tr><td colspan="5" class="text-secondary">No targets yet.</td></tr> }</tbody>
        </table>
        <h2 class="h6 mt-4">Change history</h2>
        <table class="table table-sm small">
          <thead><tr><th>When</th><th>Who</th><th>KPI</th><th>Applies to</th><th class="text-end">From</th><th class="text-end">To</th></tr></thead>
          <tbody>@for (h of history(); track $index) {
            <tr><td>{{ h.at | date: 'MMM d, y, h:mm a' }}</td><td>{{ h.by }}</td><td>{{ h.label }}</td><td>{{ locName(h.location_id) }}</td>
              <td class="text-end">{{ fmt(h.old, h.unit) }}</td><td class="text-end">{{ h.removed ? 'removed' : fmt(h.new, h.unit) }}</td></tr>
          } @empty { <tr><td colspan="6" class="text-secondary">No changes yet.</td></tr> }</tbody>
        </table>
      }

      @case ('alerts') {
        <p class="small text-secondary">An alert fires <strong>once</strong> when a KPI crosses its level and stays open until the figure is back
          within it; then it can fire again. <em>Day close</em> rules check each finished business day about two hours after closing;
          <em>live</em> rules check today so far every five minutes while the location is open. Alerts appear on Today and the
          <a routerLink="/admin/alerts">Alerts</a> page, and by email to the people you choose.</p>
        @if (canManage) {
          <form class="card card-body mb-3" (ngSubmit)="saveRule()" data-testid="rule-form">
            <div class="row g-2">
              <div class="col-md-4"><label class="form-label small mb-0" for="r-name">Name</label>
                <input id="r-name" class="form-control form-control-sm" name="name" [(ngModel)]="rule.name" required maxlength="120" placeholder="e.g. Labour too high"></div>
              <div class="col-md-4"><label class="form-label small mb-0" for="r-kpi">KPI</label>
                <select id="r-kpi" class="form-select form-select-sm" name="kpi" [(ngModel)]="rule.kpi_key" required>
                  <option value="" disabled>Choose…</option>
                  @for (k of trackedKpis(); track k.key) { <option [value]="k.key">{{ k.label }}</option> }
                </select></div>
              <div class="col-md-4"><label class="form-label small mb-0" for="r-loc">Location</label>
                <select id="r-loc" class="form-select form-select-sm" name="loc" [(ngModel)]="rule.location_id">
                  @if (session.allLocations()) { <option value="">Every location</option> }
                  @for (l of ctx.locations(); track l.id) { <option [value]="l.id">{{ l.name }}</option> }
                </select></div>
              <div class="col-6 col-md-2"><label class="form-label small mb-0" for="r-cond">When it is</label>
                <select id="r-cond" class="form-select form-select-sm" name="cond" [(ngModel)]="rule.condition">
                  <option value="below">below</option><option value="above">above</option></select></div>
              <div class="col-6 col-md-2"><label class="form-label small mb-0" for="r-thr">Level {{ unitHint(kpi(rule.kpi_key)) }}</label>
                <input id="r-thr" type="number" step="any" class="form-control form-control-sm" name="thr" [(ngModel)]="rule.threshold" required></div>
              <div class="col-6 col-md-2"><label class="form-label small mb-0" for="r-scope">Check</label>
                <select id="r-scope" class="form-select form-select-sm" name="scope" [(ngModel)]="rule.scope">
                  <option value="day_close">At day close</option><option value="live">Live, today so far</option></select></div>
              <div class="col-6 col-md-2"><label class="form-label small mb-0" for="r-sev">Severity</label>
                <select id="r-sev" class="form-select form-select-sm" name="sev" [(ngModel)]="rule.severity">
                  <option value="info">Info</option><option value="warning">Warning</option><option value="critical">Critical</option></select></div>
              <div class="col-md-4"><div class="small mb-1">Email to</div>
                <div class="d-flex flex-wrap gap-1">
                  @for (p of people(); track p.id) {
                    <input type="checkbox" class="btn-check" [id]="'rr-' + p.id" [checked]="rule.recipient_ids.includes(p.id)" (change)="toggle(rule.recipient_ids, p.id)">
                    <label class="btn btn-sm btn-outline-secondary py-0" [for]="'rr-' + p.id">{{ p.name }}</label>
                  } @empty { <span class="small text-secondary">Nobody with an email address can see analytics.</span> }
                </div></div>
            </div>
            <div class="mt-2"><button class="btn btn-sm btn-primary" [disabled]="!rule.name || !rule.kpi_key || rule.threshold === ''">{{ rule.id ? 'Save rule' : 'Add rule' }}</button>
              @if (rule.id) { <button type="button" class="btn btn-sm btn-link" (click)="newRule()">Cancel</button> }</div>
          </form>
        }
        <table class="table table-sm small" data-testid="rules">
          <thead><tr><th>Rule</th><th>Condition</th><th>Where</th><th>Check</th><th>Email</th><th></th></tr></thead>
          <tbody>@for (r of rules(); track r.id) {
            <tr [class.text-secondary]="!r.is_active"><td>{{ r.name }} <span class="badge" [class]="sevBadge(r.severity)">{{ r.severity }}</span></td>
              <td>{{ r.kpi_label }} {{ r.condition }} {{ fmt(r.threshold, r.unit) }}</td><td>{{ locName(r.location_id) }}</td>
              <td>{{ r.scope === 'live' ? 'Live' : 'Day close' }}</td><td>{{ r.recipients.length ? names(r.recipients) : '—' }}</td>
              <td class="text-end text-nowrap">@if (canManage) {
                <button class="btn btn-link btn-sm p-0 me-2" (click)="editRule(r)">Edit</button>
                <button class="btn btn-link btn-sm p-0 text-danger" (click)="removeRule(r)">Delete</button> }</td></tr>
          } @empty { <tr><td colspan="6" class="text-secondary">No alert rules yet.</td></tr> }</tbody>
        </table>
      }

      @case ('schedules') {
        <p class="small text-secondary">Saved views are emailed on a schedule, built with the scheduler's access at send time. Daily reports cover
          the previous business day, weekly ones last week (Monday to Sunday), monthly ones last month. People are only sent reports they
          could open themselves; files go only to people allowed to export. Save a view from <a routerLink="/admin/reports">Reports</a>
          or add the daily summary here.</p>
        <button class="btn btn-sm btn-outline-primary mb-3" (click)="addDailySummary()" data-testid="add-daily-summary"><i class="bi bi-envelope-plus me-1"></i>Add a daily summary email</button>
        @for (v of saved(); track v.id) {
          <div class="card mb-3" [attr.data-saved]="v.name">
            <div class="card-header py-2 d-flex align-items-center gap-2">
              <strong class="me-auto">{{ v.name }} <span class="small text-secondary fw-normal">· {{ reportName(v.report) }} · {{ v.mine ? 'mine' : v.owner }}{{ v.shared ? ' · shared' : '' }}</span></strong>
              @if (v.mine || canManage) {
                <button class="btn btn-sm btn-outline-primary" (click)="startSchedule(v)">Schedule</button>
                <button class="btn btn-sm btn-link text-danger" (click)="removeSaved(v)">Delete</button>
              }
            </div>
            @if (sched.saved_report_id === v.id) {
              <form class="card-body border-bottom row g-2 align-items-end" (ngSubmit)="saveSchedule()" data-testid="schedule-form">
                <div class="col-6 col-md-2"><label class="form-label small mb-0" for="s-freq">How often</label>
                  <select id="s-freq" class="form-select form-select-sm" name="freq" [(ngModel)]="sched.frequency">
                    <option value="daily">Daily</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option></select></div>
                @if (sched.frequency === 'weekly') {
                  <div class="col-6 col-md-2"><label class="form-label small mb-0" for="s-wd">On</label>
                    <select id="s-wd" class="form-select form-select-sm" name="wd" [(ngModel)]="sched.weekday">
                      @for (d of weekdays; track $index) { <option [ngValue]="$index">{{ d }}</option> }</select></div>
                }
                @if (sched.frequency === 'monthly') {
                  <div class="col-6 col-md-2"><label class="form-label small mb-0" for="s-dom">Day of month</label>
                    <input id="s-dom" type="number" min="1" max="28" class="form-control form-control-sm" name="dom" [(ngModel)]="sched.day_of_month"></div>
                }
                <div class="col-6 col-md-2"><label class="form-label small mb-0" for="s-hr">At</label>
                  <select id="s-hr" class="form-select form-select-sm" name="hr" [(ngModel)]="sched.send_hour">
                    @for (h of hours; track h) { <option [ngValue]="h">{{ hourText(h) }}</option> }</select></div>
                <div class="col-6 col-md-2"><label class="form-label small mb-0" for="s-fmt">Attach</label>
                  <select id="s-fmt" class="form-select form-select-sm" name="fmt" [(ngModel)]="sched.format">
                    @if (canExport) { <option value="pdf">PDF</option><option value="xlsx">Excel</option><option value="csv">CSV</option> }
                    <option value="none">Nothing (summary in the email)</option></select></div>
                <div class="col-md-4"><div class="small mb-1">Send to</div>
                  <div class="d-flex flex-wrap gap-1">
                    @for (p of people(); track p.id) {
                      <input type="checkbox" class="btn-check" [id]="'sr-' + p.id" [checked]="sched.recipient_ids.includes(p.id)" (change)="toggle(sched.recipient_ids, p.id)">
                      <label class="btn btn-sm btn-outline-secondary py-0" [for]="'sr-' + p.id">{{ p.name }}</label>
                    }
                  </div></div>
                <div class="col-auto"><button class="btn btn-sm btn-primary">{{ sched.id ? 'Save schedule' : 'Add schedule' }}</button>
                  <button type="button" class="btn btn-sm btn-link" (click)="sched.saved_report_id = ''">Cancel</button></div>
              </form>
            }
            <ul class="list-group list-group-flush small">
              @for (s of v.schedules; track s.id) {
                <li class="list-group-item d-flex flex-wrap gap-2 align-items-center" [attr.data-schedule]="s.id">
                  <span class="me-auto"><i class="bi bi-envelope me-1"></i>{{ scheduleText(s) }} · {{ s.format === 'none' ? 'no file' : s.format.toUpperCase() }} · to {{ names(s.recipients) }}
                    <span class="text-secondary">· next {{ s.next_run_at | date: 'EEE MMM d, h:mm a' }}@if (s.last_run_at) { · last sent {{ s.last_run_at | date: 'MMM d, h:mm a' }} }</span>
                    @if (s.last_error) { <span class="text-warning-emphasis d-block"><i class="bi bi-exclamation-triangle me-1"></i>{{ s.last_error }}</span> }
                    @if (!s.is_active) { <span class="badge text-bg-secondary">paused</span> }</span>
                  <button class="btn btn-link btn-sm p-0" (click)="sendNow(s)" data-send-now>Send now</button>
                  <button class="btn btn-link btn-sm p-0" (click)="editSchedule(v, s)">Edit</button>
                  <button class="btn btn-link btn-sm p-0 text-danger" (click)="removeSchedule(s)">Delete</button>
                </li>
              }
            </ul>
          </div>
        } @empty { <div class="text-secondary small">No saved views yet.</div> }
      }

      @case ('kpis') {
        <p class="small text-secondary">Rename KPIs to the words your business uses, hide the ones you do not track from dashboards and set
          their order. Formulas do not change, and reports still list every KPI.</p>
        <table class="table table-sm small align-middle" data-testid="kpi-settings">
          <thead><tr><th style="width: 5rem">Order</th><th>KPI</th><th>Your name for it</th><th class="text-center">Hide on dashboards</th></tr></thead>
          <tbody>@for (k of kpiRows(); track k.key) {
            <tr [attr.data-kpi]="k.key"><td><input type="number" min="0" max="1000" class="form-control form-control-sm" [(ngModel)]="k.position" [disabled]="!canManage" [attr.aria-label]="'Order of ' + k.default_label"></td>
              <td>{{ k.default_label }}</td>
              <td><input class="form-control form-control-sm" maxlength="80" [(ngModel)]="k.label" [disabled]="!canManage" [attr.aria-label]="'Name for ' + k.default_label"></td>
              <td class="text-center"><input type="checkbox" class="form-check-input" [(ngModel)]="k.hidden" [disabled]="!canManage" [attr.aria-label]="'Hide ' + k.default_label"></td></tr>
          }</tbody>
        </table>
        @if (canManage) { <button class="btn btn-sm btn-primary" (click)="saveKpis()">Save</button> }
      }

      @case ('mine') {
        <p class="small text-secondary">Choose the KPI cards on your own Reports overview, in order. Leave none chosen for the standard set.</p>
        <div class="row g-3">
          <div class="col-md-6"><div class="card"><div class="card-header py-2 small fw-semibold">My cards</div>
            <ul class="list-group list-group-flush small" data-testid="my-cards">
              @for (k of myCards(); track k; let i = $index, last = $last) {
                <li class="list-group-item d-flex align-items-center gap-1"><span class="me-auto">{{ label(k) }}</span>
                  <button class="btn btn-sm btn-link p-0" (click)="moveCard(i, -1)" [disabled]="i === 0" aria-label="Move up"><i class="bi bi-arrow-up"></i></button>
                  <button class="btn btn-sm btn-link p-0" (click)="moveCard(i, 1)" [disabled]="last" aria-label="Move down"><i class="bi bi-arrow-down"></i></button>
                  <button class="btn btn-sm btn-link p-0 text-danger" (click)="dropCard(k)" aria-label="Remove"><i class="bi bi-x-lg"></i></button></li>
              } @empty { <li class="list-group-item text-secondary">The standard set.</li> }
            </ul></div></div>
          <div class="col-md-6"><div class="card"><div class="card-header py-2 small fw-semibold">Add a card</div>
            <div class="card-body d-flex flex-wrap gap-1">
              @for (k of trackedKpis(); track k.key) { @if (!myCards().includes(k.key)) {
                <button class="btn btn-sm btn-outline-secondary py-0" (click)="addCard(k.key)">{{ k.label }}</button> } }
            </div></div></div>
        </div>
        <button class="btn btn-sm btn-primary mt-3" (click)="saveMine()" data-testid="save-mine">Save my dashboard</button>
      }

      @case ('marketing') {
        <p class="small text-secondary">Monthly marketing spend per location, used for customer acquisition cost (marketing spend ÷ new
          customers). A month's spend is spread evenly over its days.</p>
        @if (canManage) {
          <form class="row g-2 align-items-end mb-3" (ngSubmit)="saveSpend()">
            <div class="col-md-3"><label class="form-label small mb-0" for="m-loc">Location</label>
              <select id="m-loc" class="form-select form-select-sm" name="loc" [(ngModel)]="mLoc" required>
                @for (l of ctx.locations(); track l.id) { <option [value]="l.id">{{ l.name }}</option> }</select></div>
            <div class="col-md-2"><label class="form-label small mb-0" for="m-month">Month</label>
              <input id="m-month" type="month" class="form-control form-control-sm" name="month" [(ngModel)]="mMonth" required></div>
            <div class="col-md-2"><label class="form-label small mb-0" for="m-amt">Amount ($)</label>
              <input id="m-amt" type="number" min="0" step="0.01" class="form-control form-control-sm" name="amt" [(ngModel)]="mAmount" required></div>
            <div class="col-md-3"><label class="form-label small mb-0" for="m-note">Note</label>
              <input id="m-note" class="form-control form-control-sm" name="note" [(ngModel)]="mNote" maxlength="200"></div>
            <div class="col-auto"><button class="btn btn-sm btn-primary" [disabled]="!mLoc || !mMonth || mAmount === ''">Save</button></div>
          </form>
        }
        <table class="table table-sm small">
          <thead><tr><th>Month</th><th>Location</th><th class="text-end">Spend</th><th>Note</th><th></th></tr></thead>
          <tbody>@for (m of spend(); track m.id) {
            <tr><td>{{ m.month + 'T12:00:00' | date: 'MMMM y' }}</td><td>{{ locName(m.location_id) }}</td><td class="text-end">{{ fmt(m.amount_cents, 'cents') }}</td>
              <td>{{ m.note }}</td><td class="text-end">@if (canManage) { <button class="btn btn-link btn-sm p-0 text-danger" (click)="removeSpend(m)">Remove</button> }</td></tr>
          } @empty { <tr><td colspan="5" class="text-secondary">No marketing spend entered.</td></tr> }</tbody>
        </table>
      }

      @case ('periods') {
        <p class="small text-secondary">Named date ranges to compare against in Reports (for example last year's patio season or a
          promotion week).</p>
        <form class="row g-2 align-items-end mb-3" (ngSubmit)="savePeriod()">
          <div class="col-md-4"><label class="form-label small mb-0" for="p-name">Name</label>
            <input id="p-name" class="form-control form-control-sm" name="name" [(ngModel)]="pName" required maxlength="80"></div>
          <div class="col-md-3"><label class="form-label small mb-0" for="p-start">From</label>
            <input id="p-start" type="date" class="form-control form-control-sm" name="start" [(ngModel)]="pStart" required></div>
          <div class="col-md-3"><label class="form-label small mb-0" for="p-end">To</label>
            <input id="p-end" type="date" class="form-control form-control-sm" name="end" [(ngModel)]="pEnd" required></div>
          <div class="col-auto"><button class="btn btn-sm btn-primary" [disabled]="!pName || !pStart || !pEnd">Add</button></div>
        </form>
        <ul class="list-group small">
          @for (p of periods(); track p.id) {
            <li class="list-group-item d-flex"><span class="me-auto">{{ p.name }} <span class="text-secondary">· {{ p.start_day }} to {{ p.end_day }}</span></span>
              <button class="btn btn-link btn-sm p-0 text-danger" (click)="removePeriod(p)">Remove</button></li>
          } @empty { <li class="list-group-item text-secondary">No saved periods.</li> }
        </ul>
      }
    }`,
})
export class AnalyticsSettingsPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  session = inject(AdminSession);
  ctx = inject(AdminContext);
  canManage = this.session.has('analytics.manage');
  canExport = this.session.has('analytics.export');
  canFinancial = this.session.has('analytics.financial');
  advanced = this.session.hasFeature('advanced_analytics');
  weekdays = WEEKDAYS;
  hours = Array.from({ length: 24 }, (_, i) => i);
  tabs: { key: Tab; label: string }[] = [
    { key: 'targets', label: 'Targets' },
    ...(this.advanced ? [{ key: 'alerts' as Tab, label: 'Alert rules' }, { key: 'schedules' as Tab, label: 'Scheduled reports' }] : []),
    { key: 'mine', label: 'My dashboard' }, { key: 'kpis', label: 'KPI names & order' },
    ...(this.canFinancial ? [{ key: 'marketing' as Tab, label: 'Marketing spend' }] : []), { key: 'periods', label: 'Comparison periods' },
  ];
  tab = signal<Tab>(this.tabs.find((t) => t.key === this.route.snapshot.queryParamMap.get('tab'))?.key ?? 'targets');

  kpis = signal<KpiDefinition[]>([]);
  trackedKpis = computed(() => this.kpis().filter((k) => k.tracked));
  targets = signal<KpiTarget[]>([]);
  history = signal<TargetChange[]>([]);
  rules = signal<AlertRule[]>([]);
  people = signal<Person[]>([]);
  saved = signal<SavedReport[]>([]);
  spend = signal<MarketingSpend[]>([]);
  periods = signal<ComparisonPeriod[]>([]);
  kpiRows = signal<{ key: string; default_label: string; label: string; hidden: boolean; position: number | null }[]>([]);
  myCards = signal<string[]>([]);

  tKey = ''; tLoc = ''; tVal: string | number = '';
  rule = this.blankRule();
  sched = this.blankSchedule('');
  mLoc = ''; mMonth = new Date().toISOString().slice(0, 7); mAmount: string | number = ''; mNote = '';
  pName = ''; pStart = ''; pEnd = '';

  constructor() {
    void this.loadAll();
    if (!this.session.allLocations()) this.tLoc = this.ctx.location()?.id ?? '';
    this.mLoc = this.ctx.location()?.id ?? '';
  }

  go(t: Tab) { this.tab.set(t); this.router.navigate([], { queryParams: { tab: t }, replaceUrl: true }); }

  private async loadAll() {
    const safe = <T>(p: Promise<T>, set: (v: T) => void) => p.then(set).catch(() => undefined);
    await Promise.all([
      safe(this.api.get<KpiDefinition[]>('/analytics/kpis'), (k) => {
        this.kpis.set(k);
        this.kpiRows.set(k.map((x) => ({ key: x.key, default_label: x.default_label, label: x.label === x.default_label ? '' : x.label, hidden: x.hidden, position: x.position })));
      }),
      safe(this.api.get<{ cards: string[] | null }>('/analytics/preferences'), (p) => this.myCards.set(p.cards ?? [])),
      safe(this.api.get<Person[]>('/analytics/recipients'), (p) => this.people.set(p)),
      safe(this.api.get<ComparisonPeriod[]>('/analytics/comparison-periods'), (p) => this.periods.set(p)),
      this.loadTargets(), this.advanced ? this.loadRules() : Promise.resolve(), this.loadSaved(),
      this.canFinancial ? safe(this.api.get<MarketingSpend[]>('/analytics/marketing-spend'), (m) => this.spend.set(m)) : Promise.resolve(),
    ]);
  }
  private async loadTargets() {
    this.targets.set(await this.api.get<KpiTarget[]>('/analytics/targets'));
    this.history.set(await this.api.get<TargetChange[]>('/analytics/targets/history'));
  }
  private async loadRules() { this.rules.set(await this.api.get<AlertRule[]>('/analytics/alert-rules')); }
  private async loadSaved() { this.saved.set(await this.api.get<SavedReport[]>('/analytics/saved-reports')); }

  kpi(key: string) { return this.kpis().find((k) => k.key === key); }
  label(key: string) { return this.kpi(key)?.label ?? key; }
  unitHint(k?: KpiDefinition) {
    if (!k) return '';
    const u = { cents: '($)', percent: '(%)', minutes: '(minutes)', hours: '(hours)', count: '' }[k.unit];
    return k.per_day && this.tab() === 'targets' ? `${u} per day` : u;
  }
  fmt(v: number | null, unit: KpiUnit) { return kpiText(v, unit); }
  locName(id: string | null) { return id ? this.ctx.locations().find((l) => l.id === id)?.name ?? 'Another location' : 'All locations'; }
  names(p: Person[]) { return p.map((x) => x.name).join(', '); }
  reportName(r: string) { return REPORT_NAMES[r] ?? r; }
  sevBadge(s: string) { return s === 'critical' ? 'text-bg-danger' : s === 'warning' ? 'text-bg-warning' : 'text-bg-info'; }
  hourText(h: number) { return `${((h + 11) % 12) + 1}:00 ${h < 12 ? 'AM' : 'PM'}`; }
  toggle(list: string[], id: string) { const i = list.indexOf(id); if (i >= 0) list.splice(i, 1); else list.push(id); }
  scheduleText(s: Schedule) {
    const at = this.hourText(s.send_hour);
    return s.frequency === 'daily' ? `Every day at ${at}` : s.frequency === 'weekly' ? `Every ${WEEKDAYS[s.weekday ?? 0]} at ${at}` : `Monthly on day ${s.day_of_month} at ${at}`;
  }

  private async act(fn: () => Promise<unknown>, done: string, reload: () => Promise<void>) {
    try { await fn(); this.toasts.success(done); await reload(); } catch (e) { this.toasts.error(e); }
  }

  // targets
  saveTarget() {
    const k = this.kpi(this.tKey);
    if (!k) return;
    void this.act(() => this.api.put('/analytics/targets', { kpi_key: k.key, location_id: this.tLoc || null, value: fromInput(this.tVal, k.unit) }),
      'Target saved', async () => { this.tVal = ''; await this.loadTargets(); });
  }
  removeTarget(t: KpiTarget) { void this.act(() => this.api.delete(`/analytics/targets/${t.id}`), 'Target removed', () => this.loadTargets()); }

  // alert rules
  blankRule() {
    return { id: '', name: '', kpi_key: '', location_id: '', condition: 'below', threshold: '' as string | number, scope: 'day_close',
      severity: 'warning', recipient_ids: [] as string[], is_active: true };
  }
  newRule() { this.rule = this.blankRule(); }
  editRule(r: AlertRule) {
    this.rule = { id: r.id, name: r.name, kpi_key: r.kpi_key, location_id: r.location_id ?? '', condition: r.condition,
      threshold: toInput(r.threshold, r.unit), scope: r.scope, severity: r.severity, recipient_ids: r.recipients.map((p) => p.id), is_active: r.is_active };
  }
  saveRule() {
    const k = this.kpi(this.rule.kpi_key);
    if (!k) return;
    const r = this.rule;
    const body = { name: r.name, kpi_key: r.kpi_key, location_id: r.location_id || null, condition: r.condition, threshold: fromInput(r.threshold, k.unit),
      scope: r.scope, severity: r.severity, email: r.recipient_ids.length > 0, recipient_ids: r.recipient_ids, is_active: r.is_active };
    void this.act(() => r.id ? this.api.put(`/analytics/alert-rules/${r.id}`, body) : this.api.post('/analytics/alert-rules', body),
      'Alert rule saved', async () => { this.newRule(); await this.loadRules(); });
  }
  removeRule(r: AlertRule) { void this.act(() => this.api.delete(`/analytics/alert-rules/${r.id}`), 'Alert rule deleted', () => this.loadRules()); }

  // saved views and schedules
  blankSchedule(savedId: string) {
    const me = this.session.me()?.employee_id;
    return { id: '', saved_report_id: savedId, frequency: 'daily', weekday: 0, day_of_month: 1, send_hour: 7,
      format: this.canExport ? 'pdf' : 'none', recipient_ids: me ? [me] : [] as string[], is_active: true };
  }
  startSchedule(v: SavedReport) { this.sched = this.blankSchedule(v.id); }
  editSchedule(v: SavedReport, s: Schedule) {
    this.sched = { id: s.id, saved_report_id: v.id, frequency: s.frequency, weekday: s.weekday ?? 0, day_of_month: s.day_of_month ?? 1,
      send_hour: s.send_hour, format: s.format, recipient_ids: s.recipients.map((p) => p.id), is_active: s.is_active };
  }
  saveSchedule() {
    const s = this.sched;
    const body = { saved_report_id: s.saved_report_id, frequency: s.frequency, weekday: s.weekday, day_of_month: s.day_of_month,
      send_hour: s.send_hour, format: s.format, recipient_ids: s.recipient_ids, is_active: s.is_active };
    void this.act(() => s.id ? this.api.put(`/analytics/schedules/${s.id}`, body) : this.api.post('/analytics/schedules', body),
      'Schedule saved', async () => { this.sched = this.blankSchedule(''); await this.loadSaved(); });
  }
  removeSchedule(s: Schedule) { void this.act(() => this.api.delete(`/analytics/schedules/${s.id}`), 'Schedule deleted', () => this.loadSaved()); }
  removeSaved(v: SavedReport) { void this.act(() => this.api.delete(`/analytics/saved-reports/${v.id}`), 'Saved view deleted', () => this.loadSaved()); }
  async sendNow(s: Schedule) {
    try {
      const r = await this.api.post<{ queued: number; last_error: string | null; email_configured: boolean }>(`/analytics/schedules/${s.id}/send-now`);
      if (!r.email_configured) this.toasts.error(new Error('Email is not set up on this server, so nothing was sent. The report was built and the attempt is recorded.'));
      else if (r.queued) this.toasts.success(`Queued ${r.queued} email${r.queued === 1 ? '' : 's'}${r.last_error ? ` (${r.last_error})` : ''}`);
      else this.toasts.error(new Error(r.last_error ?? 'Nobody to send it to'));
      await this.loadSaved();
    } catch (e) { this.toasts.error(e); }
  }
  async addDailySummary() {
    const loc = this.ctx.location();
    if (!loc) return;
    try {
      const v = await this.api.post<SavedReport>('/analytics/saved-reports', { name: `Daily summary, ${loc.name}`, report: 'daily_summary',
        query: { location_ids: [loc.id], preset: 'yesterday', compare: 'previous', channels: [] } });
      await this.loadSaved();
      this.sched = { ...this.blankSchedule(v.id), format: 'none' };
    } catch (e) { this.toasts.error(e); }
  }

  // KPI names and order
  saveKpis() {
    const items = this.kpiRows().map((k) => ({ kpi_key: k.key, label: k.label?.trim() || null, hidden: !!k.hidden,
      position: k.position === null || (k.position as unknown) === '' ? null : Number(k.position) }));
    void this.act(() => this.api.put('/analytics/kpi-settings', { items }), 'KPI settings saved', async () => {
      this.kpis.set(await this.api.get<KpiDefinition[]>('/analytics/kpis'));
    });
  }

  // my dashboard
  addCard(k: string) { this.myCards.update((c) => [...c, k]); }
  dropCard(k: string) { this.myCards.update((c) => c.filter((x) => x !== k)); }
  moveCard(i: number, d: number) {
    this.myCards.update((c) => { const n = [...c]; [n[i], n[i + d]] = [n[i + d], n[i]]; return n; });
  }
  saveMine() {
    void this.act(() => this.api.put('/analytics/preferences', { cards: this.myCards().length ? this.myCards() : null, filters: {} }),
      'Your dashboard is saved', async () => undefined);
  }

  // marketing spend
  saveSpend() {
    void this.act(() => this.api.put('/analytics/marketing-spend', { location_id: this.mLoc, month: `${this.mMonth}-01`,
      amount_cents: Math.round(Number(this.mAmount) * 100), note: this.mNote || null }), 'Marketing spend saved', async () => {
      this.mAmount = ''; this.mNote = '';
      this.spend.set(await this.api.get<MarketingSpend[]>('/analytics/marketing-spend'));
    });
  }
  removeSpend(m: MarketingSpend) {
    void this.act(() => this.api.delete(`/analytics/marketing-spend/${m.id}`), 'Removed', async () => {
      this.spend.set(await this.api.get<MarketingSpend[]>('/analytics/marketing-spend'));
    });
  }

  // comparison periods
  savePeriod() {
    void this.act(() => this.api.post('/analytics/comparison-periods', { name: this.pName, start_day: this.pStart, end_day: this.pEnd }),
      'Period saved', async () => { this.pName = ''; this.periods.set(await this.api.get<ComparisonPeriod[]>('/analytics/comparison-periods')); });
  }
  removePeriod(p: ComparisonPeriod) {
    void this.act(() => this.api.delete(`/analytics/comparison-periods/${p.id}`), 'Removed', async () => {
      this.periods.set(await this.api.get<ComparisonPeriod[]>('/analytics/comparison-periods'));
    });
  }
}
