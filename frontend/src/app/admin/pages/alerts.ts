import { DatePipe } from '@angular/common';
import { Component, effect, inject, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { AlertEvent, kpiText } from '../../core/analytics';
import { Api } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

/** KPI alerts (Phase 7c): what the alert rules fired, open or resolved, and who acknowledged them. A rule fires once
 * per breach; its alert resolves by itself when the figure is back within the alert level. */
@Component({
  selector: 'app-alerts',
  imports: [FormsModule, DatePipe, RouterLink],
  template: `
    <div class="d-flex flex-wrap align-items-center gap-2 mb-3">
      <h1 class="h3 mb-0 me-auto">Alerts</h1>
      <select class="form-select form-select-sm w-auto" [ngModel]="status()" (ngModelChange)="status.set($event)" aria-label="Show">
        <option value="open">Open</option><option value="unacknowledged">Not acknowledged</option><option value="all">All</option>
      </select>
      <select class="form-select form-select-sm w-auto" [ngModel]="where()" (ngModelChange)="where.set($event)" aria-label="Locations">
        <option value="current">{{ ctx.location()?.name }}</option>
        @if (ctx.locations().length > 1) { <option value="all">All my locations</option> }
      </select>
      @if (canManage) { <a class="btn btn-sm btn-outline-secondary" routerLink="/admin/analytics-settings" [queryParams]="{ tab: 'alerts' }"><i class="bi bi-sliders me-1"></i>Alert rules</a> }
    </div>
    @if (loading()) { <div class="spinner-border spinner-border-sm"></div> }
    <div class="list-group" data-testid="alerts">
      @for (a of rows(); track a.id) {
        <div class="list-group-item" [attr.data-alert]="a.id">
          <div class="d-flex gap-2 align-items-start">
            <i class="bi fs-5" [class]="icon(a.severity)"></i>
            <div class="me-auto">
              <div>{{ a.message }}</div>
              <div class="small text-secondary">
                {{ a.rule_name }} · {{ a.scope === 'live' ? 'live' : 'day close' }} · fired {{ a.fired_at | date: 'EEE MMM d, h:mm a' }}
                @if (a.last_value !== null && a.last_value !== a.value) { · latest {{ fmt(a.last_value, a) }} }
                @if (a.resolved_at) { · <span class="text-success">back within the alert level {{ a.resolved_at | date: 'MMM d, h:mm a' }}</span> }
                @if (a.acknowledged_at) { · acknowledged by {{ a.acknowledged_by || 'someone' }} {{ a.acknowledged_at | date: 'MMM d, h:mm a' }} }
              </div>
            </div>
            @if (!a.acknowledged_at) { <button class="btn btn-sm btn-outline-primary text-nowrap" (click)="ack(a)">Acknowledge</button> }
          </div>
        </div>
      } @empty {
        <div class="list-group-item text-secondary small"><i class="bi bi-check-circle text-success me-1"></i>No alerts.
          @if (canManage) { Set alert levels under <a routerLink="/admin/analytics-settings" [queryParams]="{ tab: 'alerts' }">Analytics settings</a>. }</div>
      }
    </div>`,
})
export class AlertsPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  ctx = inject(AdminContext);
  canManage = inject(AdminSession).has('analytics.manage');
  status = signal<'open' | 'unacknowledged' | 'all'>('open');
  where = signal<'current' | 'all'>('current');
  rows = signal<AlertEvent[]>([]);
  loading = signal(false);

  constructor() {
    effect(() => {
      const q = { status: this.status(), location_id: this.where() === 'current' ? this.ctx.location()?.id ?? null : null };
      if (this.where() === 'current' && !q.location_id) return;
      untracked(() => void this.load(q));
    });
  }

  private async load(q: Record<string, string | null>) {
    this.loading.set(true);
    try { this.rows.set(await this.api.get<AlertEvent[]>('/analytics/alerts', q)); } catch (e) { this.toasts.error(e); } finally { this.loading.set(false); }
  }

  async ack(a: AlertEvent) {
    try {
      await this.api.post(`/analytics/alerts/${a.id}/acknowledge`);
      this.rows.update((r) => r.map((x) => x.id === a.id ? { ...x, acknowledged_at: new Date().toISOString(), acknowledged_by: 'you' } : x)
        .filter((x) => this.status() !== 'unacknowledged' || !x.acknowledged_at));
    } catch (e) { this.toasts.error(e); }
  }

  icon(s: string) { return s === 'critical' ? 'bi-exclamation-octagon-fill text-danger' : s === 'warning' ? 'bi-exclamation-triangle-fill text-warning' : 'bi-info-circle text-primary'; }
  fmt(v: number | null, a: AlertEvent) { return kpiText(v, a.unit); }
}
