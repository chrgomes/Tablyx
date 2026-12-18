import { DecimalPipe } from '@angular/common';
import { Component, effect, inject, signal } from '@angular/core';
import { Api } from '../../core/api';
import { KitchenPerformance, PerfRow, minutesSeconds } from '../../core/models';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

type Period = 'today' | 'yesterday' | '7d' | '30d';

/** Ticket times (fired → bumped) for completed kitchen tickets. */
@Component({
  selector: 'app-kitchen-performance',
  imports: [DecimalPipe],
  template: `
    <div class="d-flex flex-wrap align-items-center gap-2 mb-3">
      <h1 class="h3 me-auto mb-0">Kitchen performance · {{ ctx.location()?.name }}</h1>
      <div class="btn-group">
        @for (p of periods; track p.key) {
          <button class="btn" [class]="period() === p.key ? 'btn-primary' : 'btn-outline-primary'" (click)="setPeriod(p.key)">{{ p.label }}</button>
        }
      </div>
    </div>
    @if (data(); as d) {
      <div class="row g-3 mb-4">
        <div class="col-6 col-lg"><div class="card h-100"><div class="card-body">
          <div class="text-secondary small">Tickets completed</div><div class="fs-3 fw-semibold" data-test="perf-tickets">{{ d.total.tickets }}</div>
          <div class="small text-secondary">{{ d.total.items }} items</div></div></div></div>
        <div class="col-6 col-lg"><div class="card h-100"><div class="card-body">
          <div class="text-secondary small">Average ticket time</div><div class="fs-3 fw-semibold">{{ mmss(d.total.avg_seconds) }}</div>
          <div class="small text-secondary">fired to done</div></div></div></div>
        <div class="col-6 col-lg"><div class="card h-100"><div class="card-body">
          <div class="text-secondary small">90% done within</div><div class="fs-3 fw-semibold">{{ mmss(d.total.p90_seconds) }}</div></div></div></div>
        <div class="col-6 col-lg"><div class="card h-100"><div class="card-body">
          <div class="text-secondary small">Late (over {{ d.late_after_minutes }} min)</div>
          <div class="fs-3 fw-semibold" [class.text-danger]="d.total.late > 0">{{ d.total.late }}
            @if (d.total.tickets) { <span class="fs-6 text-secondary">({{ 100 * d.total.late / d.total.tickets | number: '1.0-0' }}%)</span> }</div></div></div></div>
        <div class="col-12 col-lg"><div class="card h-100"><div class="card-body">
          <div class="text-secondary small">Open right now</div><div class="fs-3 fw-semibold">{{ d.open_tickets }}</div>
          <div class="small" [class.text-danger]="d.open_late" [class.text-secondary]="!d.open_late">{{ d.open_late }} running late</div></div></div></div>
      </div>
      <div class="row g-3">
        <div class="col-lg-6">
          <div class="card mb-3"><div class="card-header fw-semibold">By station</div>
            <div class="table-responsive"><table class="table table-sm align-middle mb-0">
              <thead><tr><th>Station</th><th class="text-end">Tickets</th><th class="text-end">Avg</th><th class="text-end">90%</th><th class="text-end">Late</th></tr></thead>
              <tbody>@for (r of d.stations; track r.key) { <tr>
                <td>{{ r.label }}</td><td class="text-end">{{ r.tickets }}</td><td class="text-end">{{ mmss(r.avg_seconds) }}</td>
                <td class="text-end">{{ mmss(r.p90_seconds) }}</td><td class="text-end" [class.text-danger]="r.late">{{ r.late }}</td></tr>
              } @empty { <tr><td colspan="5" class="text-secondary text-center py-3">No completed tickets in this period</td></tr> }</tbody>
            </table></div></div>
          <div class="card"><div class="card-header fw-semibold">Most-ordered items</div>
            <div class="table-responsive"><table class="table table-sm align-middle mb-0">
              <thead><tr><th>Item</th><th class="text-end">Qty</th><th class="text-end">Avg ticket time</th><th class="text-end">Late tickets</th></tr></thead>
              <tbody>@for (r of d.products; track r.key) { <tr>
                <td>{{ r.label }}</td><td class="text-end">{{ r.items }}</td><td class="text-end">{{ mmss(r.avg_seconds) }}</td>
                <td class="text-end" [class.text-danger]="r.late">{{ r.late }}</td></tr>
              } @empty { <tr><td colspan="4" class="text-secondary text-center py-3">—</td></tr> }</tbody>
            </table></div></div>
        </div>
        <div class="col-lg-6">
          <div class="card"><div class="card-header fw-semibold">By hour fired</div>
            <div class="table-responsive"><table class="table table-sm align-middle mb-0">
              <thead><tr><th>Hour</th><th class="text-end">Tickets</th><th class="text-end">Avg</th><th class="text-end">90%</th><th class="text-end">Late</th></tr></thead>
              <tbody>@for (r of d.hours; track r.key) { <tr [class.table-warning]="isBusiest(r)">
                <td>{{ r.label }}</td><td class="text-end">{{ r.tickets }}</td><td class="text-end">{{ mmss(r.avg_seconds) }}</td>
                <td class="text-end">{{ mmss(r.p90_seconds) }}</td><td class="text-end" [class.text-danger]="r.late">{{ r.late }}</td></tr>
              } @empty { <tr><td colspan="5" class="text-secondary text-center py-3">—</td></tr> }</tbody>
            </table></div>
            <div class="card-footer small text-secondary">Highlighted: busiest hour. Times are in the location's time zone.</div></div>
        </div>
      </div>
    } @else { <div class="text-center p-5"><span class="spinner-border"></span></div> }`,
})
export class KitchenPerformancePage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  ctx = inject(AdminContext);
  periods: { key: Period; label: string }[] = [
    { key: 'today', label: 'Today' }, { key: 'yesterday', label: 'Yesterday' }, { key: '7d', label: '7 days' }, { key: '30d', label: '30 days' },
  ];
  period = signal<Period>('today');
  data = signal<KitchenPerformance | null>(null);
  mmss = minutesSeconds;

  constructor() {
    effect(() => { const loc = this.ctx.location(); const p = this.period(); if (loc) this.load(loc.id, p); });
  }

  setPeriod(p: Period) { this.period.set(p); }

  isBusiest(r: PerfRow) {
    const hours = this.data()?.hours ?? [];
    return hours.length > 1 && r.tickets === Math.max(...hours.map((h) => h.tickets));
  }

  private async load(locationId: string, p: Period) {
    // Periods use this browser's midnight; the API reports hours in the location's time zone.
    const start = new Date(); start.setHours(0, 0, 0, 0);
    let since = start, until: Date | undefined;
    if (p === 'yesterday') { since = new Date(start.getTime() - 86_400_000); until = start; }
    if (p === '7d') since = new Date(start.getTime() - 6 * 86_400_000);
    if (p === '30d') since = new Date(start.getTime() - 29 * 86_400_000);
    try {
      this.data.set(await this.api.get<KitchenPerformance>('/kitchen/performance', {
        location_id: locationId, since: since.toISOString(), until: until?.toISOString(),
      }));
    } catch (e) { this.toasts.error(e); }
  }
}
