import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { toApiError } from '../core/api';
import { PosMenu, PosProduct } from '../core/models';
import { ItemChoice, ProductDialog } from '../pos/product-dialog';
import { MoneyPipe, toCents } from '../shared/money';
import { Toasts } from '../shared/toast';
import { CartItem, PaymentStart, PortalApi, PublicStore, TrackItem } from './portal-api';
import { StripePay } from './stripe-pay';

interface TableInfo { store: PublicStore; table_label: string; qr_enabled: boolean; mode: 'scan' | 'staff'; session_open: boolean; assistance: boolean; pay_online: boolean; }
interface TableBill {
  order_number: number | null; items: TrackItem[]; subtotal_cents: number; discount_cents: number; tax_cents: number; total_cents: number;
  paid_cents: number; balance_due_cents: number; pending_count: number; fulfillment_status: string | null;
}

/** QR-code table ordering: /t/:token. Guests at the table share one bill; each round goes to the kitchen
 *  (or to the server to send, depending on the restaurant's setting). */
@Component({
  selector: 'app-table-order',
  imports: [FormsModule, MoneyPipe, ProductDialog, StripePay],
  template: `
    @if (fatal()) {
      <div class="vh-100 d-flex align-items-center justify-content-center p-4 text-center">
        <div><i class="bi bi-qr-code display-4 text-secondary"></i><h1 class="h5 mt-2">{{ fatal() }}</h1>
          <button class="btn btn-outline-secondary mt-2" (click)="start()">Try again</button></div>
      </div>
    } @else if (!info()) {
      <div class="vh-100 d-flex align-items-center justify-content-center"><span class="spinner-border"></span></div>
    } @else {
      @let s = info()!.store;
      <div class="min-vh-100 d-flex flex-column" [style.--brand]="s.brand_color || '#0d6efd'">
        <nav class="navbar px-3 sticky-top shadow-sm text-white brand-bar">
          <span class="fw-semibold me-auto">{{ s.name }}</span>
          <span class="badge text-bg-light">Table {{ info()!.table_label }}</span>
        </nav>
        <ul class="nav nav-tabs px-2 pt-2">
          <li class="nav-item"><button class="nav-link" [class.active]="tab() === 'menu'" (click)="tab.set('menu')">Menu</button></li>
          <li class="nav-item"><button class="nav-link" [class.active]="tab() === 'bill'" (click)="tab.set('bill'); loadBill()" data-test="tab-bill">
            Our bill @if (bill()?.total_cents) { <span class="badge text-bg-secondary">{{ bill()!.total_cents | money }}</span> }</button></li>
        </ul>
        <main class="flex-grow-1 container py-3" style="padding-bottom: 96px !important">
          @if (!session()) {
            <div class="text-center py-4">
              <p>Order and pay from your phone. Your server is still here if you need anything.</p>
              @if (waiting()) { <div class="alert alert-info">{{ waiting() }}</div> }
              <button class="btn btn-brand btn-lg" (click)="join()" [disabled]="busy()" data-test="table-start">Start ordering</button>
            </div>
          } @else if (tab() === 'menu') {
            @for (c of categories(); track c.id) {
              <h2 class="h6 mt-3 border-bottom pb-1">{{ c.name }}</h2>
              @for (pid of c.product_ids; track pid) {
                @if (products().get(pid); as prod) {
                  <button class="w-100 text-start btn border mb-2 d-flex" (click)="choose(prod)" [attr.data-test]="'tproduct-' + prod.name">
                    <span class="me-auto"><span class="fw-semibold">{{ prod.name }}</span>
                      @if (prod.description) { <span class="d-block small text-secondary">{{ prod.description }}</span> }</span>
                    <span>{{ (prod.variants.length ? prod.variants[0].price_cents : prod.price_cents) | money }}</span></button>
                }
              }
            }
          } @else {
            @if (bill(); as b) {
              @for (i of b.items; track $index) {
                <div class="d-flex small mb-1"><span class="me-2">{{ i.quantity }}×</span><span class="me-auto">{{ i.name }}
                  @if (i.modifiers.length) { <span class="text-secondary"> · {{ i.modifiers.join(', ') }}</span> }</span><span>{{ i.line_total_cents | money }}</span></div>
              } @empty { <p class="text-secondary">Nothing ordered yet.</p> }
              @if (b.pending_count) { <div class="alert alert-info small py-2">{{ b.pending_count }} item(s) waiting for your server to send to the kitchen.</div> }
              @if (b.items.length) {
                <hr>
                @if (b.discount_cents) { <div class="d-flex small"><span class="me-auto">Discount</span><span>−{{ b.discount_cents | money }}</span></div> }
                <div class="d-flex small"><span class="me-auto">Tax</span><span>{{ b.tax_cents | money }}</span></div>
                <div class="d-flex fw-bold"><span class="me-auto">Total</span><span>{{ b.total_cents | money }}</span></div>
                @if (b.paid_cents) { <div class="d-flex small text-success"><span class="me-auto">Paid</span><span>{{ b.paid_cents | money }}</span></div> }
                @if (b.balance_due_cents > 0 && info()!.pay_online) {
                  @if (pay(); as ps) {
                    <div class="mt-3"><app-stripe-pay [payment]="ps" [returnUrl]="here()" (paid)="paid()" /></div>
                  } @else {
                    <div class="mt-3"><label class="form-label small" for="tip">Tip</label>
                      <div class="d-flex gap-2 flex-wrap mb-2">
                        @for (pct of s.tip_percentages; track pct) {
                          <button class="btn btn-sm" [class]="tipPct() === pct ? 'btn-secondary' : 'btn-outline-secondary'" (click)="tipPct.set(pct); customTip = null">{{ pct }}%</button>
                        }
                        <input id="tip" class="form-control form-control-sm" style="max-width: 100px" type="number" min="0" placeholder="$ other" [(ngModel)]="customTip" (ngModelChange)="tipPct.set(-1)"></div>
                      <input class="form-control form-control-sm mb-2" type="email" placeholder="Email for receipt (optional)" [(ngModel)]="email">
                      <button class="btn btn-success btn-lg w-100" (click)="startPay()" [disabled]="busy()" data-test="table-pay">Pay {{ b.balance_due_cents + tipCents() | money }}</button></div>
                  }
                }
              }
            }
          }
        </main>
        @if (session()) {
          <div class="fixed-bottom bg-body border-top p-2 d-flex gap-2">
            @if (info()!.assistance) {
              <div class="dropup">
                <button class="btn btn-outline-secondary btn-lg" (click)="assistOpen.set(!assistOpen())" aria-label="Call server" data-test="table-assist"><i class="bi bi-bell"></i></button>
                @if (assistOpen()) {
                  <div class="dropdown-menu show" style="bottom: 100%; top: auto">
                    <button class="dropdown-item" (click)="assist('server')">Call my server</button>
                    <button class="dropdown-item" (click)="assist('bill')">Bring the bill</button>
                  </div>
                }
              </div>
            }
            <button class="btn btn-brand btn-lg flex-fill" [disabled]="!cart().length || busy()" (click)="cartOpen.set(true)" data-test="table-cart">
              @if (cart().length) { Review order · {{ cartTotal() | money }} } @else { Add items from the menu }</button>
          </div>
        }
      </div>
      @if (cartOpen()) {
        <div class="modal d-block" tabindex="-1"><div class="modal-dialog modal-dialog-scrollable modal-dialog-centered"><div class="modal-content">
          <div class="modal-header"><h5 class="modal-title">Your order</h5><button class="btn-close" (click)="cartOpen.set(false)" aria-label="Close"></button></div>
          <div class="modal-body">
            @for (i of cart(); track i.key) {
              <div class="d-flex align-items-center mb-2"><div class="me-auto"><div>{{ i.quantity }}× {{ i.name }}</div>
                @if (i.detail) { <div class="small text-secondary">{{ i.detail }}</div> }</div>
                <span class="me-2">{{ i.unit_cents * i.quantity | money }}</span>
                <button class="btn btn-sm btn-outline-danger" (click)="remove(i.key)" aria-label="Remove"><i class="bi bi-trash"></i></button></div>
            }
            <input class="form-control mt-2" placeholder="Your name (optional)" [(ngModel)]="guestName" maxlength="60">
            <p class="small text-secondary mt-2 mb-0">Prices before tax. Added to the table's bill.</p>
          </div>
          <div class="modal-footer"><button class="btn btn-brand btn-lg w-100" (click)="send()" [disabled]="busy()" data-test="table-send">Send order</button></div>
        </div></div></div>
        <div class="modal-backdrop show"></div>
      }
      @if (selected(); as prod) {
        <app-product-dialog [product]="prod" [modGroups]="groupsFor(prod)" addLabel="Add" (added)="add($event)" (cancel)="selected.set(null)" />
      }
    }`,
  styles: `.brand-bar { background: var(--brand); } :host ::ng-deep .btn-brand { background: var(--brand); border-color: var(--brand); color: #fff; }`,
})
export class TableOrderPage {
  private api = inject(PortalApi);
  private route = inject(ActivatedRoute);
  private toasts = inject(Toasts);
  info = signal<TableInfo | null>(null);
  menu = signal<PosMenu | null>(null);
  bill = signal<TableBill | null>(null);
  session = signal<string | null>(null);
  cart = signal<CartItem[]>([]);
  pay = signal<PaymentStart | null>(null);
  tab = signal<'menu' | 'bill'>('menu');
  selected = signal<PosProduct | null>(null);
  fatal = signal<string | null>(null);
  waiting = signal<string | null>(null);
  busy = signal(false);
  cartOpen = signal(false);
  assistOpen = signal(false);
  tipPct = signal(0);
  customTip: number | null = null;
  email = '';
  guestName = '';
  private token = '';
  private paymentId = '';

  products = computed(() => new Map((this.menu()?.products ?? []).map((p) => [p.id, p])));
  private groups = computed(() => new Map((this.menu()?.modifier_groups ?? []).map((g) => [g.id, g])));
  categories = computed(() => (this.menu()?.menus ?? []).flatMap((m) => m.categories).filter((c) => c.product_ids.some((id) => this.products().has(id))));
  cartTotal = computed(() => this.cart().reduce((s, i) => s + i.unit_cents * i.quantity, 0));
  tipCents = () => this.tipPct() === -1 ? toCents(this.customTip) : Math.round((this.bill()?.subtotal_cents ?? 0) * this.tipPct() / 100);

  constructor() {
    const timer = setInterval(() => { if (this.session() && this.tab() === 'bill') this.loadBill(); }, 15_000);
    inject(DestroyRef).onDestroy(() => clearInterval(timer));
  }

  ngOnInit() { this.token = this.route.snapshot.paramMap.get('token')!; this.start(); }

  private key(k: string) { return `table.${this.token}.${k}`; }

  async start() {
    this.fatal.set(null);
    try {
      const [info, menu] = await Promise.all([
        this.api.get<TableInfo>(`/tables/${this.token}`), this.api.get<PosMenu>(`/tables/${this.token}/menu`)]);
      if (!info.qr_enabled) { this.fatal.set('Ordering from the table is not available here. Your server will take your order.'); return; }
      this.info.set(info); this.menu.set(menu);
      document.title = `${info.store.name} · Table ${info.table_label}`;
      try { this.cart.set(JSON.parse(sessionStorage.getItem(this.key('cart')) ?? '[]')); } catch { this.cart.set([]); }
      const saved = sessionStorage.getItem(this.key('session'));
      if (saved && info.session_open) { this.session.set(saved); this.loadBill(); }
      else if (info.session_open || info.mode === 'scan') await this.join();
    } catch (e) {
      this.fatal.set(toApiError(e).status === 404 ? 'This code is not valid. Ask your server for help.' : toApiError(e).message);
    }
  }

  async join() {
    this.busy.set(true);
    this.waiting.set(null);
    try {
      const r = await this.api.post<{ session_token: string }>(`/tables/${this.token}/session`);
      this.session.set(r.session_token);
      sessionStorage.setItem(this.key('session'), r.session_token);
      this.loadBill();
    } catch (e) {
      const err = toApiError(e);
      if (err.code === 'session_not_started') this.waiting.set('Your server will start ordering for this table. Tap again once they have.');
      else this.toasts.error(e);
    } finally { this.busy.set(false); }
  }

  private auth() { return { 'X-Table-Session': this.session() }; }

  private expired(e: unknown): boolean {
    const err = toApiError(e);
    if (err.code === 'table_session_expired' || err.code === 'table_session_invalid') {
      this.session.set(null);
      sessionStorage.removeItem(this.key('session'));
      this.toasts.show('This table\'s ordering session has ended. Tap "Start ordering" to begin again.', 'warning', 6000);
      return true;
    }
    return false;
  }

  async loadBill() {
    if (!this.session()) return;
    try { this.bill.set(await this.api.get<TableBill>(`/tables/${this.token}/order`, this.auth())); }
    catch (e) { if (!this.expired(e)) this.toasts.error(e); }
  }

  groupsFor(prod: PosProduct) { return prod.modifier_group_ids.map((id) => this.groups().get(id)).filter((g) => !!g); }

  choose(prod: PosProduct) {
    if (!prod.variants.length && !prod.modifier_group_ids.length) { this.add({ product_id: prod.id, variant_id: null, quantity: 1, notes: null, modifiers: [] }); return; }
    this.selected.set(prod);
  }

  add(choice: ItemChoice) {
    const p = this.products().get(choice.product_id)!;
    const v = p.variants.find((x) => x.id === choice.variant_id);
    const mods = p.modifier_group_ids.flatMap((g) => this.groups().get(g)?.modifiers ?? []).filter((m) => choice.modifiers.some((c) => c.modifier_id === m.id));
    const unit = Math.max((v?.price_cents ?? p.price_cents) + mods.reduce((s, m) => s + m.price_delta_cents, 0), 0);
    this.setCart([...this.cart(), { ...choice, key: crypto.randomUUID(), name: p.name, unit_cents: unit,
      detail: [v?.name, ...mods.map((m) => m.name), choice.notes].filter(Boolean).join(' · ') }]);
    this.selected.set(null);
    this.toasts.success(`Added ${p.name}`);
  }

  remove(key: string) { this.setCart(this.cart().filter((i) => i.key !== key)); if (!this.cart().length) this.cartOpen.set(false); }
  private setCart(c: CartItem[]) { this.cart.set(c); sessionStorage.setItem(this.key('cart'), JSON.stringify(c)); }

  private roundId = crypto.randomUUID();
  async send() {
    this.busy.set(true);
    try {
      this.bill.set(await this.api.post<TableBill>(`/tables/${this.token}/items`, {
        client_round_id: this.roundId, name: this.guestName.trim() || null,
        items: this.cart().map((i) => ({ product_id: i.product_id, variant_id: i.variant_id, quantity: i.quantity, notes: i.notes, modifiers: i.modifiers })),
      }, this.auth()));
      this.roundId = crypto.randomUUID();
      this.setCart([]);
      this.cartOpen.set(false);
      this.toasts.success(this.bill()!.pending_count ? 'Sent to your server' : 'Sent to the kitchen');
      this.tab.set('bill');
    } catch (e) { if (!this.expired(e)) this.toasts.error(e); else this.cartOpen.set(false); }
    finally { this.busy.set(false); }
  }

  async assist(kind: 'server' | 'bill') {
    this.assistOpen.set(false);
    try {
      await this.api.post(`/tables/${this.token}/assist`, { kind }, this.auth());
      this.toasts.success(kind === 'bill' ? 'Your server will bring the bill' : 'Your server is on the way');
    } catch (e) { if (!this.expired(e)) this.toasts.error(e); }
  }

  async startPay() {
    this.busy.set(true);
    this.paymentId = crypto.randomUUID();
    try {
      this.pay.set(await this.api.post<PaymentStart>(`/tables/${this.token}/pay`,
        { client_payment_id: this.paymentId, tip_cents: this.tipCents(), email: this.email.trim() || null }, this.auth()));
    } catch (e) { if (!this.expired(e)) this.toasts.error(e); }
    finally { this.busy.set(false); }
  }

  async paid() {
    this.pay.set(null);
    try { await this.api.get(`/tables/${this.token}/payments/${this.paymentId}`); } catch { /* the webhook will settle it */ }
    this.toasts.success('Thank you! Payment received.');
    this.loadBill();
  }

  here() { return location.href; }
}
