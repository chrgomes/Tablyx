import { DatePipe } from '@angular/common';
import { Component, computed, inject, input, signal } from '@angular/core';
import { Api } from '../../core/api';
import { PlatformSession } from '../../core/platform-session';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { SupportGrant, UsageDay } from '../platform-models';

/** Tenant page (Phase 8c): the restaurant's support grant with "Open support view", and the nightly usage trend. */
@Component({
  selector: 'app-tenant-support',
  imports: [DatePipe, MoneyPipe],
  template: `
    <div class="card mb-3" data-testid="tenant-support"><div class="card-header bg-white fw-semibold">Support access</div>
      <div class="card-body small">
        @if (grant(); as g) {
          <p class="mb-2"><span class="badge text-bg-warning me-1">Granted</span> by {{ g.granted_by_name }} until
            <strong>{{ g.until | date: 'medium' }}</strong>.</p>
          @if (g.note) { <p class="mb-2"><i class="bi bi-chat-left-text me-1"></i>{{ g.note }}</p> }
          @if (session.can('support.access')) {
            <button class="btn btn-sm btn-brand" (click)="open()" [disabled]="busy()" data-testid="open-support-view">
              <i class="bi bi-box-arrow-up-right me-1"></i>Open support view (read-only)</button>
            <div class="text-secondary mt-2">Opens in a new tab for up to an hour. Every page you view is listed for the owner.</div>
          }
        } @else {
          <p class="mb-0 text-secondary">Not granted. The owner can grant read-only access for 1, 24 or 72 hours under
            Support access in their back office.</p>
        }
      </div>
    </div>
    <div class="card mb-3"><div class="card-header bg-white fw-semibold">Usage (nightly, last 30 days)</div>
      @if (usage().length) {
        <div class="card-body pb-0">
          <div class="d-flex align-items-end gap-1 mb-1" style="height: 56px" aria-label="Orders per day" data-testid="usage-bars">
            @for (d of usage(); track d.day) {
              <div class="flex-fill bg-brand-2 rounded-top" [style.height.%]="barHeight(d)" [title]="d.day + ': ' + d.orders_day + ' orders'"></div>
            }
          </div>
          <div class="small text-secondary mb-2">Orders per day</div>
        </div>
        @if (latest(); as l) {
          <ul class="list-group list-group-flush small">
            <li class="list-group-item d-flex"><span class="me-auto">Orders, last 30 days</span><strong>{{ l.orders_30d }}</strong></li>
            <li class="list-group-item d-flex"><span class="me-auto">Sales, last 30 days</span><strong>{{ l.sales_30d_cents | money }}</strong></li>
            <li class="list-group-item d-flex"><span class="me-auto">Locations · devices · staff</span><strong>{{ l.locations }} · {{ l.devices }} · {{ l.staff }}</strong></li>
            <li class="list-group-item d-flex"><span class="me-auto">Last staff sign-in</span><span>{{ (l.last_sign_in_at | date: 'medium') ?? '—' }}</span></li>
          </ul>
        }
      } @else { <div class="card-body small text-secondary">No nightly counts yet: the first ones are taken after midnight (UTC).</div> }
    </div>`,
})
export class TenantSupportCard {
  session = inject(PlatformSession);
  private api = inject(Api).platform;
  private toasts = inject(Toasts);
  tenantId = input.required<string>();
  grant = input<SupportGrant | null>(null);
  usage = input<UsageDay[]>([]);
  busy = signal(false);
  latest = computed(() => this.usage().at(-1) ?? null);
  private max = computed(() => Math.max(1, ...this.usage().map((d) => d.orders_day)));
  barHeight(d: UsageDay) { return Math.max(2, Math.round((d.orders_day / this.max()) * 100)); }

  async open() {
    // the tab is opened before the request so pop-up blockers allow it; the token goes in the fragment only
    const tab = window.open('about:blank', '_blank');
    this.busy.set(true);
    try {
      const s = await this.api.post<{ token: string }>(`/platform/support/${this.tenantId()}/session`);
      const url = `/admin/support#token=${encodeURIComponent(s.token)}`;
      if (tab) tab.location.href = url; else window.location.href = url;
    } catch (e) { tab?.close(); this.toasts.error(e); } finally { this.busy.set(false); }
  }
}
