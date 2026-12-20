import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { PlatformSession } from '../../core/platform-session';
import { Toasts } from '../../shared/toast';
import { FeedbackRow } from '../platform-models';

/** Feedback sent with the "Send feedback" button in the restaurant apps (Phase 8a.1). */
@Component({
  selector: 'app-platform-feedback',
  imports: [FormsModule, DatePipe, RouterLink],
  template: `
    <div class="d-flex align-items-center mb-3"><h1 class="h4 mb-0 me-auto">Feedback</h1>
      <div class="form-check form-switch mb-0"><input class="form-check-input" type="checkbox" id="fo" [(ngModel)]="onlyOpen" (change)="load()">
        <label class="form-check-label" for="fo">Only not handled</label></div></div>
    <div class="list-group" data-testid="feedback">
      @for (f of rows(); track f.id) {
        <div class="list-group-item" [class.bg-light]="f.handled_at" [attr.data-feedback]="f.id">
          <div class="d-flex align-items-start gap-2">
            <div class="me-auto">
              <a class="fw-semibold text-brand" [routerLink]="['/platform/tenants', f.tenant_id]">{{ f.tenant_name }}</a>
              <span class="small text-secondary"> · {{ f.author_name }} · {{ f.app === 'pos' ? 'POS' : 'Admin' }}@if (f.page) { · {{ f.page }} } · {{ f.created_at | date: 'short' }}</span>
              <p class="mb-0 mt-1" style="white-space: pre-wrap">{{ f.message }}</p>
            </div>
            @if (f.handled_at) { <span class="small text-success text-nowrap"><i class="bi bi-check2"></i> {{ f.handled_by_name }}</span> }
            @else if (session.can('tenants.notes')) { <button class="btn btn-sm btn-outline-success text-nowrap" (click)="handled(f)">Mark handled</button> }
          </div>
        </div>
      } @empty { <div class="list-group-item text-secondary small">{{ onlyOpen ? 'Nothing waiting.' : 'No feedback yet.' }}</div> }
    </div>`,
})
export class FeedbackPage {
  session = inject(PlatformSession);
  private api = inject(Api).platform;
  private toasts = inject(Toasts);
  rows = signal<FeedbackRow[]>([]);
  onlyOpen = true;

  constructor() { void this.load(); }
  async load() {
    try { this.rows.set(await this.api.get<FeedbackRow[]>('/platform/feedback', { open: this.onlyOpen || null })); }
    catch (e) { this.toasts.error(e); }
  }
  async handled(f: FeedbackRow) {
    try { await this.api.post(`/platform/tenants/${f.tenant_id}/feedback/${f.id}/handled`); this.toasts.success('Marked handled'); await this.load(); }
    catch (e) { this.toasts.error(e); }
  }
}
