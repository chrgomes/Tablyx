import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { Toasts } from '../../shared/toast';
import { SupportGrantRow } from '../platform-models';

/** Support access across restaurants (Phase 8c): which owners have granted read-only access, until when, and how many
 *  pages support viewed under each grant. Support views are opened from the restaurant's page. */
@Component({
  selector: 'app-platform-support',
  imports: [DatePipe, FormsModule, RouterLink],
  template: `
    <div class="d-flex flex-wrap align-items-center gap-2 mb-3">
      <h1 class="h4 mb-0 me-auto">Support access</h1>
      <div class="form-check form-switch mb-0">
        <input class="form-check-input" type="checkbox" id="sa-active" [(ngModel)]="activeOnly" (change)="load()">
        <label class="form-check-label" for="sa-active">Active only</label></div>
    </div>
    <p class="text-secondary small">Owners grant access from Support access in their back office. Without a grant, only
      platform facts (name, plan, status, usage counts, invoices, notes) are visible here.</p>
    <div class="card"><div class="table-responsive">
      <table class="table table-sm align-middle mb-0" data-testid="support-grants">
        <thead class="small text-secondary"><tr><th>Restaurant</th><th>Granted by</th><th>Granted</th><th>Until</th><th>Note</th>
          <th class="text-end">Pages viewed</th><th>Status</th></tr></thead>
        <tbody>
          @for (g of rows(); track g.id) {
            <tr>
              <td><a class="text-brand" [routerLink]="['/platform/tenants', g.tenant_id]">{{ g.tenant_name }}</a></td>
              <td>{{ g.granted_by_name }}</td>
              <td class="small text-nowrap">{{ g.created_at | date: 'short' }}</td>
              <td class="small text-nowrap">{{ g.until | date: 'short' }}</td>
              <td class="small">{{ g.note }}</td>
              <td class="text-end">{{ g.views }}</td>
              <td>@if (g.active) { <span class="badge text-bg-warning">Active</span> }
                  @else if (g.ended_at) { <span class="small text-secondary">Ended by {{ g.ended_by_name }}</span> }
                  @else { <span class="small text-secondary">Expired</span> }</td>
            </tr>
          } @empty { <tr><td colspan="7" class="text-secondary">{{ loading() ? 'Loading…' : 'No grants.' }}</td></tr> }
        </tbody>
      </table>
    </div></div>`,
})
export class PlatformSupportPage {
  private api = inject(Api).platform;
  private toasts = inject(Toasts);
  rows = signal<SupportGrantRow[]>([]);
  loading = signal(true);
  activeOnly = false;

  constructor() { void this.load(); }

  async load() {
    this.loading.set(true);
    try { this.rows.set(await this.api.get<SupportGrantRow[]>('/platform/support/grants', { active: this.activeOnly || null })); }
    catch (e) { this.toasts.error(e); } finally { this.loading.set(false); }
  }
}
