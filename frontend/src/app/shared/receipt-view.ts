import { DatePipe } from '@angular/common';
import { Component, input } from '@angular/core';
import { Receipt, paymentLabel } from '../core/models';
import { MoneyPipe } from './money';

/** A customer receipt laid out for 80 mm thermal paper or a browser print. Shows the business
 * registration numbers CRA requires on GST/HST receipts and the EMV fields card networks require. */
@Component({
  selector: 'app-receipt-view',
  imports: [MoneyPipe, DatePipe],
  styles: `
    .receipt { width: 80mm; max-width: 100%; margin: 0 auto; font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 12px; color: #000; background: #fff; padding: 12px; }
    .row2 { display: flex; } .row2 > :first-child { flex: 1; padding-right: 8px; }
    hr { border-top: 1px dashed #000; opacity: 1; margin: 6px 0; }
    .center { text-align: center; } .big { font-size: 15px; font-weight: 700; }`,
  template: `
    @if (receipt(); as r) {
      <div class="receipt" data-test="receipt">
        <div class="center big">{{ r.business.name }}</div>
        @if (r.business.legal_name && r.business.legal_name !== r.business.name) { <div class="center">{{ r.business.legal_name }}</div> }
        @for (line of r.business.address; track line) { <div class="center">{{ line }}</div> }
        @if (r.business.phone) { <div class="center">{{ r.business.phone }}</div> }
        @if (r.header) { <div class="center mt-1">{{ r.header }}</div> }
        <hr>
        <div class="row2"><span>Order #{{ r.order.number }} · {{ r.order.channel === 'dine_in' ? 'Dine in' : r.order.dine_option === 'here' ? 'Eat here' : r.order.dine_option === 'to_go' ? 'To go' : 'Takeout' }}@if (r.order.customer_name) { · {{ r.order.customer_name }} }</span><span>{{ (r.order.closed_at ?? r.order.opened_at) | date: 'short' }}</span></div>
        <hr>
        @for (i of r.items; track $index) {
          <div class="row2"><span>{{ i.quantity }} {{ i.name }}@if (i.variant_name) { ({{ i.variant_name }}) }</span><span>{{ i.line_total_cents | money }}</span></div>
          @if (i.modifiers.length) { <div class="ps-3">{{ i.modifiers.join(', ') }}</div> }
        }
        <hr>
        <div class="row2"><span>Subtotal</span><span>{{ r.subtotal_cents | money }}</span></div>
        @if (r.discount_cents) { <div class="row2"><span>Discount @if (r.discount_reason) { ({{ r.discount_reason }}) }</span><span>-{{ r.discount_cents | money }}</span></div> }
        @for (t of r.taxes; track t.name) { <div class="row2"><span>{{ t.name }} {{ +t.rate_percent }}%</span><span>{{ t.amount_cents | money }}</span></div> }
        <div class="row2 big"><span>TOTAL</span><span>{{ r.total_cents | money }}</span></div>
        @if (r.tip_cents) { <div class="row2"><span>Tip</span><span>{{ r.tip_cents | money }}</span></div> }
        <hr>
        @for (p of r.payments; track $index) {
          <div class="row2"><span>{{ label(p) }} @if (p.split_label) { ({{ p.split_label }}) }</span><span>{{ p.amount_cents + p.tip_cents | money }}</span></div>
          @if (p.method === 'cash' && p.rounding_cents) {
            <div class="row2 ps-3"><span>Cash rounding</span><span>{{ p.rounding_cents > 0 ? '+' : '-' }}{{ abs(p.rounding_cents) | money }}</span></div>
            <div class="row2 ps-3"><span>Cash total</span><span>{{ p.amount_cents + p.tip_cents + p.rounding_cents | money }}</span></div>
          }
          @if (p.method === 'cash' && p.change_cents) {
            <div class="row2 ps-3"><span>Cash tendered</span><span>{{ p.tendered_cents | money }}</span></div>
            <div class="row2 ps-3"><span>Change</span><span>{{ p.change_cents | money }}</span></div>
          }
          @if (p.receipt; as e) {
            <div class="ps-3">
              @if (e['application_preferred_name']) { <div>{{ e['application_preferred_name'] }}</div> }
              @if (e['dedicated_file_name']) { <div>AID: {{ e['dedicated_file_name'] }}</div> }
              @if (e['authorization_code']) { <div>Auth: {{ e['authorization_code'] }}</div> }
              @if (e['account_type']) { <div>Account: {{ e['account_type'] }}</div> }
              @if (p.entry_mode) { <div>Entry: {{ p.entry_mode.replace('_', ' ') }}</div> }
              <div>APPROVED</div>
            </div>
          }
          @if (p.refunded_cents) { <div class="row2 ps-3"><span>Refunded</span><span>-{{ p.refunded_cents | money }}</span></div> }
        }
        @if (r.balance_due_cents > 0 && r.order.status !== 'closed') { <div class="row2 big"><span>BALANCE DUE</span><span>{{ r.balance_due_cents | money }}</span></div> }
        <hr>
        @if (r.business.gst_hst_number) { <div class="center">GST/HST #{{ r.business.gst_hst_number }}</div> }
        @if (r.business.qst_number) { <div class="center">QST #{{ r.business.qst_number }}</div> }
        @if (r.footer) { <div class="center mt-1">{{ r.footer }}</div> }
        <div class="center mt-1">Thank you!</div>
      </div>
    }`,
})
export class ReceiptView {
  abs = Math.abs;
  receipt = input<Receipt | null>(null);
  label = paymentLabel;
}
