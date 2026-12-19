import { DatePipe, JsonPipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { Toasts } from '../../shared/toast';
import { AuditRow } from '../platform-models';

/** Everything platform staff did: sign-ins, views of a restaurant, plan and status changes. Append-only. */
@Component({
  selector: 'app-platform-audit',
  imports: [FormsModule, DatePipe, JsonPipe, RouterLink],
  template: `
    <h1 class="h4 mb-3">Platform audit log</h1>
    <form class="row g-2 mb-3" (ngSubmit)="load()">
      <div class="col-md-4"><input class="form-control" name="action" [(ngModel)]="action" placeholder="Action, e.g. platform.plan_changed" aria-label="Action"></div>
      <div class="col-auto"><button class="btn btn-outline-brand">Filter</button></div>
    </form>
    <div class="card"><div class="table-responsive"><table class="table table-sm small align-middle mb-0" data-testid="platform-audit">
      <thead class="text-secondary"><tr><th>When</th><th>Who</th><th>What</th><th>Restaurant</th><th>Reason</th><th>Details</th><th>IP</th></tr></thead>
      <tbody>
        @for (a of rows(); track a.id) {
          <tr><td class="text-nowrap">{{ a.created_at | date: 'short' }}</td><td>{{ a.actor_name }}</td>
            <td><a role="button" class="text-reset" (click)="filter(a.action)">{{ a.action }}</a></td>
            <td>@if (a.tenant_id) { <a class="text-brand" [routerLink]="['/platform/tenants', a.tenant_id]">{{ a.tenant_name ?? 'restaurant' }}</a> }</td>
            <td>{{ a.reason }}</td><td class="text-secondary"><code class="small">{{ a.data ? (a.data | json) : '' }}</code></td><td>{{ a.ip_address }}</td></tr>
        } @empty { <tr><td colspan="7" class="text-secondary">No entries.</td></tr> }
      </tbody></table></div></div>
    @if (rows().length >= 100) { <button class="btn btn-sm btn-outline-secondary mt-2" (click)="more()">Older</button> }`,
})
export class PlatformAuditPage {
  private api = inject(Api).platform;
  private toasts = inject(Toasts);
  rows = signal<AuditRow[]>([]);
  action = '';

  constructor() { void this.load(); }
  filter(a: string) { this.action = a; void this.load(); }
  async load() {
    try { this.rows.set(await this.api.get<AuditRow[]>('/platform/audit', { action: this.action.trim() })); } catch (e) { this.toasts.error(e); }
  }
  async more() {
    const last = this.rows().at(-1);
    try { const older = await this.api.get<AuditRow[]>('/platform/audit', { action: this.action.trim(), before: last?.created_at });
      this.rows.update((r) => [...r, ...older]); } catch (e) { this.toasts.error(e); }
  }
}
