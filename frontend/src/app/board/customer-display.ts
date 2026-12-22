import { Component, DestroyRef, OnDestroy, OnInit, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api, toApiError } from '../core/api';
import { LiveEvents } from '../core/live-events';
import { MoneyPipe } from '../shared/money';

interface DisplayLine { name: string; variant_name: string | null; quantity: number; modifiers: string[]; line_total_cents: number; }
interface DisplayOrder {
  order_number: number; customer_name: string | null; items: DisplayLine[]; subtotal_cents: number; discount_cents: number;
  taxes: { name: string; amount_cents: number }[]; tax_cents: number; tip_cents: number; total_cents: number; paid_cents: number; balance_cents: number;
}
interface DisplayState {
  restaurant_name: string; location_name: string; paired: boolean; pos_name: string | null;
  stage: 'idle' | 'order' | 'paying' | 'done'; order: DisplayOrder | null; change_cents: number; server_time: string;
}

/** The customer display at the counter (cafés): the order a POS terminal is working on, its total, then a thank-you.
 *  Runs on a device registered as a Customer display and paired with a POS, or in a second window on the POS. */
@Component({
  selector: 'app-customer-display',
  imports: [RouterLink, MoneyPipe],
  template: `
    @if (state() === 'ready' && s(); as d) {
      <div class="cd vh-100 d-flex flex-column">
        <header class="px-4 py-3 d-flex align-items-center border-bottom">
          <div class="h3 mb-0 fw-semibold me-auto">{{ d.restaurant_name }}</div>
          @if (d.order && d.stage !== 'done') { <div class="fs-5 text-secondary" data-test="cd-number">Order #{{ d.order.order_number }}@if (d.order.customer_name) { · {{ d.order.customer_name }} }</div> }
        </header>
        @if (!d.paired) {
          <div class="flex-grow-1 d-flex align-items-center justify-content-center text-center p-4" data-test="cd-unpaired">
            <div><i class="bi bi-link-45deg display-3 text-secondary"></i>
              <h1 class="h3 mt-2">Not paired with a POS terminal</h1>
              <p class="text-secondary">In the back office, <strong>Devices</strong>: choose the POS terminal this screen shows.</p></div>
          </div>
        } @else if (d.stage === 'done' && d.order) {
          <div class="flex-grow-1 d-flex align-items-center justify-content-center text-center p-4" data-test="cd-done">
            <div><i class="bi bi-heart-fill display-2 text-danger"></i>
              <h1 class="display-5 fw-semibold mt-3">Thank you{{ d.order.customer_name ? ', ' + d.order.customer_name : '' }}!</h1>
              @if (d.change_cents) { <p class="display-6 mt-3" data-test="cd-change">Your change: <strong>{{ d.change_cents | money }}</strong></p> }
              <p class="fs-4 text-secondary mt-3">Order #{{ d.order.order_number }}</p></div>
          </div>
        } @else if (d.order && d.order.items.length) {
          <div class="flex-grow-1 d-flex min-h-0">
            <section class="col-7 p-4 overflow-auto" data-test="cd-items">
              @for (i of d.order.items; track $index) {
                <div class="d-flex fs-4 py-2 border-bottom">
                  <span class="me-3 text-secondary">{{ i.quantity }}×</span>
                  <span class="me-auto">{{ i.name }}@if (i.variant_name) { <span class="text-secondary"> · {{ i.variant_name }}</span> }
                    @if (i.modifiers.length) { <div class="fs-6 text-secondary">{{ i.modifiers.join(', ') }}</div> }</span>
                  <span>{{ i.line_total_cents | money }}</span>
                </div>
              }
            </section>
            <aside class="col-5 p-4 bg-body-tertiary d-flex flex-column border-start">
              <dl class="row fs-5 mb-0">
                <dt class="col-7 fw-normal">Subtotal</dt><dd class="col-5 text-end">{{ d.order.subtotal_cents | money }}</dd>
                @if (d.order.discount_cents) { <dt class="col-7 fw-normal">Discount</dt><dd class="col-5 text-end">−{{ d.order.discount_cents | money }}</dd> }
                @for (t of d.order.taxes; track t.name) { <dt class="col-7 fw-normal">{{ t.name }}</dt><dd class="col-5 text-end">{{ t.amount_cents | money }}</dd> }
                @if (d.order.tip_cents) { <dt class="col-7 fw-normal">Tip</dt><dd class="col-5 text-end">{{ d.order.tip_cents | money }}</dd> }
              </dl>
              <div class="d-flex display-6 fw-semibold border-top pt-3 mt-2"><span class="me-auto">Total</span><span data-test="cd-total">{{ d.order.total_cents + d.order.tip_cents | money }}</span></div>
              @if (d.order.paid_cents && d.order.balance_cents) { <div class="d-flex fs-4 mt-2"><span class="me-auto">Still to pay</span><span>{{ d.order.balance_cents | money }}</span></div> }
              @if (d.stage === 'paying') {
                <div class="alert alert-primary fs-4 mt-auto mb-0 text-center" data-test="cd-paying"><i class="bi bi-credit-card me-2"></i>Ready for payment</div>
              }
            </aside>
          </div>
        } @else {
          <div class="flex-grow-1 d-flex align-items-center justify-content-center text-center p-4" data-test="cd-idle">
            <div><i class="bi bi-cup-hot display-1 text-secondary"></i>
              <h1 class="display-5 fw-semibold mt-3">Welcome to {{ d.restaurant_name }}</h1>
              <p class="fs-4 text-secondary">{{ d.location_name }}</p></div>
          </div>
        }
      </div>
    } @else if (state() === 'loading') {
      <div class="vh-100 d-flex align-items-center justify-content-center"><span class="spinner-border"></span></div>
    } @else {
      <div class="vh-100 d-flex align-items-center justify-content-center bg-dark text-light p-3 text-center">
        <div style="max-width: 480px">
          <i class="bi bi-person-video2 display-4 text-secondary"></i>
          <h1 class="h4 mt-2">{{ state() === 'offline' ? 'Cannot reach the server' : 'This screen is not a registered customer display' }}</h1>
          @if (state() !== 'offline') {
            <p class="text-secondary">Register it in the back office under <strong>Devices → Register this device</strong> as a <strong>Customer display</strong>, then pair it with a POS terminal.</p>
            <a class="btn btn-outline-light" routerLink="/admin/devices">Back office</a>
          }
        </div>
      </div>
    }`,
  styles: `
    :host { display: block; cursor: none; }
    .cd { background: var(--bs-body-bg); }
    .min-h-0 { min-height: 0; }
  `,
})
export class CustomerDisplayPage implements OnInit, OnDestroy {
  private api = inject(Api).anon;
  private live = inject(LiveEvents);
  private destroyRef = inject(DestroyRef);
  state = signal<'loading' | 'ready' | 'unregistered' | 'offline'>('loading');
  s = signal<DisplayState | null>(null);
  private doneTimer: ReturnType<typeof setTimeout> | undefined;

  ngOnInit() {
    this.load();
    this.live.on('display', () => this.load(), this.destroyRef, 10_000);
    this.live.on('orders', () => this.load(), this.destroyRef, 60_000);  // payments taken elsewhere
  }
  ngOnDestroy() { clearTimeout(this.doneTimer); }

  async load() {
    try {
      const d = await this.api.get<DisplayState>('/display/current');
      this.s.set(d);
      this.state.set('ready');
      clearTimeout(this.doneTimer);
      if (d.stage === 'done') this.doneTimer = setTimeout(() => this.load(), 31_000);  // back to the welcome screen
    } catch (e) {
      const err = toApiError(e);
      if (err.status === 401 || err.status === 403) this.state.set('unregistered');
      else if (this.state() !== 'ready') this.state.set('offline');
    }
  }
}
