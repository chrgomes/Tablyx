import { DatePipe } from '@angular/common';
import { Component, DestroyRef, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { CateringSummary, stageBadge } from '../../core/catering';
import { Page } from '../../core/models';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

type View = 'upcoming' | 'requests' | 'past';

/** Catering orders: upcoming events, new customer requests and past events. */
@Component({
  selector: 'app-catering',
  imports: [FormsModule, RouterLink, MoneyPipe, DatePipe],
  template: `
    <div class="d-flex align-items-center mb-3 gap-2 flex-wrap">
      <h1 class="h3 me-auto mb-0">Catering <small class="text-secondary fs-6">{{ ctx.location()?.name }}</small></h1>
      <a class="btn btn-outline-secondary" routerLink="/admin/catering/production"><i class="bi bi-calendar-week me-1"></i>Production</a>
      <a class="btn btn-outline-secondary" routerLink="/admin/catering/setup"><i class="bi bi-gear me-1"></i>Packages & settings</a>
      <a class="btn btn-primary" routerLink="/admin/catering/new" data-test="new-catering"><i class="bi bi-plus-lg me-1"></i>New catering order</a>
    </div>
    <div class="d-flex gap-2 mb-3 flex-wrap">
      <div class="btn-group">
        @for (v of views; track v.key) {
          <button class="btn" [class]="view() === v.key ? 'btn-primary' : 'btn-outline-primary'" (click)="view.set(v.key); load()">{{ v.label }}</button>
        }
      </div>
      <input class="form-control w-auto ms-auto" placeholder="Name, company or #" [(ngModel)]="q" (keyup.enter)="load()" name="q" aria-label="Search">
    </div>
    <div class="card"><div class="table-responsive">
      <table class="table table-hover align-middle mb-0">
        <thead><tr><th>#</th><th>Event</th><th>Customer</th><th class="text-center">Guests</th><th>Status</th><th class="text-end">Total</th><th class="text-end">Balance</th></tr></thead>
        <tbody>
          @for (e of page().items; track e.id) {
            <tr role="button" (click)="router.navigate(['/admin/catering', e.id])" [attr.data-test]="'event-' + e.order_number">
              <td class="fw-semibold">{{ e.order_number }}</td>
              <td><div class="fw-semibold">{{ e.serve_at | date: 'EEE MMM d, h:mm a' }}</div>
                <div class="small text-secondary">{{ e.event_name || 'Catering' }} · <i class="bi" [class]="e.fulfillment === 'delivery' ? 'bi-truck' : 'bi-bag'"></i> {{ e.fulfillment }}</div></td>
              <td>{{ e.contact_name }} @if (e.company) { <div class="small text-secondary">{{ e.company }}</div> }</td>
              <td class="text-center">{{ e.guest_count }}</td>
              <td><span class="badge" [class]="badge(e.stage).cls">{{ badge(e.stage).label }}</span>
                @if (e.source === 'online' && e.status === 'draft') { <span class="badge text-bg-warning ms-1">New request</span> }
                @if (e.overdue) { <span class="badge text-bg-danger ms-1">Balance overdue</span> }</td>
              <td class="text-end">{{ e.total_cents | money }}</td>
              <td class="text-end" [class.text-danger]="e.overdue">{{ e.balance_cents | money }}
                @if (e.deposit_due_cents > 0 && e.status === 'accepted') { <div class="small text-secondary">deposit {{ e.deposit_due_cents | money }}</div> }</td>
            </tr>
          } @empty { <tr><td colspan="7" class="text-center text-secondary py-4">{{ empty() }}</td></tr> }
        </tbody>
      </table>
    </div></div>
    <div class="small text-secondary mt-2">{{ page().total }} catering orders</div>`,
})
export class CateringPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  router = inject(Router);
  ctx = inject(AdminContext);
  views: { key: View; label: string }[] = [{ key: 'upcoming', label: 'Upcoming' }, { key: 'requests', label: 'Requests' }, { key: 'past', label: 'Past & cancelled' }];
  view = signal<View>('upcoming');
  page = signal<Page<CateringSummary>>({ items: [], total: 0 });
  q = '';
  badge = stageBadge;

  constructor() {
    effect(() => { if (this.ctx.location()) this.load(); });
    const t = setInterval(() => this.load(), 60_000);
    inject(DestroyRef).onDestroy(() => clearInterval(t));
  }
  empty() { return { upcoming: 'No upcoming catering', requests: 'No new requests', past: 'Nothing yet' }[this.view()]; }
  async load() {
    const loc = this.ctx.location(); if (!loc) return;
    try { this.page.set(await this.api.get<Page<CateringSummary>>('/catering/events', { location_id: loc.id, view: this.view(), q: this.q, limit: 200 })); }
    catch (e) { this.toasts.error(e); }
  }
}
