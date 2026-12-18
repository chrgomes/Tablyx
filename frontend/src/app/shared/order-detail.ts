import { DatePipe } from '@angular/common';
import { Component, input } from '@angular/core';
import { Order } from '../core/models';
import { MoneyPipe } from './money';

@Component({
  selector: 'app-order-detail',
  imports: [MoneyPipe, DatePipe],
  template: `
    @let o = order();
    <div class="d-flex flex-wrap gap-3 small text-secondary mb-2">
      <span>{{ o.channel === 'dine_in' ? 'Dine-in' : 'Takeout' }}</span><span>Opened {{ o.opened_at | date: 'short' }}</span>
      @if (o.guest_count) { <span>{{ o.guest_count }} guests</span> } @if (o.customer_name) { <span>{{ o.customer_name }}</span> }
      <span class="text-uppercase">{{ o.status }} · {{ o.payment_status }}</span>
    </div>
    <table class="table table-sm">
      <tbody>
        @for (i of o.items; track i.id) {
          <tr [class.text-decoration-line-through]="i.status === 'voided'" [class.text-secondary]="i.status === 'voided'">
            <td>{{ i.quantity }}×</td>
            <td>{{ i.name }}@if (i.variant_name) { ({{ i.variant_name }}) }
              @for (m of i.modifiers; track m.id) { <div class="small text-secondary">+ {{ m.name }}</div> }
              @if (i.notes) { <div class="small fst-italic">“{{ i.notes }}”</div> }
              @if (i.void_reason) { <div class="small text-danger">Void: {{ i.void_reason }}</div> }</td>
            <td class="text-end">{{ i.line_total_cents | money }}</td>
          </tr>
        }
      </tbody>
      <tfoot class="small">
        <tr><td></td><td>Subtotal</td><td class="text-end">{{ o.subtotal_cents | money }}</td></tr>
        @if (o.discount_cents) { <tr><td></td><td>Discount ({{ o.discount_reason }})</td><td class="text-end">−{{ o.discount_cents | money }}</td></tr> }
        @for (t of o.taxes; track t.name) { <tr><td></td><td>{{ t.name }} {{ +t.rate_percent }}%</td><td class="text-end">{{ t.amount_cents | money }}</td></tr> }
        <tr class="fw-bold fs-6"><td></td><td>Total</td><td class="text-end">{{ o.total_cents | money }}</td></tr>
      </tfoot>
    </table>
    @if (o.notes) { <p class="small"><strong>Notes:</strong> {{ o.notes }}</p> }
    @if (o.void_reason) { <p class="small text-danger"><strong>Voided:</strong> {{ o.void_reason }}</p> }`,
})
export class OrderDetail { order = input.required<Order>(); }
