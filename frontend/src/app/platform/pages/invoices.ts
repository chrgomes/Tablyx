import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { INVOICE_BADGE, PlatformInvoice } from '../platform-models';

/** Tablyx invoices across all restaurants (Phase 8b): by hand (e-transfer, cheque) and from Stripe. Payments are
 *  recorded on each restaurant's page. */
@Component({
  selector: 'app-platform-invoices',
  imports: [DatePipe, MoneyPipe, FormsModule, RouterLink],
  template: `
    <div class="d-flex flex-wrap align-items-center gap-2 mb-3">
      <h1 class="h4 mb-0 me-auto">Invoices</h1>
      <select class="form-select w-auto" [(ngModel)]="status" (change)="load()" aria-label="Status" data-testid="invoice-filter">
        <option value="">All</option><option value="open">Open</option><option value="paid">Paid</option><option value="void">Void</option>
        <option value="uncollectible">Uncollectible</option></select>
    </div>
    @if (rows().length) {
      <div class="small text-secondary mb-2">{{ rows().length }} invoice{{ rows().length === 1 ? '' : 's' }} · open total {{ openTotal() | money }}</div>
    }
    <div class="card"><div class="table-responsive">
      <table class="table table-sm align-middle mb-0" data-testid="platform-invoices">
        <thead class="small text-secondary"><tr><th>Number</th><th>Restaurant</th><th>Period</th><th class="text-end">Subtotal</th>
          <th class="text-end">Tax</th><th class="text-end">Total</th><th>Status</th><th>Paid</th></tr></thead>
        <tbody>
          @for (i of rows(); track i.id) {
            <tr [attr.data-invoice]="i.number">
              <td class="text-nowrap">{{ i.number }}</td>
              <td><a class="text-brand" [routerLink]="['/platform/tenants', i.tenant_id]">{{ i.tenant_name }}</a></td>
              <td class="small text-nowrap">{{ i.period_start | date: 'mediumDate' }} – {{ i.period_end | date: 'mediumDate' }}</td>
              <td class="text-end">{{ i.subtotal_cents | money }}</td>
              <td class="text-end">{{ i.tax_cents | money }}</td>
              <td class="text-end fw-semibold">{{ i.total_cents | money }}</td>
              <td><span class="badge text-capitalize" [class]="badge[i.status]">{{ i.status }}</span></td>
              <td class="small">@if (i.paid_at) { {{ i.paid_at | date: 'mediumDate' }} · {{ i.paid_via === 'stripe' ? 'Stripe' : i.payment_method }} }
                @if (i.reference) { <div class="text-secondary">{{ i.reference }}</div> }</td>
            </tr>
          } @empty { <tr><td colspan="8" class="text-secondary">{{ loading() ? 'Loading…' : 'No invoices.' }}</td></tr> }
        </tbody>
      </table>
    </div></div>`,
})
export class PlatformInvoicesPage {
  private api = inject(Api).platform;
  private toasts = inject(Toasts);
  rows = signal<PlatformInvoice[]>([]);
  loading = signal(true);
  status = '';
  badge = INVOICE_BADGE;
  openTotal = () => this.rows().filter((i) => i.status === 'open').reduce((s, i) => s + i.total_cents, 0);

  constructor() { void this.load(); }

  async load() {
    this.loading.set(true);
    try { this.rows.set(await this.api.get<PlatformInvoice[]>('/platform/invoices', { status: this.status || null })); }
    catch (e) { this.toasts.error(e); } finally { this.loading.set(false); }
  }
}
