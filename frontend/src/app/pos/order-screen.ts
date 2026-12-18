import { Component, DestroyRef, computed, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { Api, toApiError } from '../core/api';
import { LiveEvents } from '../core/live-events';
import { PosSession } from '../core/pos-session';
import { KitchenTicket, Order, OrderChannel, fulfillmentBadge, OrderItem, Payment, PaymentResult, PosProduct, TableStatus, paymentLabel } from '../core/models';
import { Modal } from '../shared/modal';
import { MoneyPipe } from '../shared/money';
import { Toasts } from '../shared/toast';
import { ApprovalDialog } from './approval-dialog';
import { CheckoutDialog } from './checkout-dialog';
import { ItemChoice, ProductDialog } from './product-dialog';
import { OrderAction, PosStore, isApprovalError } from './pos-store';

const VOID_REASONS = ['Customer changed mind', 'Entered in error', 'Quality issue', 'Spilled / dropped', 'Walked out'];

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
  dialog = signal<'discount' | 'transfer' | 'void' | 'details' | 'refund' | null>(null);
  checkout = signal(false);
  payments = signal<Payment[]>([]);
  settled = computed(() => this.payments().filter((p) => p.state === 'succeeded'));
  paymentLabel = paymentLabel;
  refund = { payment: null as Payment | null, amount: 0, reason: '' };
  refundReasons = ['Customer complaint', 'Charged in error', 'Item not served', 'Duplicate payment'];
  voidReasons = VOID_REASONS;
  clientOrderId = this.store.newClientOrderId();

  // dialog models
  discount = { type: 'percent' as 'percent' | 'amount', value: 10, reason: '' };
  voidReason = '';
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
    return ch === 'dine_in' ? `Table ${tableLabel ?? ''}` : 'Takeout';
  });
  private tableLabel = signal<string | null>(null);

  async ngOnInit() {
    if (!this.store.menu()) await this.store.refreshMenu().catch((e) => this.toasts.error(e));
    if (!this.store.quick().length && this.store.categories().length) this.categoryId.set(this.store.categories()[0].id);
    const id = this.id();
    if (id) {
      this.loading.set(true);
      try { this.setOrder(await this.api.get<Order>(`/orders/${id}`)); } catch (e) { this.toasts.error(e); this.router.navigateByUrl('/pos/floor'); }
      finally { this.loading.set(false); }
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
  voidItem(item: OrderItem, reason: string) {
    const o = this.order(); if (!o || !reason) return;
    this.selectedItem.set(null);
    this.run(`Void ${item.quantity}× ${item.name}`, (pin) =>
      this.api.post<Order>(`/orders/${o.id}/items/${item.id}/void`, { reason, approval: pin ? { pin } : null }));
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
    if (d === 'void') this.voidReason = '';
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
    const o = this.order(); if (!o || !this.voidReason) return;
    this.dialog.set(null);
    this.run(`Void order #${o.order_number}`, async (pin) => {
      const res = await this.api.post<Order>(`/orders/${o.id}/void`, { reason: this.voidReason, approval: pin ? { pin } : null });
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
    if (this.pendingCount()) { await this.send(); }
    this.checkout.set(true);
  }
  onPaid(o: Order) { this.order.set(o); this.loadPayments(); }
  checkoutFinished() {
    this.checkout.set(false);
    const o = this.order();
    if (o?.status === 'closed') { this.toasts.success(`Order #${o.order_number} paid and closed`); this.done(); }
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
