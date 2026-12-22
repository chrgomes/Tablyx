import { Component, DestroyRef, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { Api, toApiError } from '../core/api';
import { LiveEvents } from '../core/live-events';
import { PosSession } from '../core/pos-session';
import { KitchenTicket, Order, OrderChannel, fulfillmentBadge, OrderItem, Payment, PaymentResult, PosProduct, TableStatus, paymentLabel } from '../core/models';
import { PosCustomer, customerName } from '../core/phase6';
import { VOID_CODES } from '../core/analytics';
import { Modal } from '../shared/modal';
import { MoneyPipe } from '../shared/money';
import { Toasts } from '../shared/toast';
import { CustomerDisplay } from './customer-display';
import { ApprovalDialog } from './approval-dialog';
import { CheckoutDialog } from './checkout-dialog';
import { ItemChoice, ProductDialog } from './product-dialog';
import { OrderAction, PosStore, isApprovalError } from './pos-store';

/** Void reasons with their codes (7b: error codes count against order accuracy). */
const VOID_REASONS: { label: string; code: string }[] = [
  { label: 'Customer changed mind', code: 'customer_changed_mind' }, { label: 'Entered in error', code: 'wrong_item_entered' },
  { label: 'Made incorrectly', code: 'made_incorrectly' }, { label: 'Quality issue', code: 'quality' },
  { label: 'Took too long', code: 'long_wait' }, { label: 'Out of stock', code: 'out_of_stock' },
  { label: 'Spilled / dropped', code: 'other' }, { label: 'Walked out', code: 'other' },
];

@Component({
  selector: 'app-order-screen',
  imports: [FormsModule, Modal, MoneyPipe, ProductDialog, ApprovalDialog, CheckoutDialog],
  templateUrl: './order-screen.html',
  styleUrl: './order-screen.scss',
})
export class OrderScreen {
  private api = inject(Api).pos;
  private router = inject(Router);
  private toasts = inject(Toasts);
  session = inject(PosSession);
  store = inject(PosStore);
  private live = inject(LiveEvents);
  private destroyRef = inject(DestroyRef);
  fb = fulfillmentBadge;
  rush = signal(false);
  tickets = signal<KitchenTicket[] | null>(null);

  // route inputs: /pos/order/:id  or  /pos/new?channel=&table=&label=&guests=
  id = input<string>();
  channel = input<OrderChannel>('takeout');
  table = input<string>();
  label = input<string>();
  guests = input<string>();

  order = signal<Order | null>(null);
  loading = signal(false);
  busy = signal(false);
  categoryId = signal<string | 'quick'>('quick');
  search = signal('');
  customizing = signal<PosProduct | null>(null);
  selectedItem = signal<OrderItem | null>(null);
  approval = signal<{ reason: string; action: OrderAction; error: string | null } | null>(null);
  dialog = signal<'discount' | 'transfer' | 'void' | 'details' | 'refund' | 'customer' | 'name' | 'gift' | null>(null);
  gift = { amount: 25, code: '' };
  giftSold = signal<{ last4: string; code: string | null } | null>(null);
  // quick service: here or to go, the optional name prompt, sending to the kitchen once paid
  dineOption = signal<'here' | 'to_go' | null>(null);
  nameDraft = '';
  private namePrompted = false;
  isCounter = computed(() => this.session.counter() && (this.order()?.channel ?? this.channel()) === 'takeout');
  firesAfterPayment = computed(() => this.isCounter() && !!this.session.service()?.fire_after_payment);
  currentDine = computed(() => this.order()?.dine_option ?? this.dineOption());
  checkout = signal(false);
  payments = signal<Payment[]>([]);
  settled = computed(() => this.payments().filter((p) => p.state === 'succeeded'));
  paymentLabel = paymentLabel;
  refund = { payment: null as Payment | null, amount: 0, reason: '' };
  refundReasons = ['Customer complaint', 'Charged in error', 'Item not served', 'Duplicate payment'];
  voidReasons = VOID_REASONS;
  remakeReasons = VOID_CODES.filter((c) => c.remake);
  clientOrderId = this.store.newClientOrderId();

  // dialog models
  discount = { type: 'percent' as 'percent' | 'amount', value: 10, reason: '' };
  voidReason: { label: string; code: string } | null = null;
  details = { customer_name: '', guest_count: null as number | null, notes: '' };
  staff = signal<{ id: string; name: string }[]>([]);
  freeTables = signal<TableStatus[]>([]);

  products = computed(() => {
    const q = this.search().trim().toLowerCase();
    const all = this.store.menu()?.products ?? [];
    if (q) return all.filter((p) => p.name.toLowerCase().includes(q) || (p.sku ?? '').toLowerCase() === q);
    const cid = this.categoryId();
    if (cid === 'quick') return this.store.quick();
    const cat = this.store.categories().find((c) => c.id === cid);
    return (cat?.product_ids ?? []).map((id) => this.store.products().get(id)).filter((p): p is PosProduct => !!p);
  });
  items = computed(() => this.order()?.items ?? []);
  pendingCount = computed(() => this.items().filter((i) => i.status === 'pending').length);
  editable = computed(() => { const o = this.order(); return !o || o.status === 'open' || o.status === 'held'; });
  heading = computed(() => {
    const o = this.order();
    const ch = o?.channel ?? this.channel();
    const tableLabel = o ? this.tableLabel() : this.label();
    if (ch === 'dine_in') return `Table ${tableLabel ?? ''}`;
    return this.session.counter() && ch === 'takeout' ? 'Counter' : 'Takeout';
  });
  private tableLabel = signal<string | null>(null);

  // ---------- customer & loyalty ----------
  customer = signal<PosCustomer | null>(null);
  custQuery = signal('');
  custResults = signal<PosCustomer[]>([]);
  newCust: { first_name: string; last_name: string; phone: string; email: string; marketing_opt_in: boolean } | null = null;
  promoCode = '';
  custName = customerName;
  range = (n: number) => Array.from({ length: n }, (_, i) => i);
  private custKey = computed(() => { const o = this.order(); return o?.customer_id ? `${o.customer_id}:${o.payment_status}:${o.loyalty_reward}` : ''; });
  private searchTimer: ReturnType<typeof setTimeout> | undefined;

  private display = inject(CustomerDisplay);
  lastChange = 0;

  constructor() {
    // the customer display (cafés): this order, its stage, and the change once paid
    effect(() => {
      const o = this.order();
      const paying = this.checkout();
      untracked(() => {
        if (!o) { this.display.show(null, 'idle'); return; }
        const version = `${o.total_cents}|${o.paid_cents}|${o.items.length}|${o.items.filter((i) => i.status === 'voided').length}|${o.customer_name}`;
        if (o.status === 'closed' && o.paid_cents) { this.display.show(o.id, 'done', this.lastChange, version); return; }
        const shown = o.items.some((i) => i.status !== 'voided') && o.status !== 'voided' && o.status !== 'closed';
        this.display.show(shown ? o.id : null, paying ? 'paying' : 'order', 0, version);
      });
    });
    inject(DestroyRef).onDestroy(() => this.display.show(null, 'idle'));
    effect(() => {
      const key = this.custKey();
      untracked(() => {
        const id = this.order()?.customer_id;
        if (!key || !id || !this.session.has('customers.view')) { this.customer.set(null); return; }
        this.api.get<PosCustomer>(`/pos/customers/${id}`).then((c) => this.customer.set(c)).catch(() => this.customer.set(null));
      });
    });
  }

  openCustomer() { this.custQuery.set(''); this.custResults.set([]); this.newCust = null; this.dialog.set('customer'); }
  searchCustomers(q: string) {
    this.custQuery.set(q);
    clearTimeout(this.searchTimer);
    if (q.trim().length < 2) { this.custResults.set([]); return; }
    this.searchTimer = setTimeout(async () => {
      try { this.custResults.set(await this.api.get<PosCustomer[]>('/pos/customers', { q: q.trim() })); } catch (e) { this.toasts.error(e); }
    }, 250);
  }
  startNewCustomer() {
    const q = this.custQuery().trim();
    const digits = q.replace(/\D/g, '');
    this.newCust = { first_name: digits.length >= 7 ? '' : q.split(' ')[0] ?? '', last_name: digits.length >= 7 ? '' : q.split(' ').slice(1).join(' '),
      phone: digits.length >= 7 ? q : '', email: '', marketing_opt_in: false };
  }
  async createCustomer() {
    const n = this.newCust!;
    this.busy.set(true);
    try {
      const c = await this.api.post<PosCustomer>('/pos/customers', { first_name: n.first_name.trim(), last_name: n.last_name.trim() || null,
        phone: n.phone.trim() || null, email: n.email.trim() || null, marketing_opt_in: n.marketing_opt_in });
      await this.attachCustomer(c.id);
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
  async attachCustomer(id: string | null) {
    const o = this.order(); if (!o) return;
    try {
      this.order.set(await this.api.post<Order>(`/orders/${o.id}/customer`, { customer_id: id }));
      this.dialog.set(null);
    } catch (e) { this.toasts.error(e); }
  }
  detachCustomer() { this.attachCustomer(null); }
  async redeemReward() {
    const o = this.order(); if (!o) return;
    this.busy.set(true);
    try { this.order.set(await this.api.post<Order>(`/orders/${o.id}/loyalty/redeem`)); this.toasts.success('Reward applied'); }
    catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
  async applyPromo() {
    const o = this.order(); if (!o) return;
    try {
      this.order.set(await this.api.post<Order>(`/orders/${o.id}/promo`, { code: this.promoCode.trim() }));
      this.promoCode = ''; this.dialog.set(null); this.toasts.success('Promo code applied');
    } catch (e) { this.toasts.error(e); }
  }

  async ngOnInit() {
    if (!this.store.menu()) await this.store.refreshMenu().catch((e) => this.toasts.error(e));
    if (!this.store.quick().length && this.store.categories().length) this.categoryId.set(this.store.categories()[0].id);
    const id = this.id();
    if (id) {
      this.loading.set(true);
      try { this.setOrder(await this.api.get<Order>(`/orders/${id}`)); } catch (e) { this.toasts.error(e); this.router.navigateByUrl('/pos/floor'); }
      finally { this.loading.set(false); }
      const sold = history.state?.giftSold;  // a gift card just sold on a new order: show its number once
      if (sold) {
        history.replaceState({ ...history.state, giftSold: null }, '');
        this.giftSold.set(sold);
        this.dialog.set('gift');
      }
    } else {
      this.details.guest_count = this.guests() ? Number(this.guests()) : null;
    }
    this.live.on('orders', () => this.refreshKitchen(), this.destroyRef, 30_000);
  }

  /** Pick up kitchen progress (ready, picked up) without disturbing anything being edited. */
  private async refreshKitchen() {
    const o = this.order();
    if (!o || this.busy()) return;
    try {
      const fresh = await this.api.get<Order>(`/orders/${o.id}`);
      const cur = this.order();
      if (cur?.id === fresh.id && cur.version === o.version) this.order.set(fresh);
      else if (cur?.id === fresh.id) this.order.set({ ...cur, fulfillment_status: fresh.fulfillment_status, ready_at: fresh.ready_at, picked_up_at: fresh.picked_up_at, is_rush: fresh.is_rush });
    } catch { /* next tick */ }
  }

  async openTickets() {
    const o = this.order();
    if (!o) return;
    try { this.tickets.set(await this.api.get<KitchenTicket[]>(`/orders/${o.id}/tickets`)); } catch (e) { this.toasts.error(e); }
  }
  ticketBadge(s: string) { return { new: 'text-bg-secondary', preparing: 'text-bg-info', done: 'text-bg-success', voided: 'text-bg-light' }[s] ?? ''; }

  async pickedUp() {
    const o = this.order();
    if (!o) return;
    this.busy.set(true);
    try {
      await this.api.post(`/orders/${o.id}/picked-up`);
      this.order.set(await this.api.get<Order>(`/orders/${o.id}`));
      this.toasts.success(`#${o.order_number} ${o.channel === 'dine_in' ? 'served' : 'picked up'}`);
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  async toggleRush() {
    const o = this.order();
    if (!o) return;
    this.busy.set(true);
    try {
      await this.api.post(`/orders/${o.id}/rush`, { priority: !o.is_rush });
      this.order.set(await this.api.get<Order>(`/orders/${o.id}`));
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  private async setOrder(o: Order) {
    this.order.set(o);
    this.loadPayments();
    if (o.table_id && !this.tableLabel()) {
      const t = (await this.api.get<TableStatus[]>('/pos/tables').catch(() => [] as TableStatus[])).find((x) => x.id === o.table_id);
      this.tableLabel.set(t?.label ?? null);
    }
  }

  // ---------- adding ----------
  tapProduct(p: PosProduct) {
    if (!this.editable()) return;
    if (this.store.needsChoices(p)) this.customizing.set(p);
    else this.addItem({ product_id: p.id, variant_id: null, modifiers: [], quantity: 1, notes: null });
  }

  async addItem(choice: ItemChoice) {
    this.customizing.set(null);
    this.busy.set(true);
    try {
      const o = this.order();
      if (o) {
        this.order.set(await this.api.post<Order>(`/orders/${o.id}/items`, { items: [choice] }));
      } else {
        const created = await this.api.post<Order>('/orders', {
          client_order_id: this.clientOrderId, channel: this.channel(), table_id: this.table() ?? null,
          guest_count: this.details.guest_count, customer_name: this.details.customer_name || null, items: [choice],
          dine_option: this.channel() === 'takeout' ? this.dineOption() : null,
        });
        this.tableLabel.set(this.label() ?? null);
        this.order.set(created);
        this.router.navigate(['/pos/order', created.id], { replaceUrl: true });
      }
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  // ---------- item actions ----------
  async changeQty(item: OrderItem, delta: number) {
    const o = this.order(); if (!o) return;
    const q = item.quantity + delta;
    try {
      this.order.set(q <= 0 ? await this.api.delete<Order>(`/orders/${o.id}/items/${item.id}`)
        : await this.api.patch<Order>(`/orders/${o.id}/items/${item.id}`, { quantity: q }));
      if (q <= 0) this.selectedItem.set(null);
      else this.selectedItem.set(this.order()!.items.find((i) => i.id === item.id) ?? null);
    } catch (e) { this.toasts.error(e); }
  }
  async saveItemNote(item: OrderItem, notes: string) {
    const o = this.order(); if (!o) return;
    try { this.order.set(await this.api.patch<Order>(`/orders/${o.id}/items/${item.id}`, { notes: notes.trim() || null })); this.selectedItem.set(null); }
    catch (e) { this.toasts.error(e); }
  }
  voidItem(item: OrderItem, r: { label: string; code: string }) {
    const o = this.order(); if (!o) return;
    this.selectedItem.set(null);
    this.run(`Void ${item.quantity}× ${item.name}`, (pin) =>
      this.api.post<Order>(`/orders/${o.id}/items/${item.id}/void`, { reason: r.label, code: r.code, approval: pin ? { pin } : null }));
  }
  /** Make a sent item again: a rush ticket to the kitchen, the extra portion recorded as waste, the bill unchanged. */
  remakeItem(item: OrderItem, code: string) {
    const o = this.order(); if (!o) return;
    this.selectedItem.set(null);
    this.run(`Remake ${item.quantity}× ${item.name}`, async (pin) => {
      const res = await this.api.post<Order>(`/orders/${o.id}/items/${item.id}/remake`, { code, approval: pin ? { pin } : null });
      this.toasts.success(`${item.name} sent to the kitchen again as a rush`);
      return res;
    });
  }

  // ---------- order actions ----------
  async send() {
    const o = this.order(); if (!o) return;
    this.busy.set(true);
    try {
      this.order.set(await this.api.post<Order>(`/orders/${o.id}/send`, { rush: this.rush() }));
      this.toasts.success(this.rush() ? 'Sent to kitchen as a rush' : 'Sent to kitchen');
      this.rush.set(false);
    }
    catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
  openGift() { this.gift = { amount: 25, code: '' }; this.giftSold.set(null); this.dialog.set('gift'); }

  async sellGift() {
    this.busy.set(true);
    try {
      let o = this.order();
      const opened = !o;
      if (!o) {  // a card on its own: open the order first
        o = await this.api.post<Order>('/orders', {
          client_order_id: this.clientOrderId, channel: this.channel(), table_id: this.table() ?? null,
          guest_count: this.details.guest_count, customer_name: this.details.customer_name || null, items: [],
          dine_option: this.channel() === 'takeout' ? this.dineOption() : null,
        });
      }
      const r = await this.api.post<{ order: Order; last4: string; code: string | null }>(`/orders/${o.id}/gift-cards`,
        { amount_cents: Math.round(this.gift.amount * 100), code: this.gift.code.trim() || null });
      const sold = { last4: r.last4, code: r.code };
      if (opened) {  // the order's own page shows the new number (this screen is replaced)
        this.router.navigate(['/pos/order', o.id], { replaceUrl: true, state: { giftSold: sold } });
        return;
      }
      this.order.set(r.order);
      this.giftSold.set(sold);
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  async hold() {
    const o = this.order(); if (!o) return;
    try {
      if (o.status === 'held') this.order.set(await this.api.post<Order>(`/orders/${o.id}/resume`));
      else { await this.api.post<Order>(`/orders/${o.id}/hold`); this.toasts.success(`Order #${o.order_number} on hold`); this.router.navigateByUrl('/pos/orders'); }
    } catch (e) { this.toasts.error(e); }
  }
  async close() {
    const o = this.order(); if (!o) return;
    try { await this.api.post<Order>(`/orders/${o.id}/close`); this.toasts.success(`Order #${o.order_number} closed`); this.done(); }
    catch (e) { this.toasts.error(e); }
  }
  done() { this.router.navigateByUrl(this.order()?.channel === 'dine_in' || this.channel() === 'dine_in' ? '/pos/floor' : '/pos/orders'); }

  openDialog(d: 'discount' | 'transfer' | 'void' | 'details') {
    const o = this.order();
    if (d === 'details') this.details = { customer_name: o?.customer_name ?? this.details.customer_name, guest_count: o?.guest_count ?? this.details.guest_count, notes: o?.notes ?? '' };
    if (d === 'discount') this.discount = { type: 'percent', value: 10, reason: '' };
    if (d === 'void') this.voidReason = null;
    if (d === 'transfer') {
      this.api.get<{ id: string; name: string }[]>('/pos/staff').then((s) => this.staff.set(s)).catch((e) => this.toasts.error(e));
      this.api.get<TableStatus[]>('/pos/tables').then((t) => this.freeTables.set(t.filter((x) => x.status === 'available'))).catch(() => undefined);
    }
    this.dialog.set(d);
  }

  async saveDetails() {
    const o = this.order();
    this.dialog.set(null);
    if (!o) return; // applied when the order is created
    try {
      this.order.set(await this.api.patch<Order>(`/orders/${o.id}`, { customer_name: this.details.customer_name || null,
        guest_count: this.details.guest_count || null, notes: this.details.notes || null }));
    } catch (e) { this.toasts.error(e); }
  }
  applyDiscount() {
    const o = this.order(); if (!o) return;
    const d = this.discount;
    const value = d.type === 'amount' ? String(Math.round(Number(d.value) * 100)) : String(d.value);
    this.dialog.set(null);
    this.run(`Discount ${d.type === 'percent' ? d.value + '%' : '$' + d.value}`, (pin) =>
      this.api.post<Order>(`/orders/${o.id}/discount`, { type: d.type, value, reason: d.reason, approval: pin ? { pin } : null }));
  }
  removeDiscount() {
    const o = this.order(); if (!o) return;
    this.dialog.set(null);
    this.run('Remove discount', (pin) => this.api.post<Order>(`/orders/${o.id}/discount/remove`, { approval: pin ? { pin } : null }));
  }
  transfer(server: string | null, table: string | null) {
    const o = this.order(); if (!o) return;
    this.dialog.set(null);
    this.run('Transfer order', async (pin) => {
      const res = await this.api.post<Order>(`/orders/${o.id}/transfer`, { server_employee_id: server, table_id: table, approval: pin ? { pin } : null });
      if (table) { this.tableLabel.set(null); await this.setOrder(res); }
      if (server && server !== this.session.me()?.employee_id && !this.session.has('orders.view_all')) setTimeout(() => this.done());
      return res;
    });
  }
  voidOrder() {
    const o = this.order(); const r = this.voidReason; if (!o || !r) return;
    this.dialog.set(null);
    this.run(`Void order #${o.order_number}`, async (pin) => {
      const res = await this.api.post<Order>(`/orders/${o.id}/void`, { reason: r.label, code: r.code, approval: pin ? { pin } : null });
      this.toasts.success(`Order #${o.order_number} voided`);
      setTimeout(() => this.done());
      return res;
    });
  }

  /** Run an action; if the server asks for manager approval, prompt for a PIN and retry. */
  private async run(reason: string, action: OrderAction) {
    try { this.order.set(await action()); }
    catch (e) {
      if (isApprovalError(e)) this.approval.set({ reason, action, error: null });
      else this.toasts.error(e);
    }
  }
  async approve(pin: string) {
    const a = this.approval(); if (!a) return;
    this.busy.set(true);
    try { this.order.set(await a.action(pin)); this.approval.set(null); }
    catch (e) {
      if (isApprovalError(e)) this.approval.set({ ...a, error: toApiError(e).message });
      else { this.approval.set(null); this.toasts.error(e); }
    } finally { this.busy.set(false); }
  }

  // ---------- payments ----------
  async loadPayments() {
    const o = this.order(); if (!o) return;
    try { this.payments.set(await this.api.get<Payment[]>(`/orders/${o.id}/payments`)); } catch { /* shown on next action */ }
  }
  async pay() {
    const o = this.order(); if (!o) return;
    if (this.isCounter() && this.session.service()?.ask_customer_name && !o.customer_name && !this.namePrompted) {
      this.nameDraft = ''; this.dialog.set('name'); return;
    }
    // at a counter set to "send after payment", the server sends the order once it is fully paid
    if (this.pendingCount() && !this.firesAfterPayment()) { await this.send(); }
    this.checkout.set(true);
  }
  /** The optional name prompt: Continue with a name, or Skip. Either way, on to payment. */
  async nameDone(save: boolean) {
    const o = this.order(); const name = this.nameDraft.trim();
    this.namePrompted = true;
    this.dialog.set(null);
    if (o && save && name) {
      try { this.order.set(await this.api.patch<Order>(`/orders/${o.id}`, { customer_name: name })); } catch (e) { this.toasts.error(e); return; }
    }
    await this.pay();
  }
  async setDine(v: 'here' | 'to_go') {
    const o = this.order();
    if (!o) { this.dineOption.set(v); return; }
    try { this.order.set(await this.api.patch<Order>(`/orders/${o.id}`, { dine_option: v })); } catch (e) { this.toasts.error(e); }
  }
  onPaid(o: Order) { this.order.set(o); this.loadPayments(); }
  checkoutFinished() {
    this.checkout.set(false);
    const o = this.order();
    if (o?.status === 'closed') {
      if (this.isCounter()) {
        this.toasts.show(`Order #${o.order_number} paid${this.firesAfterPayment() ? ' · sent to the kitchen' : ''}`, 'success', 6000);
        this.router.navigateByUrl('/pos/new?channel=takeout');  // ready for the next customer
      } else { this.toasts.success(`Order #${o.order_number} paid and closed`); this.done(); }
    }
  }
  showReceipt(id: string) { this.router.navigate(['/pos/receipt', id]); }
  refundable(p: Payment) { return p.amount_cents + p.tip_cents - p.refunded_cents - p.refunds.filter((r) => r.state === 'pending').reduce((a, r) => a + r.amount_cents, 0); }
  openRefund(p: Payment) {
    this.refund = { payment: p, amount: this.refundable(p) / 100, reason: '' };
    this.dialog.set('refund');
  }
  doRefund() {
    const p = this.refund.payment; if (!p || !this.refund.reason) return;
    const body = { client_refund_id: crypto.randomUUID(), amount_cents: Math.round(this.refund.amount * 100), reason: this.refund.reason };
    this.dialog.set(null);
    this.run(`Refund ${this.refund.amount.toFixed(2)} to ${paymentLabel(p)}`, async (pin) => {
      const res = await this.api.post<PaymentResult>(`/payments/${p.id}/refunds`, { ...body, approval: pin ? { pin } : null });
      this.afterRefund(res);
      return res.order;
    });
  }
  private afterRefund(res: PaymentResult, tries = 0) {
    this.loadPayments();
    const r = res.refund;
    if (!r) return;
    if (r.state === 'succeeded') this.toasts.success('Refund completed');
    else if (r.state === 'failed') this.toasts.show(`Refund failed: ${r.failure_message ?? r.failure_code}`, 'danger');
    else if (tries < 60) {
      if (tries === 0) this.toasts.show('Ask the customer to tap the same card on the reader to receive the refund', 'info');
      setTimeout(async () => {
        try { const next = await this.api.post<PaymentResult>(`/refunds/${r.id}/sync`); this.order.set(next.order); this.afterRefund(next, tries + 1); }
        catch (e) { this.toasts.error(e); }
      }, 2000);
    }
  }

  modsText(i: OrderItem) { return i.modifiers.map((m) => m.name).join(', '); }
}
