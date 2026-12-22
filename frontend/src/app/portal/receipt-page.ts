import { Component, inject, signal } from '@angular/core';
import { ActivatedRoute } from '@angular/router';
import { Api, toApiError } from '../core/api';
import { Receipt } from '../core/models';
import { receiptFromFragment } from '../core/receipt-link';
import { ReceiptView } from '../shared/receipt-view';

/** What GET /public/receipts/{code} returns: a receipt without internal ids, staff or card details. */
type PublicReceipt = Omit<Receipt, 'order' | 'payments' | 'discount_reason' | 'balance_due_cents'> & {
  order: { number: number; opened_at: string; closed_at: string | null; customer_name: string | null; dine_option: 'here' | 'to_go' | null };
  payments: { method: Receipt['payments'][number]['method']; amount_cents: number; tendered_cents: number | null; change_cents: number | null;
    rounding_cents: number; cash_cents: number | null; refunded_cents: number }[];
};

/** The customer's copy of a receipt from a QR code (sales made offline). The receipt in the link shows at once;
 *  once the sale has uploaded, Tablyx's own copy replaces it. */
@Component({
  selector: 'app-receipt-page',
  imports: [ReceiptView],
  template: `
    <div class="min-vh-100 bg-body-tertiary py-4 px-2">
      <div class="mx-auto" style="max-width: 420px">
        @if (receipt(); as r) {
          @if (confirmed()) {
            <div class="alert alert-success py-2 small" data-test="receipt-confirmed"><i class="bi bi-patch-check me-1"></i>Receipt on file with {{ r.business.name }}.</div>
          } @else if (checked()) {
            <div class="alert alert-secondary py-2 small" data-test="receipt-pending"><i class="bi bi-cloud-slash me-1"></i>This receipt was made while {{ r.business.name }} was offline.
              Keep this link: it shows the copy on file once their till is back online.</div>
          }
          <div class="bg-white shadow-sm rounded p-3 d-flex justify-content-center" data-test="receipt"><app-receipt-view [receipt]="r" /></div>
          <div class="d-flex gap-2 justify-content-center mt-3 no-print">
            <button class="btn btn-outline-secondary" (click)="print()"><i class="bi bi-printer me-1"></i>Print or save as PDF</button>
          </div>
        } @else if (checked()) {
          <div class="text-center py-5" data-test="receipt-missing"><i class="bi bi-receipt display-4 text-secondary"></i>
            <h1 class="h5 mt-2">Receipt not found</h1>
            <p class="text-secondary">If you just paid, the till may still be offline. Try this link again later.</p></div>
        } @else { <div class="text-center py-5"><span class="spinner-border"></span></div> }
      </div>
    </div>`,
  styles: `@media print { .no-print, .alert { display: none !important; } .bg-body-tertiary { background: #fff !important; } .shadow-sm { box-shadow: none !important; } }`,
})
export class ReceiptPage {
  private api = inject(Api).anon;
  private route = inject(ActivatedRoute);
  receipt = signal<Receipt | null>(null);
  confirmed = signal(false);
  checked = signal(false);

  async ngOnInit() {
    document.title = 'Receipt';
    this.receipt.set(receiptFromFragment(this.route.snapshot.fragment ?? ''));
    try {
      const r = await this.api.get<PublicReceipt>(`/public/receipts/${encodeURIComponent(this.route.snapshot.paramMap.get('token') ?? '')}`);
      this.receipt.set(toReceipt(r));
      this.confirmed.set(true);
    } catch (e) {
      if (toApiError(e).status !== 404 && toApiError(e).status !== 0) console.warn('receipt lookup failed', toApiError(e).message);
    } finally {
      this.checked.set(true);
    }
  }

  print() { window.print(); }
}

function toReceipt(r: PublicReceipt): Receipt {
  return {
    ...r, discount_reason: null, balance_due_cents: 0,
    order: { ...r.order, id: '', channel: 'takeout', status: 'closed', guest_count: null, table_id: null },
    payments: r.payments.map((p) => ({ ...p, tip_cents: 0, card_brand: null, card_last4: null, card_network: null, wallet: null,
      entry_mode: null, receipt: null, split_label: null, at: r.order.closed_at ?? r.order.opened_at })),
  };
}
