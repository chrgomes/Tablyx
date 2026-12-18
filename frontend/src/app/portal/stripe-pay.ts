import { Component, ElementRef, input, output, signal, viewChild } from '@angular/core';
import type { Stripe, StripeElements } from '@stripe/stripe-js';
import { loadStripe } from '@stripe/stripe-js/pure';  // loads Stripe.js only when a payment form opens
import { MoneyPipe } from '../shared/money';
import { PaymentStart } from './portal-api';

/** Stripe's Payment Element (cards, Apple Pay / Google Pay where the browser supports them). Card details
 *  go straight from the customer's browser to Stripe; this app never sees them. The payment is made on
 *  the restaurant's own connected account. */
@Component({
  selector: 'app-stripe-pay',
  imports: [MoneyPipe],
  template: `
    @if (loadError()) {
      <div class="alert alert-danger">{{ loadError() }}</div>
    } @else {
      <div #el class="mb-3" data-test="payment-element"></div>
      @if (!ready()) { <div class="text-center py-3"><span class="spinner-border spinner-border-sm me-2"></span>Loading secure payment form…</div> }
      @if (error()) { <div class="alert alert-danger py-2 small" role="alert">{{ error() }}</div> }
      <button class="btn btn-lg w-100 btn-success" [disabled]="!ready() || busy()" (click)="pay()" data-test="pay-now">
        @if (busy()) { <span class="spinner-border spinner-border-sm me-2"></span> }Pay {{ payment().amount_cents | money }}</button>
      <p class="small text-secondary text-center mt-2 mb-0"><i class="bi bi-lock-fill me-1"></i>Payments are processed securely by Stripe.</p>
    }`,
})
export class StripePay {
  payment = input.required<PaymentStart>();
  returnUrl = input.required<string>();
  email = input<string | null>(null);
  paid = output<void>();
  el = viewChild<ElementRef<HTMLDivElement>>('el');
  ready = signal(false);
  busy = signal(false);
  error = signal<string | null>(null);
  loadError = signal<string | null>(null);
  private stripe: Stripe | null = null;
  private elements: StripeElements | null = null;

  async ngAfterViewInit() {
    const p = this.payment();
    try {
      this.stripe = await loadStripe(p.publishable_key, { stripeAccount: p.account });
    } catch {
      this.stripe = null;
    }
    if (!this.stripe) { this.loadError.set('The payment form could not load. Check your connection and try again.'); return; }
    this.elements = this.stripe.elements({ clientSecret: p.client_secret, appearance: { theme: 'stripe' } });
    const pe = this.elements.create('payment', { layout: 'tabs', defaultValues: { billingDetails: { email: this.email() ?? undefined } } });
    pe.on('ready', () => this.ready.set(true));
    pe.mount(this.el()!.nativeElement);
  }

  async pay() {
    if (!this.stripe || !this.elements) return;
    this.busy.set(true);
    this.error.set(null);
    const { error } = await this.stripe.confirmPayment({
      elements: this.elements, redirect: 'if_required', confirmParams: { return_url: this.returnUrl() },
    });
    this.busy.set(false);
    if (error) this.error.set(error.message ?? 'The payment did not go through.');
    else this.paid.emit();
  }
}
