import { DatePipe } from '@angular/common';
import { Component, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { Toasts } from '../../shared/toast';

interface Grant {
  id: string; granted_by_name: string | null; hours: number; until: string; note: string | null; created_at: string;
  ended_at: string | null; ended_by_name: string | null; active: boolean;
}
interface View {
  id: string; action: string; grant_id: string | null; page: string | null; path: string | null; staff: string | null;
  created_at: string; first_at: string; reads: string[];
}
interface SupportPage { active: Grant | null; grants: Grant[]; views: View[]; hours_options: number[]; }

/** Settings -> Support access (Phase 8c): the owner lets Tablyx support look at the account, read-only, for 1, 24 or
 *  72 hours, sees every page support viewed, and can end access at any time. */
@Component({
  selector: 'app-support-access',
  imports: [DatePipe, FormsModule],
  template: `
    <h1 class="h4 mb-1">Support access</h1>
    <p class="text-secondary mb-3">Let Tablyx support look at your account to help with a question. Support can only read:
      nothing can be changed, and every page they view is listed below. Access ends on its own, or when you end it.</p>
    @if (page(); as p) {
      <div class="row g-3 mb-4">
        <div class="col-lg-6">
          <div class="card h-100"><div class="card-body" data-testid="support-status">
            @if (p.active; as g) {
              <div class="d-flex align-items-start">
                <div class="me-auto">
                  <span class="badge text-bg-warning mb-2">Support access is on</span>
                  <div>Until <strong>{{ g.until | date: 'medium' }}</strong></div>
                  <div class="small text-secondary">Granted by {{ g.granted_by_name }} on {{ g.created_at | date: 'medium' }}</div>
                  @if (g.note) { <div class="small mt-1"><i class="bi bi-chat-left-text me-1"></i>{{ g.note }}</div> }
                </div>
                <button class="btn btn-outline-danger" (click)="end(g)" [disabled]="busy()" data-testid="end-access">End access now</button>
              </div>
            } @else {
              <span class="badge text-bg-secondary mb-2">Off</span>
              <p class="mb-0">Tablyx support can see only your company name, plan, account status, usage counts and invoices.</p>
            }
          </div></div>
        </div>
        <div class="col-lg-6">
          <form class="card h-100" (ngSubmit)="grant()"><div class="card-body">
            <h2 class="h6">{{ p.active ? 'Replace with a new grant' : 'Grant access' }}</h2>
            <div class="mb-2"><div class="btn-group" role="group" aria-label="How long">
              @for (h of p.hours_options; track h) {
                <input type="radio" class="btn-check" name="hours" [id]="'h' + h" [value]="h" [(ngModel)]="hours">
                <label class="btn btn-outline-secondary" [for]="'h' + h">{{ h === 1 ? '1 hour' : h + ' hours' }}</label>
              }
            </div></div>
            <label class="form-label small mb-1" for="sa-note">Note for support (optional)</label>
            <input id="sa-note" class="form-control mb-2" name="note" maxlength="500" [(ngModel)]="note"
                   placeholder="What should support look at?">
            <button class="btn btn-brand" [disabled]="busy()" data-testid="grant-access">
              <i class="bi bi-life-preserver me-1"></i>Grant read-only access</button>
          </div></form>
        </div>
      </div>

      <h2 class="h5">What support viewed</h2>
      @if (p.views.length) {
        <div class="table-responsive mb-4"><table class="table table-sm align-middle" data-testid="support-views">
          <thead><tr><th>When</th><th>Who</th><th>Page</th><th>Data read</th></tr></thead>
          <tbody>
            @for (v of p.views; track v.id) {
              <tr><td class="text-nowrap align-top">{{ v.first_at | date: 'medium' }}</td><td class="align-top">{{ v.staff }}</td>
                @if (v.action === 'support.session_started') { <td colspan="2"><em>Opened a support view</em></td> }
                @else {
                  <td class="align-top">{{ pageName(v.page) }}</td>
                  <td class="small">@for (r of v.reads; track r) { <code class="me-2 text-nowrap d-inline-block">{{ r }}</code> }</td>
                }</tr>
            }
          </tbody>
        </table></div>
      } @else { <p class="text-secondary">Nothing yet.</p> }

      <h2 class="h5">Grants</h2>
      @if (p.grants.length) {
        <div class="table-responsive"><table class="table table-sm align-middle">
          <thead><tr><th>Granted</th><th>By</th><th>Length</th><th>Until</th><th>Note</th><th>Status</th></tr></thead>
          <tbody>
            @for (g of p.grants; track g.id) {
              <tr><td class="text-nowrap">{{ g.created_at | date: 'medium' }}</td><td>{{ g.granted_by_name }}</td>
                <td>{{ g.hours }} h</td><td class="text-nowrap">{{ g.until | date: 'medium' }}</td><td>{{ g.note }}</td>
                <td>@if (g.active) { <span class="badge text-bg-warning">Active</span> }
                    @else if (g.ended_at) { <span class="small text-secondary">Ended {{ g.ended_at | date: 'short' }} by {{ g.ended_by_name }}</span> }
                    @else { <span class="small text-secondary">Expired</span> }</td></tr>
            }
          </tbody>
        </table></div>
      } @else { <p class="text-secondary">Support access has never been granted.</p> }
    } @else { <div class="text-center p-5"><span class="spinner-border"></span></div> }`,
})
export class SupportAccessPage implements OnInit {
  private api = inject(Api);
  private toasts = inject(Toasts);
  page = signal<SupportPage | null>(null);
  busy = signal(false);
  hours = 24;
  note = '';

  ngOnInit() { this.load(); }

  /** "/admin/kitchen-performance" -> "Kitchen performance"; "/admin" -> "Today". */
  pageName(page: string | null): string {
    if (!page) return 'Other';
    const rest = page.replace(/^\/admin\/?/, '').split('/')[0];
    if (!rest) return 'Today';
    const name = rest.replace(/-/g, ' ');
    return name.charAt(0).toUpperCase() + name.slice(1);
  }

  async load() {
    try { this.page.set(await this.api.admin.get<SupportPage>('/support-access')); } catch (e) { this.toasts.error(e); }
  }

  async grant() {
    this.busy.set(true);
    try {
      await this.api.admin.post('/support-access', { hours: Number(this.hours), note: this.note.trim() || null });
      this.note = '';
      this.toasts.success('Support access granted');
      await this.load();
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  async end(g: Grant) {
    this.busy.set(true);
    try {
      await this.api.admin.post(`/support-access/${g.id}/end`);
      this.toasts.success('Support access ended');
      await this.load();
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
}
