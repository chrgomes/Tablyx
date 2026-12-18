import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { Api } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { Employee } from '../../core/models';
import {
  DRAWER_LABEL, Drawer, DrawerKind, OverShortRow, PerformanceRow, Shift, StaffSettings, TimeEntry, Timesheet, TipReport, hours,
} from '../../core/phase6';
import { Modal } from '../../shared/modal';
import { MoneyPipe, toCents } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

type Tab = 'timesheets' | 'schedule' | 'tips' | 'performance' | 'drawers' | 'settings';

function isoDate(d: Date) { return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; }
function localInput(iso: string | null) { if (!iso) return ''; const d = new Date(iso); return `${isoDate(d)}T${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`; }
function mondayOf(d: Date) { const x = new Date(d); x.setHours(0, 0, 0, 0); x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); return x; }

@Component({
  selector: 'app-staff',
  imports: [FormsModule, Modal, MoneyPipe, DatePipe],
  template: `
    <div class="d-flex align-items-center mb-3 gap-2 flex-wrap">
      <h1 class="h3 me-auto mb-0">Staff <small class="text-secondary fs-6">{{ ctx.location()?.name }}</small></h1>
      @if (tab() !== 'schedule' && tab() !== 'settings') {
        <input class="form-control w-auto" type="date" [(ngModel)]="start" aria-label="From"><span>to</span>
        <input class="form-control w-auto" type="date" [(ngModel)]="end" aria-label="To">
        <button class="btn btn-outline-secondary" (click)="reload()">Show</button>
        <button class="btn btn-link" (click)="start = ''; end = ''; reload()">Current pay period</button>
      }
    </div>
    <ul class="nav nav-tabs mb-3">
      @for (t of tabs; track t.key) { <li class="nav-item"><a class="nav-link" role="button" [class.active]="tab() === t.key" (click)="go(t.key)"><i class="bi me-1" [class]="t.icon"></i>{{ t.label }}</a></li> }
    </ul>

    @switch (tab()) {
      @case ('timesheets') {
        @if (sheet(); as s) {
          <p class="text-secondary small">{{ s.start }} to {{ s.end }} (end exclusive)</p>
          <table class="table table-sm align-middle">
            <thead><tr><th>Employee</th><th>Role</th><th class="text-end">Shifts</th><th class="text-end">Hours</th><th class="text-end">Scheduled</th><th class="text-end">Labour cost</th></tr></thead>
            <tbody>@for (r of s.rows; track r.employee_id) {
              <tr><td class="fw-semibold">{{ r.name }} @if (r.open_entries) { <span class="badge text-bg-success">on the clock</span> }</td><td>{{ r.role }}</td><td class="text-end">{{ r.entries }}</td>
                <td class="text-end">{{ r.hours.toFixed(2) }}</td><td class="text-end text-secondary">{{ r.scheduled_hours.toFixed(2) }}</td><td class="text-end">{{ r.labour_cost_cents | money }}</td></tr>
            } @empty { <tr><td colspan="6" class="text-center text-secondary py-3">No time recorded</td></tr> }</tbody>
          </table>
          <div class="d-flex align-items-center mb-2"><h2 class="h6 mb-0 me-auto">Clock entries</h2><button class="btn btn-sm btn-outline-primary" (click)="newEntry()"><i class="bi bi-plus-lg"></i> Add missed shift</button></div>
          <table class="table table-sm align-middle">
            <thead><tr><th>Employee</th><th>In</th><th>Out</th><th>Breaks</th><th class="text-end">Worked</th><th class="text-end">Cash tips declared</th><th></th></tr></thead>
            <tbody>@for (e of s.entries; track e.id) {
              <tr [class.table-danger]="e.overlong"><td>{{ e.employee_name }} <span class="small text-secondary">{{ e.role_name }}</span></td>
                <td class="small">{{ e.clock_in_at | date: 'EEE MMM d, h:mm a' }}</td>
                <td class="small">@if (e.clock_out_at) { {{ e.clock_out_at | date: 'h:mm a' }} } @else { <span class="text-success">on the clock</span>@if (e.overlong) { <span class="text-danger"> — forgot to clock out?</span> } }</td>
                <td class="small">{{ e.breaks.length }}</td><td class="text-end">{{ fmtH(e.worked_minutes) }}</td><td class="text-end">{{ e.declared_cash_tips_cents | money }}</td>
                <td class="text-end">@if (e.edited_at) { <i class="bi bi-pencil-square text-warning me-1" title="Edited by a manager"></i> }<button class="btn btn-sm btn-outline-secondary" (click)="editEntry(e)">Edit</button></td></tr>
            }</tbody>
          </table>
        }
      }
      @case ('schedule') {
        <div class="d-flex align-items-center gap-2 mb-2">
          <button class="btn btn-outline-secondary" (click)="shiftWeek(-7)" aria-label="Previous week"><i class="bi bi-chevron-left"></i></button>
          <strong>Week of {{ week() | date: 'MMM d, y' }}</strong>
          <button class="btn btn-outline-secondary" (click)="shiftWeek(7)" aria-label="Next week"><i class="bi bi-chevron-right"></i></button>
          <span class="me-auto"></span>
          <button class="btn btn-outline-success" (click)="publish()" [disabled]="!drafts()"><i class="bi bi-send me-1"></i>Publish week ({{ drafts() }})</button>
          <button class="btn btn-primary" (click)="newShift(week())"><i class="bi bi-plus-lg me-1"></i>Shift</button>
        </div>
        <div class="table-responsive"><table class="table table-bordered table-sm schedule">
          <thead><tr><th>Employee</th>@for (d of days(); track d.getTime()) { <th class="text-center">{{ d | date: 'EEE d' }}</th> }</tr></thead>
          <tbody>@for (e of employees(); track e.id) {
            <tr><td class="fw-semibold text-nowrap">{{ e.display_name || e.first_name }}</td>
              @for (d of days(); track d.getTime()) {
                <td (dblclick)="newShift(d, e.id)">
                  @for (s of shiftsFor(e.id, d); track s.id) {
                    <div class="shift" [class.draft]="!s.published" role="button" (click)="editShift(s)">{{ s.starts_at | date: 'h:mm' }}–{{ s.ends_at | date: 'h:mm a' }}@if (s.position) { <div class="small">{{ s.position }}</div> }</div>
                  }</td>
              }</tr>
          }</tbody>
        </table></div>
        <p class="small text-secondary">Double-click a day to add a shift. Draft shifts (dashed) are only visible to employees once published.</p>
      }
      @case ('tips') {
        @if (tipsRep(); as r) {
          <div class="d-flex gap-3 mb-2 flex-wrap"><div>Total tips <strong>{{ r.total_tips_cents | money }}</strong></div>
            <div>Pooling: <strong>{{ r.pooling ? 'on (hours × role weight, per day)' : 'off — tips go to the server' }}</strong></div>
            @if (r.unassigned_cents) { <div class="text-warning">Not credited to anyone: {{ r.unassigned_cents | money }} (online orders on days with nobody clocked in)</div> }</div>
          <table class="table table-sm align-middle">
            <thead><tr><th>Employee</th><th class="text-end">Hours</th><th class="text-end">Card tips</th><th class="text-end">Cash tips</th>
              @if (r.pooling) { <th class="text-end">Into pool</th><th class="text-end">Pool share</th> }<th class="text-end">Payable</th><th class="text-end">Declared cash</th></tr></thead>
            <tbody>@for (t of r.employees; track t.employee_id) {
              <tr><td class="fw-semibold">{{ t.name }}</td><td class="text-end">{{ t.hours.toFixed(2) }}</td><td class="text-end">{{ t.card_tips_cents | money }}</td><td class="text-end">{{ t.cash_tips_cents | money }}</td>
                @if (r.pooling) { <td class="text-end text-secondary">−{{ t.pool_out_cents | money }}</td><td class="text-end">{{ t.pool_in_cents | money }}</td> }
                <td class="text-end fw-semibold">{{ t.tips_payable_cents | money }}</td><td class="text-end text-secondary">{{ t.declared_cash_cents | money }}</td></tr>
            } @empty { <tr><td colspan="8" class="text-center text-secondary py-3">No tips in this period</td></tr> }</tbody>
          </table>
          <p class="small text-secondary">Card and cash tips are credited to the employee who served the order (or took the payment). Payroll handles remittance; tips stay with the restaurant's own Stripe account.</p>
        }
      }
      @case ('performance') {
        <table class="table table-sm align-middle">
          <thead><tr><th>Employee</th><th class="text-end">Orders</th><th class="text-end">Net sales</th><th class="text-end">Avg check</th><th class="text-end">Guests</th><th class="text-end">Items</th>
            <th class="text-end">Discounts</th><th class="text-end">Voids</th><th class="text-end">Tips</th><th class="text-end">Hours</th><th class="text-end">Sales / hour</th></tr></thead>
          <tbody>@for (p of perf(); track p.employee_id) {
            <tr><td class="fw-semibold">{{ p.name }}</td><td class="text-end">{{ p.orders }}</td><td class="text-end">{{ p.net_sales_cents | money }}</td><td class="text-end">{{ p.average_check_cents | money }}</td>
              <td class="text-end">{{ p.guests }}</td><td class="text-end">{{ p.items_sold }}</td><td class="text-end">{{ p.discounts_cents | money }}</td><td class="text-end">{{ p.voids }}</td>
              <td class="text-end">{{ p.tips_cents | money }}</td><td class="text-end">{{ p.hours.toFixed(1) }}</td><td class="text-end">{{ p.sales_per_hour_cents | money }}</td></tr>
          } @empty { <tr><td colspan="11" class="text-center text-secondary py-3">No sales in this period</td></tr> }</tbody>
        </table>
        <p class="small text-secondary">Activity for each employee is in the <a href="/admin/audit">audit log</a> (filter by employee).</p>
      }
      @case ('drawers') {
        @if (overShort().length) {
          <div class="d-flex gap-2 flex-wrap mb-3">@for (o of overShort(); track o.employee_id) {
            <div class="border rounded px-3 py-2"><div class="small text-secondary">{{ o.name }} · {{ o.sessions }} drawer(s)</div>
              <div class="fw-semibold" [class.text-danger]="o.over_short_cents < 0" [class.text-success]="o.over_short_cents > 0">{{ o.over_short_cents > 0 ? '+' : '' }}{{ o.over_short_cents | money }}</div></div>
          }</div>
        }
        <table class="table table-sm align-middle">
          <thead><tr><th>Till</th><th>Opened</th><th>Closed</th><th class="text-end">Float</th><th class="text-end">Expected</th><th class="text-end">Counted</th><th class="text-end">Over / short</th><th></th></tr></thead>
          <tbody>@for (d of drawers(); track d.id) {
            <tr><td class="fw-semibold">{{ d.device_name }}</td><td class="small">{{ d.opened_at | date: 'MMM d, h:mm a' }}<br>{{ d.opened_by_name }}</td>
              <td class="small">@if (d.closed_at) { {{ d.closed_at | date: 'MMM d, h:mm a' }}<br>{{ d.closed_by_name }} } @else { <span class="badge text-bg-success">open</span> }</td>
              <td class="text-end">{{ d.opening_float_cents | money }}</td><td class="text-end">{{ d.expected_cents | money }}</td><td class="text-end">{{ d.counted_cents | money }}</td>
              <td class="text-end fw-semibold" [class.text-danger]="(d.over_short_cents ?? 0) < 0">{{ d.over_short_cents | money }}</td>
              <td class="text-end"><button class="btn btn-sm btn-outline-secondary" (click)="drawer.set(d)">Details</button></td></tr>
          } @empty { <tr><td colspan="8" class="text-center text-secondary py-3">No cash drawers in this period</td></tr> }</tbody>
        </table>
      }
      @case ('settings') {
        @if (settings(); as s) {
          <form class="row g-3" style="max-width: 48rem" (ngSubmit)="saveSettings()">
            <div class="col-12 form-check form-switch ms-2"><input id="s1" class="form-check-input" type="checkbox" name="rc" [(ngModel)]="s.require_clock_in"><label class="form-check-label" for="s1">Staff must be clocked in (and not on a break) to take orders and payments on the POS</label></div>
            <div class="col-12 form-check form-switch ms-2"><input id="s2" class="form-check-input" type="checkbox" name="rd" [(ngModel)]="s.require_cash_drawer"><label class="form-check-label" for="s2">Cash payments need an open cash drawer on the till</label></div>
            <div class="col-md-4"><label class="form-label" for="s3">Default opening float ($)</label><input id="s3" class="form-control" type="number" min="0" step="0.01" name="fl" [(ngModel)]="floatDollars"></div>
            <div class="col-md-4"><label class="form-label" for="s4">Flag shifts open longer than (hours)</label><input id="s4" class="form-control" type="number" min="4" max="24" name="mx" [(ngModel)]="s.max_shift_hours"></div>
            <div class="col-md-4"></div>
            <div class="col-md-4"><label class="form-label" for="s5">Pay period (days)</label><input id="s5" class="form-control" type="number" min="7" max="31" name="pd" [(ngModel)]="s.pay_period_days"></div>
            <div class="col-md-4"><label class="form-label" for="s6">A pay period starts on</label><input id="s6" class="form-control" type="date" name="pa" [(ngModel)]="s.pay_period_anchor"></div>
            <div class="col-12"><hr><div class="form-check form-switch"><input id="s7" class="form-check-input" type="checkbox" name="tp" [(ngModel)]="s.tip_pooling"><label class="form-check-label" for="s7">Pool tips each day and share them by hours worked</label></div></div>
            @if (s.tip_pooling) {
              <div class="col-12"><label class="form-label">Role weights (0 keeps a role out of the pool)</label>
                <div class="row g-2">@for (r of ctx.roles(); track r.id) {
                  <div class="col-6 col-md-3"><div class="input-group input-group-sm"><span class="input-group-text">{{ r.name }}</span>
                    <input class="form-control" type="number" min="0" max="10" step="0.25" [name]="'w' + r.id" [ngModel]="weight(r.id)" (ngModelChange)="s.tip_role_weights[r.id] = +$event"></div></div>
                }</div></div>
            }
            <div class="col-12"><button class="btn btn-primary">Save settings</button></div>
          </form>
        }
      }
    }

    @if (entryForm; as f) {
      <app-modal [title]="f.id ? 'Edit clock entry' : 'Add missed shift'" (closed)="entryForm = null">
        <form id="ef" class="row g-3" (ngSubmit)="saveEntry()">
          @if (!f.id) { <div class="col-12"><label class="form-label" for="e0">Employee</label><select id="e0" class="form-select" name="emp" [(ngModel)]="f.employee_id" required>@for (e of employees(); track e.id) { <option [value]="e.id">{{ e.first_name }} {{ e.last_name }}</option> }</select></div> }
          <div class="col-6"><label class="form-label" for="e1">Clock in</label><input id="e1" class="form-control" type="datetime-local" name="in" [(ngModel)]="f.in" required></div>
          <div class="col-6"><label class="form-label" for="e2">Clock out</label><input id="e2" class="form-control" type="datetime-local" name="out" [(ngModel)]="f.out"></div>
          @if (!f.id) { <div class="col-6"><label class="form-label" for="e3">Unpaid break (min)</label><input id="e3" class="form-control" type="number" min="0" name="br" [(ngModel)]="f.break"></div> }
          <div class="col-6"><label class="form-label" for="e4">Cash tips declared ($)</label><input id="e4" class="form-control" type="number" min="0" step="0.01" name="ct" [(ngModel)]="f.tips"></div>
          <div class="col-12"><label class="form-label" for="e5">Note</label><input id="e5" class="form-control" name="no" [(ngModel)]="f.note" maxlength="300" placeholder="Why it was changed"></div>
          <p class="small text-secondary col-12 mb-0">Every change is recorded in the audit log.</p>
        </form>
        <div footer>@if (f.id) { <button class="btn btn-outline-danger me-auto" (click)="deleteEntry(f.id)">Delete</button> }
          <button class="btn btn-secondary" (click)="entryForm = null">Cancel</button><button class="btn btn-primary" form="ef">Save</button></div>
      </app-modal>
    }

    @if (shiftForm; as f) {
      <app-modal [title]="f.id ? 'Edit shift' : 'New shift'" (closed)="shiftForm = null">
        <form id="shf" class="row g-3" (ngSubmit)="saveShift()">
          <div class="col-12"><label class="form-label" for="h0">Employee</label><select id="h0" class="form-select" name="emp" [(ngModel)]="f.employee_id" required>@for (e of employees(); track e.id) { <option [value]="e.id">{{ e.first_name }} {{ e.last_name }}</option> }</select></div>
          <div class="col-6"><label class="form-label" for="h1">Starts</label><input id="h1" class="form-control" type="datetime-local" name="s" [(ngModel)]="f.start" required></div>
          <div class="col-6"><label class="form-label" for="h2">Ends</label><input id="h2" class="form-control" type="datetime-local" name="e" [(ngModel)]="f.end" required></div>
          <div class="col-6"><label class="form-label" for="h3">Position</label><input id="h3" class="form-control" name="p" [(ngModel)]="f.position" placeholder="Server, Line cook"></div>
          <div class="col-6 form-check mt-5 ps-5"><input id="h4" class="form-check-input" type="checkbox" name="pub" [(ngModel)]="f.published"><label class="form-check-label" for="h4">Published</label></div>
          <div class="col-12"><label class="form-label" for="h5">Notes</label><input id="h5" class="form-control" name="n" [(ngModel)]="f.notes"></div>
        </form>
        <div footer>@if (f.id) { <button class="btn btn-outline-danger me-auto" (click)="deleteShift(f.id)">Delete</button> }
          <button class="btn btn-secondary" (click)="shiftForm = null">Cancel</button><button class="btn btn-primary" form="shf">Save</button></div>
      </app-modal>
    }

    @if (drawer(); as d) {
      <app-modal [title]="d.device_name + ' — ' + (d.opened_at | date: 'MMM d')" size="lg" (closed)="drawer.set(null)">
        <div class="row g-2 mb-3 text-center">
          <div class="col"><div class="border rounded p-2"><div class="small text-secondary">Float</div>{{ d.opening_float_cents | money }}</div></div>
          @for (k of drawerKinds; track k) { @if (d.totals?.[k]) { <div class="col"><div class="border rounded p-2"><div class="small text-secondary">{{ dlabel[k] }}</div>{{ d.totals![k] | money }}</div></div> } }
          <div class="col"><div class="border rounded p-2"><div class="small text-secondary">Expected</div><strong>{{ d.expected_cents | money }}</strong></div></div>
        </div>
        <table class="table table-sm"><thead><tr><th>When</th><th>Type</th><th class="text-end">Amount</th><th>Reason</th><th>By</th></tr></thead>
          <tbody>@for (m of d.movements; track m.id) { <tr><td class="small">{{ m.created_at | date: 'h:mm a' }}</td><td>{{ dlabel[m.kind] }}</td><td class="text-end">{{ m.amount_cents | money }}</td><td class="small">{{ m.reason }}</td><td class="small">{{ m.employee_name }}</td></tr> }</tbody></table>
        @if (d.status === 'open' && canCash) {
          <div class="input-group" style="max-width: 24rem"><span class="input-group-text">Counted $</span><input class="form-control" type="number" min="0" step="0.01" [(ngModel)]="forceCount" aria-label="Counted">
            <button class="btn btn-warning" (click)="forceClose(d)">Close drawer</button></div>
        }
        <div footer><button class="btn btn-secondary" (click)="drawer.set(null)">Close</button></div>
      </app-modal>
    }`,
  styles: `
    .schedule td { min-width: 7rem; height: 3.2rem; vertical-align: top; }
    .shift { background: var(--bs-primary-bg-subtle); border: 1px solid var(--bs-primary); border-radius: 4px; padding: 1px 4px; font-size: .8rem; margin-bottom: 2px; }
    .shift.draft { border-style: dashed; background: transparent; }`,
})
export class StaffPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  private session = inject(AdminSession);
  ctx = inject(AdminContext);
  canStaff = this.session.has('staff.manage');
  canCash = this.session.has('cash.manage');
  tabs = ([
    { key: 'timesheets', label: 'Timesheets', icon: 'bi-clock', perm: 'staff.manage' }, { key: 'schedule', label: 'Schedule', icon: 'bi-calendar-week', perm: 'staff.manage' },
    { key: 'tips', label: 'Tips', icon: 'bi-piggy-bank', perm: 'staff.manage' }, { key: 'performance', label: 'Performance', icon: 'bi-graph-up', perm: 'staff.manage' },
    { key: 'drawers', label: 'Cash drawers', icon: 'bi-safe', perm: 'cash.manage' }, { key: 'settings', label: 'Settings', icon: 'bi-gear', perm: 'staff.manage' },
  ] as { key: Tab; label: string; icon: string; perm: string }[]).filter((t) => this.session.has(t.perm));
  tab = signal<Tab>(this.tabs[0]?.key ?? 'timesheets');
  start = ''; end = '';
  fmtH = hours;
  dlabel = DRAWER_LABEL;
  drawerKinds = Object.keys(DRAWER_LABEL) as DrawerKind[];
  sheet = signal<Timesheet | null>(null);
  tipsRep = signal<TipReport | null>(null);
  perf = signal<PerformanceRow[]>([]);
  drawers = signal<Drawer[]>([]);
  overShort = signal<OverShortRow[]>([]);
  drawer = signal<Drawer | null>(null);
  employees = signal<Employee[]>([]);
  shifts = signal<Shift[]>([]);
  week = signal(mondayOf(new Date()));
  days = computed(() => Array.from({ length: 7 }, (_, i) => { const d = new Date(this.week()); d.setDate(d.getDate() + i); return d; }));
  drafts = computed(() => this.shifts().filter((s) => !s.published).length);
  settings = signal<StaffSettings | null>(null);
  floatDollars = 200;
  forceCount = 0;
  entryForm: { id?: string; employee_id: string; in: string; out: string; break: number; tips: number; note: string } | null = null;
  shiftForm: { id?: string; employee_id: string; start: string; end: string; position: string; notes: string; published: boolean } | null = null;

  private route = inject(ActivatedRoute);

  constructor() {
    const want = this.route.snapshot.queryParamMap.get('tab') as Tab | null;
    if (want && this.tabs.some((t) => t.key === want)) this.tab.set(want);
    this.route.queryParamMap.subscribe((m) => { const t = m.get('tab') as Tab | null; if (t && t !== this.tab() && this.tabs.some((x) => x.key === t)) this.go(t); });
    effect(() => { const id = this.ctx.location()?.id; if (id) untracked(() => { this.loadEmployees(id); this.go(this.tab()); }); });
  }

  private loc() { return this.ctx.location()?.id ?? ''; }
  private range() { return { start: this.start || null, end: this.end || null }; }
  weight(roleId: string) { return this.settings()?.tip_role_weights[roleId] ?? 1; }
  reload() { this.go(this.tab()); }

  async loadEmployees(loc: string) {
    if (!this.session.has('employees.manage') && !this.canStaff) return;
    try { this.employees.set((await this.api.get<Employee[]>('/employees')).filter((e) => e.is_active && e.location_ids.includes(loc))); } catch { /* list optional */ }
  }

  async go(t: Tab) {
    this.tab.set(t);
    const loc = this.loc(); if (!loc) return;
    try {
      if (t === 'timesheets') this.sheet.set(await this.api.get<Timesheet>('/staff/timesheets', { location_id: loc, ...this.range() }));
      if (t === 'tips') this.tipsRep.set(await this.api.get<TipReport>('/staff/tips', { location_id: loc, ...this.range() }));
      if (t === 'performance') this.perf.set(await this.api.get<PerformanceRow[]>('/staff/performance', { location_id: loc, ...this.range() }));
      if (t === 'schedule') await this.loadShifts();
      if (t === 'drawers') {
        const end = this.end ? new Date(this.end + 'T00:00') : new Date(Date.now() + 86400000);
        const start = this.start ? new Date(this.start + 'T00:00') : new Date(end.getTime() - 15 * 86400000);
        const [d, o] = await Promise.all([
          this.api.get<Drawer[]>('/cash-drawers', { location_id: loc, start: start.toISOString(), end: end.toISOString() }),
          this.api.get<OverShortRow[]>('/cash-drawers/over-short', { location_id: loc, start: start.toISOString(), end: end.toISOString() })]);
        this.drawers.set(d); this.overShort.set(o);
      }
      if (t === 'settings') {
        const st = await this.api.get<StaffSettings>(`/locations/${loc}/staff-settings`);
        this.floatDollars = st.default_float_cents / 100;
        this.settings.set({ ...st, tip_role_weights: { ...st.tip_role_weights } });
      }
    } catch (e) { this.toasts.error(e); }
  }

  // ----- timesheets -----
  newEntry() { this.entryForm = { employee_id: this.employees()[0]?.id ?? '', in: '', out: '', break: 0, tips: 0, note: '' }; }
  editEntry(e: TimeEntry) { this.entryForm = { id: e.id, employee_id: e.employee_id, in: localInput(e.clock_in_at), out: localInput(e.clock_out_at), break: 0, tips: e.declared_cash_tips_cents / 100, note: e.note ?? '' }; }
  async saveEntry() {
    const f = this.entryForm!;
    const inAt = new Date(f.in).toISOString(); const outAt = f.out ? new Date(f.out).toISOString() : null;
    try {
      if (f.id) await this.api.patch(`/staff/time-entries/${f.id}`, { clock_in_at: inAt, clock_out_at: outAt, declared_cash_tips_cents: toCents(f.tips), note: f.note || null });
      else await this.api.post('/staff/time-entries', { employee_id: f.employee_id, location_id: this.loc(), clock_in_at: inAt, clock_out_at: outAt, unpaid_break_minutes: f.break || 0, declared_cash_tips_cents: toCents(f.tips), note: f.note || null });
      this.entryForm = null; this.reload();
    } catch (e) { this.toasts.error(e); }
  }
  async deleteEntry(id: string) { if (!confirm('Delete this clock entry?')) return; try { await this.api.delete(`/staff/time-entries/${id}`); this.entryForm = null; this.reload(); } catch (e) { this.toasts.error(e); } }

  // ----- schedule -----
  async loadShifts() {
    const end = new Date(this.week()); end.setDate(end.getDate() + 7);
    this.shifts.set(await this.api.get<Shift[]>('/staff/shifts', { location_id: this.loc(), start: this.week().toISOString(), end: end.toISOString() }));
  }
  shiftWeek(days: number) { const d = new Date(this.week()); d.setDate(d.getDate() + days); this.week.set(d); this.loadShifts().catch((e) => this.toasts.error(e)); }
  shiftsFor(empId: string, day: Date) { return this.shifts().filter((s) => s.employee_id === empId && new Date(s.starts_at).toDateString() === day.toDateString()); }
  newShift(day: Date, empId?: string) {
    const s = new Date(day); s.setHours(11, 0, 0, 0); const e = new Date(day); e.setHours(17, 0, 0, 0);
    this.shiftForm = { employee_id: empId ?? this.employees()[0]?.id ?? '', start: localInput(s.toISOString()), end: localInput(e.toISOString()), position: '', notes: '', published: false };
  }
  editShift(s: Shift) { this.shiftForm = { id: s.id, employee_id: s.employee_id, start: localInput(s.starts_at), end: localInput(s.ends_at), position: s.position ?? '', notes: s.notes ?? '', published: s.published }; }
  async saveShift() {
    const f = this.shiftForm!;
    const body = { employee_id: f.employee_id, location_id: this.loc(), starts_at: new Date(f.start).toISOString(), ends_at: new Date(f.end).toISOString(), position: f.position || null, notes: f.notes || null, published: f.published };
    try {
      if (f.id) await this.api.patch(`/staff/shifts/${f.id}`, body); else await this.api.post('/staff/shifts', body);
      this.shiftForm = null; await this.loadShifts();
    } catch (e) { this.toasts.error(e); }
  }
  async deleteShift(id: string) { try { await this.api.delete(`/staff/shifts/${id}`); this.shiftForm = null; await this.loadShifts(); } catch (e) { this.toasts.error(e); } }
  async publish() {
    const end = new Date(this.week()); end.setDate(end.getDate() + 7);
    try { this.shifts.set(await this.api.post<Shift[]>('/staff/shifts/publish', { location_id: this.loc(), start: this.week().toISOString(), end: end.toISOString() })); this.toasts.success('Schedule published'); } catch (e) { this.toasts.error(e); }
  }

  // ----- drawers / settings -----
  async forceClose(d: Drawer) {
    try { this.drawer.set(await this.api.post<Drawer>(`/cash-drawers/${d.id}/close`, { counted_cents: toCents(this.forceCount), notes: 'Closed from the back office' })); this.reload(); } catch (e) { this.toasts.error(e); }
  }
  async saveSettings() {
    const { location_id: _, ...body } = this.settings()!;
    try { await this.api.put(`/locations/${this.loc()}/staff-settings`, { ...body, default_float_cents: toCents(this.floatDollars) }); this.toasts.success('Settings saved'); } catch (e) { this.toasts.error(e); }
  }
}
