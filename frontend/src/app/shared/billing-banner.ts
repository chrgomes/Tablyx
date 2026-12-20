import { Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Me } from '../core/models';

/** Phase 8b: trial days left, past due, or read-only (new orders are refused; open orders, reports and exports still
 *  work). Shown at the top of the back office and the POS. `link` adds a button to the Billing page (owners). */
@Component({
  selector: 'app-billing-banner',
  imports: [RouterLink],
  template: `
    @if (view(); as v) {
      <div class="alert rounded-0 border-0 border-bottom mb-0 py-2 px-3 d-flex align-items-center gap-2 small" [class]="v.cls"
           role="status" data-testid="billing-banner" [attr.data-state]="v.state">
        <i class="bi" [class]="v.icon"></i>
        <span class="me-auto">{{ v.text }}</span>
        @if (link()) { <a class="btn btn-sm" [class]="v.btn" routerLink="/admin/billing" data-testid="billing-banner-link">{{ v.action }}</a> }
      </div>
    }`,
})
export class BillingBanner {
  me = input<Me | null>(null);
  link = input(false);
  /** Staff screens (POS): only problems, not the trial countdown. */
  quiet = input(false);

  view = computed(() => {
    const b = this.me()?.billing;
    if (!b) return null;
    const days = b.days_left ?? 0;
    const plural = days === 1 ? 'day' : 'days';
    switch (b.state) {
      case 'trialing':
        if (this.quiet()) return null;
        return { state: b.state, cls: 'alert-info', icon: 'bi-hourglass-split', btn: 'btn-brand', action: 'Choose a plan',
                 text: `Free trial: ${days} ${plural} left.` };
      case 'past_due':
        return { state: b.state, cls: 'alert-warning', icon: 'bi-exclamation-triangle', btn: 'btn-warning', action: 'Pay now',
                 text: b.reason === 'period_ended'
                   ? `Your paid period has ended. Pay your Tablyx invoice within ${days} ${plural} to keep taking orders.`
                   : `A payment did not go through. Update your payment details within ${days} ${plural} to keep taking orders.` };
      case 'read_only':
        return { state: b.state, cls: 'alert-danger', icon: 'bi-lock', btn: 'btn-danger', action: 'Reactivate',
                 text: `${b.message ?? 'This account is read-only.'} Open orders can still be finished; reports and exports still work.` };
      default:
        return null;  // active and beta: nothing to show
    }
  });
}
