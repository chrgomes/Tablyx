import { Component, OnDestroy, OnInit, computed, inject, input, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api, toApiError } from '../core/api';
import { Order, Payment, PaymentResult, PosPaymentConfig, SplitShare } from '../core/models';
import { Modal } from '../shared/modal';
import { MoneyPipe, cashRound, toCents } from '../shared/money';
import { Toasts } from '../shared/toast';

type Step = 'amount' | 'tip' | 'method' | 'cash' | 'card' | 'gift' | 'done';
const POLL_MS = 2000;

/** Take one payment (or one share of a split bill) for an order: amount → tip → cash or card. */
@Component({
  selector: 'app-checkout-dialog',
  imports: [FormsModule, Modal, MoneyPipe],
  styles: `.big { font-size: 2.25rem; font-weight: 700; } .opt { min-height: 64px; } .share.active { outline: 3px solid var(--bs-primary); }`,
  template: `
    <app-modal [title]="title()" size="lg" (closed)="close()">
      @if (!config()) { <div class="text-center p-4"><span class="spinner-border"></span></div> }
      @else {
        @switch (step()) {
          @case ('amount') {
            <div class="text-center mb-3"><div class="text-secondary">Balance due</div><div class="big" data-test="balance">{{ remaining() | money }}</div></div>
            @if (presets().length) {
              <div class="d-grid gap-2 mb-3" [style.grid-template-columns]="'repeat(' + presets().length + ', 1fr)'">
                @for (p of presets(); track p.label) {
                  <button class="btn btn-success opt" (click)="chooseAmount(p.amount_cents, p.label)" [attr.data-test]="'preset-' + $index">
                    <div class="fw-bold">{{ p.label }}</div><div>{{ p.amount_cents | money }}</div></button>
                }
              </div>
            }
            <div class="d-grid gap-2 mb-3" style="grid-template-columns: repeat(4, 1fr)">
              <button class="btn btn-primary opt" (click)="chooseAmount(remaining(), null)">Pay in full</button>
              @for (n of [2, 3, 4]; track n) { <button class="btn btn-outline-primary opt" (click)="split('even', n)">Split {{ n }} ways</button> }
            </div>
            <div class="d-flex gap-2 mb-3">
              <button class="btn btn-outline-secondary flex-fill" (click)="split('seats')"><i class="bi bi-person me-1"></i>By seat</button>
              <div class="input-group flex-fill"><span class="input-group-text">$</span>
                <input class="form-control" type="number" min="0.01" step="0.01" [(ngModel)]="custom" placeholder="Other amount" aria-label="Other amount">
                <button class="btn btn-outline-primary" [disabled]="!((custom ?? 0) > 0)" (click)="chooseAmount(toCents(custom), null)">Pay</button></div>
            </div>
            @if (shares().length) {
              <div class="list-group">
                @for (s of shares(); track s.label) {
                  <button class="list-group-item list-group-item-action d-flex share" (click)="chooseAmount(s.amount_cents, s.label)" [disabled]="!s.amount_cents">
                    <span class="me-auto">{{ s.label }}</span><strong>{{ s.amount_cents | money }}</strong></button>
                }
              </div>
            }
          }
          @case ('tip') {
            <div class="text-center mb-3"><div class="text-secondary">{{ label() ?? 'Amount' }}</div><div class="big">{{ amount() | money }}</div>
              <div class="text-secondary">Add a tip?</div></div>
            <div class="d-grid gap-2 mb-3" [style.grid-template-columns]="'repeat(' + (config()!.tip_percentages.length + 1) + ', 1fr)'">
              @for (p of config()!.tip_percentages; track p) {
                <button class="btn btn-outline-primary opt" (click)="chooseTip(pct(p))"><div class="fs-5 fw-bold">{{ p }}%</div><div class="small">{{ pct(p) | money }}</div></button>
              }
              <button class="btn btn-outline-secondary opt" (click)="chooseTip(0)">No tip</button>
            </div>
            @if (config()!.tip_custom_allowed) {
              <div class="input-group"><span class="input-group-text">Custom tip $</span>
                <input class="form-control" type="number" min="0" step="0.01" [(ngModel)]="customTip" aria-label="Custom tip">
                <button class="btn btn-outline-primary" (click)="chooseTip(toCents(customTip))">Add</button></div>
            }
          }
          @case ('method') {
            <div class="text-center mb-3"><div class="text-secondary">{{ label() ?? 'Amount' }} @if (tip()) { + tip {{ tip() | money }} }</div>
              <div class="big" data-test="charge">{{ amount() + tip() | money }}</div></div>
            <div class="row g-3">
              <div class="col-6"><button class="btn btn-success w-100 py-4 fs-4" [disabled]="!config()!.cash_enabled" (click)="startCash()">
                <i class="bi bi-cash-stack d-block fs-1"></i>Cash</button></div>
              <div class="col-6"><button class="btn w-100 py-4 fs-4" [class]="config()!.card_enabled ? 'btn-primary' : 'btn-outline-secondary'" [disabled]="!config()!.card_enabled || busy()" (click)="payCard()">
                <i class="bi bi-credit-card d-block fs-1"></i>Card</button></div>
              @if (!order().gift_card_cents) {
                <div class="col-12"><button class="btn btn-outline-primary w-100 py-2" (click)="startGift()" data-test="pay-gift-card">
                  <i class="bi bi-gift me-1"></i>Gift card</button></div>
              }
            </div>
            @if (!config()!.card_enabled) { <p class="small text-secondary mt-2 mb-0"><i class="bi bi-info-circle me-1"></i>{{ config()!.card_unavailable_reason }}</p> }
            @else if (config()!.readers.length > 1) {
              <div class="mt-3"><label class="form-label small" for="rdr">Card reader</label>
                <select id="rdr" class="form-select" [(ngModel)]="readerId">
                  @for (r of config()!.readers; track r.id) { <option [value]="r.id">{{ r.label }} ({{ r.status }})</option> }</select></div>
            }
          }
          @case ('gift') {
            <div class="text-center mb-3"><div class="text-secondary">{{ label() ?? 'Amount' }}</div><div class="big">{{ amount() | money }}</div>
              @if (tip()) { <div class="small text-warning">The tip of {{ tip() | money }} cannot go on a gift card: it is left off this payment.</div> }</div>
            <label class="form-label" for="gcc">Gift card number</label>
            <div class="input-group input-group-lg mb-2">
              <input id="gcc" class="form-control font-monospace" [(ngModel)]="giftCode" (ngModelChange)="giftBalance.set(null)" name="gcc" autocomplete="off"
                     placeholder="Scan or type the number" data-test="gift-code" (keyup.enter)="checkGift()">
              <button class="btn btn-outline-primary" type="button" [disabled]="!giftCode.trim() || busy()" (click)="checkGift()" data-test="gift-check">Check</button></div>
            @if (giftBalance(); as g) {
              @if (g.status === 'active') {
                <div class="alert alert-info mb-0" data-test="gift-balance">Card ···{{ g.last4 }}: balance <strong>{{ g.balance_cents | money }}</strong>
                  @if (g.balance_cents < amount()) { <div class="small">It pays {{ g.balance_cents | money }}; the rest ({{ amount() - g.balance_cents | money }}) is paid another way.</div> }</div>
              } @else { <div class="alert alert-warning mb-0">Card ···{{ g.last4 }} cannot be used ({{ g.status === 'disabled' ? 'stopped' : 'not found' }}).</div> }
            }
          }
          @case ('cash') {
            <div class="text-center mb-2"><div class="text-secondary">Cash due</div><div class="big" data-test="cash-due">{{ cashDue() | money }}</div>
              @if (cashDue() !== amount() + tip()) { <div class="small text-secondary" data-test="cash-rounding">{{ amount() + tip() | money }} rounded to the nearest 5¢ ({{ cashDue() - amount() - tip() > 0 ? '+' : '−' }}{{ abs(cashDue() - amount() - tip()) }}¢)</div> }</div>
            <div class="d-grid gap-2 mb-3" style="grid-template-columns: repeat(3, 1fr)">
              @for (t of tenderOptions(); track t) { <button class="btn btn-outline-success opt fs-5" [class.active]="tendered === t" (click)="tendered = t">{{ t | money }}</button> }
            </div>
            <div class="input-group mb-3"><span class="input-group-text">Cash received $</span>
              <input class="form-control form-control-lg" type="number" min="0" step="0.01" [ngModel]="tendered / 100" (ngModelChange)="tendered = toCents($event)" aria-label="Cash received"></div>
            <div class="alert text-center fs-4 mb-0" [class]="tendered >= cashDue() ? 'alert-success' : 'alert-warning'">
              @if (tendered >= cashDue()) { Change: <strong data-test="change">{{ tendered - cashDue() | money }}</strong> } @else { Not enough cash }</div>
          }
          @case ('card') {
            @if (payment(); as p) {
              <div class="text-center py-3">
                @if (p.state === 'pending' || p.state === 'processing') {
                  <div class="spinner-border text-primary mb-3" style="width: 3rem; height: 3rem"></div>
                  <div class="fs-4">Ask the customer to tap, insert or swipe</div>
                  <div class="big my-2">{{ p.amount_cents + p.tip_cents | money }}</div>
                  <div class="text-secondary small">on {{ readerName(p.reader_id) }}</div>
                  @if (simulated()) {
                    <div class="border rounded p-2 mt-3 bg-light"><div class="small text-secondary mb-2">Test mode: present a Stripe test card to the simulated reader</div>
                      <div class="d-flex gap-2 justify-content-center">
                        <button class="btn btn-sm btn-outline-primary" (click)="simulate('visa')">Visa</button>
                        <button class="btn btn-sm btn-outline-primary" (click)="simulate('interac')">Interac</button>
                        <button class="btn btn-sm btn-outline-danger" (click)="simulate('declined')">Declined card</button></div></div>
                  }
                } @else {
                  <div class="fs-1 text-danger"><i class="bi bi-x-circle"></i></div>
                  <div class="fs-4">{{ p.state === 'canceled' ? 'Payment cancelled' : 'Payment not completed' }}</div>
                  <div class="text-secondary">{{ p.failure_message }}</div>
                }
              </div>
            }
          }
          @case ('done') {
            @if (payment(); as p) {
              <div class="text-center py-3">
                <div class="fs-1 text-success"><i class="bi bi-check-circle-fill"></i></div>
                <div class="fs-3">{{ p.method === 'card_present' ? 'Approved' : 'Paid' }}</div>
                <div class="text-secondary">{{ p.amount_cents + p.tip_cents | money }} @if (p.method === 'gift_card') { · Gift card ···{{ p.card_last4 }} } @else if (p.card_last4) { · {{ p.card_brand }} •••• {{ p.card_last4 }} }</div>
                @if (giftLeft() !== null) { <div class="small text-secondary" data-test="gift-left">Left on the card: {{ giftLeft() | money }}</div> }
                @if (p.change_cents) { <div class="alert alert-success fs-3 mt-3 mb-0">Change due: <strong data-test="change-due">{{ p.change_cents | money }}</strong></div> }
                @if (order().balance_due_cents > 0) { <div class="mt-3">Still to pay: <strong>{{ order().balance_due_cents | money }}</strong></div> }
              </div>
            }
          }
        }
      }
      <div footer class="d-flex w-100 gap-2">
        @switch (step()) {
          @case ('amount') { <button class="btn btn-secondary ms-auto" (click)="close()">Cancel</button> }
          @case ('tip') { <button class="btn btn-secondary ms-auto" (click)="step.set('amount')">Back</button> }
          @case ('method') { <button class="btn btn-secondary ms-auto" (click)="back()">Back</button> }
          @case ('cash') {
            <button class="btn btn-secondary ms-auto" (click)="step.set('method')">Back</button>
            <button class="btn btn-success btn-lg" [disabled]="busy() || tendered < cashDue()" (click)="payCash()">Take cash</button>
          }
          @case ('gift') {
            <button class="btn btn-secondary ms-auto" (click)="step.set('method')">Back</button>
            <button class="btn btn-primary btn-lg" [disabled]="busy() || giftBalance()?.status !== 'active' || !giftBalance()?.balance_cents" (click)="payGift()" data-test="gift-pay">
              Pay {{ giftCharge() | money }}</button>
          }
          @case ('card') {
            @if (inFlight()) { <button class="btn btn-outline-danger ms-auto" [disabled]="busy()" (click)="cancelCard()">Cancel payment</button> }
            @else { <button class="btn btn-secondary ms-auto" (click)="step.set('method')">Try another way</button>
              <button class="btn btn-primary" (click)="payCard()">Try card again</button> }
          }
          @case ('done') {
            <button class="btn btn-outline-secondary me-auto" (click)="receipt.emit(order().id)"><i class="bi bi-printer me-1"></i>Receipt</button>
            @if (order().balance_due_cents > 0) { <button class="btn btn-primary btn-lg" (click)="next()">Next payment</button> }
            @else { <button class="btn btn-primary btn-lg" (click)="finish()">Done</button> }
          }
        }
      </div>
    </app-modal>`,
})
export class CheckoutDialog implements OnInit, OnDestroy {
  private api = inject(Api).pos;
  private toasts = inject(Toasts);
  order = input.required<Order>();
  changed = output<Order>();
  closed = output<void>();
  finished = output<void>();
  receipt = output<string>();
  paid = output<Payment>();  // each payment taken (the customer display shows the change)
  /** Quick amounts shown first (catering: the deposit, the balance). */
  presets = input<{ label: string; amount_cents: number }[]>([]);
  /** Skip the tip step (catering deposits and balances). */
  noTip = input(false);

  toCents = toCents;
  config = signal<PosPaymentConfig | null>(null);
  step = signal<Step>('amount');
  amount = signal(0);
  tip = signal(0);
  label = signal<string | null>(null);
  shares = signal<SplitShare[]>([]);
  payment = signal<Payment | null>(null);
  busy = signal(false);
  custom: number | null = null;
  customTip: number | null = null;
  tendered = 0;
  readerId: string | null = null;
  giftCode = '';
  giftBalance = signal<{ last4: string; status: string; balance_cents: number } | null>(null);
  giftLeft = signal<number | null>(null);
  giftCharge = computed(() => Math.min(this.amount(), this.giftBalance()?.balance_cents ?? 0));
  private payKey = crypto.randomUUID();
  private timer: ReturnType<typeof setTimeout> | null = null;

  remaining = computed(() => this.order().balance_due_cents);
  inFlight = computed(() => ['pending', 'processing'].includes(this.payment()?.state ?? ''));
  simulated = computed(() => !!this.config()?.test_mode && !!this.config()?.readers.find((r) => r.id === this.payment()?.reader_id)?.is_simulated);
  title = computed(() => `Payment · Order #${this.order().order_number}`);
  cashDue = computed(() => cashRound(this.amount() + this.tip()));
  abs = Math.abs;
  tenderOptions = computed(() => {
    const due = this.cashDue();
    const opts = new Set<number>([due]);
    for (const step of [500, 1000, 2000, 5000, 10000]) opts.add(Math.ceil(due / step) * step);
    return [...opts].sort((a, b) => a - b).slice(0, 6);
  });

  async ngOnInit() {
    try {
      const c = await this.api.get<PosPaymentConfig>('/pos/payments/config');
      this.readerId = c.default_reader_id ?? c.readers[0]?.id ?? null;
      this.config.set(c);
    } catch (e) { this.toasts.error(e); this.closed.emit(); }
  }
  ngOnDestroy() { this.stopPolling(); }

  pct(p: number) { return Math.round((this.amount() * p) / 100); }
  readerName(id: string | null) { return this.config()?.readers.find((r) => r.id === id)?.label ?? 'the card reader'; }

  async split(mode: 'even' | 'seats', ways?: number) {
    try {
      const res = await this.api.post<{ shares: SplitShare[] }>(`/orders/${this.order().id}/split`, { mode, ways: ways ?? null });
      this.shares.set(res.shares);
    } catch (e) { this.toasts.error(e); }
  }
  chooseAmount(cents: number, label: string | null) {
    if (cents <= 0) return;
    if (cents > this.remaining()) { this.toasts.show('That is more than the balance due', 'warning'); return; }
    this.amount.set(cents); this.label.set(label); this.tip.set(0);
    this.step.set(this.config()!.tips_enabled && !this.noTip() ? 'tip' : 'method');
  }
  chooseTip(cents: number) {
    if (cents < 0 || cents > this.amount()) { this.toasts.show('Tip cannot be more than the amount', 'warning'); return; }
    this.tip.set(cents);
    this.tendered = cashRound(this.amount() + cents);
    this.step.set('method');
  }
  startCash() { if (this.tendered < this.cashDue()) this.tendered = this.cashDue(); this.step.set('cash'); }
  back() { this.step.set(this.config()!.tips_enabled ? 'tip' : 'amount'); }

  private body(method: 'cash' | 'card_present') {
    return { client_payment_id: this.payKey, method, amount_cents: this.amount(), tip_cents: this.tip(),
      split_label: this.label(), tendered_cents: method === 'cash' ? this.tendered : null,
      reader_id: method === 'card_present' ? this.readerId : null };
  }
  private apply(res: PaymentResult) {
    this.payment.set(res.payment);
    this.paid.emit(res.payment);
    this.changed.emit(res.order);
  }

  startGift() { this.giftCode = ''; this.giftBalance.set(null); this.step.set('gift'); }

  async checkGift() {
    if (!this.giftCode.trim()) return;
    this.busy.set(true);
    try { this.giftBalance.set(await this.api.post('/pos/gift-cards/check', { code: this.giftCode })); }
    catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  async payGift() {
    const charge = this.giftCharge(), balance = this.giftBalance()!.balance_cents;
    this.busy.set(true);
    try {
      this.apply(await this.api.post<PaymentResult>(`/orders/${this.order().id}/payments`, {
        client_payment_id: this.payKey, method: 'gift_card', amount_cents: charge, tip_cents: 0,
        split_label: this.label(), gift_card_code: this.giftCode }));
      this.giftLeft.set(balance - charge);
      this.step.set('done');
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  async payCash() {
    this.busy.set(true);
    try { this.apply(await this.api.post<PaymentResult>(`/orders/${this.order().id}/payments`, this.body('cash'))); this.step.set('done'); }
    catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  async payCard() {
    this.busy.set(true);
    this.payKey = crypto.randomUUID(); // each card attempt is a new payment
    try {
      this.apply(await this.api.post<PaymentResult>(`/orders/${this.order().id}/payments`, this.body('card_present')));
      this.step.set('card');
      this.afterCardUpdate();
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  private afterCardUpdate() {
    const p = this.payment();
    if (!p) return;
    if (p.state === 'succeeded') { this.stopPolling(); this.step.set('done'); return; }
    if (p.state === 'pending' || p.state === 'processing') this.poll();
    else this.stopPolling();
  }
  private poll() {
    this.stopPolling();
    this.timer = setTimeout(async () => {
      const p = this.payment();
      if (!p) return;
      try { this.apply(await this.api.post<PaymentResult>(`/payments/${p.id}/sync`)); }
      catch (e) { if (toApiError(e).status !== 0) this.toasts.error(e); }
      this.afterCardUpdate();
    }, POLL_MS);
  }
  private stopPolling() { if (this.timer) { clearTimeout(this.timer); this.timer = null; } }

  async cancelCard() {
    const p = this.payment(); if (!p) return;
    this.busy.set(true);
    this.stopPolling();
    try { this.apply(await this.api.post<PaymentResult>(`/payments/${p.id}/cancel`)); }
    catch (e) { this.toasts.error(e); try { this.apply(await this.api.post<PaymentResult>(`/payments/${p.id}/sync`)); } catch { /* keep last */ } }
    finally { this.busy.set(false); this.afterCardUpdate(); }
  }
  async simulate(card: 'visa' | 'interac' | 'declined') {
    const p = this.payment(); if (!p) return;
    this.stopPolling();
    try { this.apply(await this.api.post<PaymentResult>(`/payments/${p.id}/simulate`, { card })); }
    catch (e) { this.toasts.error(e); }
    this.afterCardUpdate();
  }

  next() {
    this.payment.set(null); this.shares.set([]); this.custom = null; this.customTip = null; this.giftLeft.set(null);
    this.payKey = crypto.randomUUID();
    this.step.set('amount');
  }
  finish() { this.stopPolling(); this.finished.emit(); }
  close() {
    if (this.inFlight()) { this.toasts.show('Cancel the card payment first', 'warning'); return; }
    this.stopPolling();
    this.closed.emit();
  }
}
