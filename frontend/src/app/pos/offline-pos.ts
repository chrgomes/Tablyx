import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { toApiError } from '../core/api';
import { PosProduct } from '../core/models';
import { OfflineSale, OfflineService, SaleLine } from '../core/offline';
import { PosSession } from '../core/pos-session';
import { PrintRelay } from '../core/print-relay';
import { receiptDocument, render, ticketDocument } from '../core/ticket-print';
import { qrSvg } from '../core/receipt-link';
import { Modal } from '../shared/modal';
import { MoneyPipe, toCents } from '../shared/money';
import { PinPad } from '../shared/pin-pad';
import { PrinterRelayButton } from '../shared/printer-relay';
import { ReceiptView } from '../shared/receipt-view';
import { Toasts } from '../shared/toast';
import { ItemChoice, ProductDialog } from './product-dialog';

/** The POS with no internet: cash sales on this tablet, kept here and uploaded when the connection is back
 *  (quick service part 3). Shown by the POS shell in place of the usual screens. */
@Component({
  selector: 'app-offline-pos',
  imports: [FormsModule, Modal, MoneyPipe, PinPad, PrinterRelayButton, ProductDialog, ReceiptView],
  template: `
    @if (printing(); as r) {
      <div class="print-receipt bg-white p-3">
        <div class="d-flex gap-2 justify-content-center mb-3 no-print">
          <button class="btn btn-outline-secondary btn-lg" (click)="printing.set(null)"><i class="bi bi-arrow-left me-1"></i>Back</button>
          <button class="btn btn-primary btn-lg" (click)="browserPrint()"><i class="bi bi-printer me-1"></i>Print</button></div>
        <div class="mx-auto" style="width: fit-content"><app-receipt-view [receipt]="r" /></div>
      </div>
    } @else if (!off.user()) {
      <div class="vh-100 d-flex flex-column align-items-center justify-content-center bg-dark text-light p-3">
        <div class="offline-pill mb-3" data-test="offline-badge"><i class="bi bi-wifi-off me-1"></i>Offline · cash only</div>
        <div class="text-center mb-4">
          <div class="h4 mb-0">{{ kit()?.receipt?.business?.name }}</div>
          <div class="text-secondary">{{ kit()?.location?.name }}</div>
        </div>
        <div class="bg-body text-body rounded-4 p-4 shadow" style="width: 360px; max-width: 100%">
          <div class="text-center mb-3 fw-semibold">Enter your PIN</div>
          @if (pinError()) { <div class="alert alert-danger py-1 small text-center" data-test="offline-pin-error">{{ pinError() }}</div> }
          @if (!off.canSignIn()) { <div class="alert alert-warning py-1 small">Nobody has signed in on this tablet while it was online yet, so nobody can sign in offline.</div> }
          <app-pin-pad [busy]="busy()" [error]="!!pinError()" (entered)="unlock($event)" />
        </div>
        <div class="mt-3 small text-secondary">{{ statusLine() }}</div>
      </div>
    } @else {
      <div class="d-flex flex-column vh-100">
        <nav class="navbar navbar-dark bg-dark px-2 py-1 flex-nowrap">
          <span class="navbar-brand me-2 text-truncate">{{ kit()!.location.name }}</span>
          <span class="offline-pill me-auto" data-test="offline-badge"><i class="bi bi-wifi-off me-1"></i>Offline · cash only</span>
          @if (off.reachable()) { <span class="badge text-bg-success me-2" data-test="back-online">Back online · finish this order</span> }
          <span class="small text-light me-2 d-none d-md-inline" data-test="unsynced">{{ off.unsyncedOrders() }} not yet synced</span>
          <button class="btn btn-outline-light me-2" (click)="recentOpen.set(true)" data-test="offline-recent"><i class="bi bi-clock-history"></i><span class="d-none d-lg-inline ms-1">Recent</span></button>
          <app-printer-relay class="me-2" [dark]="true" />
          @if (off.user()!.cash_drawer) {
            <button class="btn btn-outline-light me-2" (click)="openDrawerDialog()" data-test="offline-drawer"><i class="bi bi-safe"></i><span class="d-none d-lg-inline ms-1">Drawer</span></button>
          }
          <span class="text-light me-2 d-none d-sm-inline"><i class="bi bi-person-circle me-1"></i>{{ off.user()!.name }}</span>
          <button class="btn btn-outline-light" (click)="lock()" aria-label="Lock"><i class="bi bi-lock"></i></button>
        </nav>
        <div class="alert rounded-0 m-0 py-2 small d-flex align-items-center" [class]="off.syncOverdue() || hoursLeft() < 12 ? 'alert-danger' : 'alert-warning'" data-test="offline-banner">
          <i class="bi bi-cloud-slash me-2"></i>
          <span class="me-auto">No internet: cash sales are kept on this tablet and uploaded when the connection is back.
            {{ off.unsyncedOrders() }} order{{ off.unsyncedOrders() === 1 ? '' : 's' }} not yet synced@if (off.syncOverdue()) {<strong> for more than a day</strong>}.
            @if (hoursLeft() > 0) { Offline selling allowed until {{ until() }}. } @else { Offline selling stopped at {{ until() }}. }</span>
        </div>
        @if (blocked(); as why) {
          <div class="alert alert-danger rounded-0 m-0 d-flex align-items-center" data-test="offline-blocked">
            <i class="bi bi-exclamation-octagon me-2"></i><span class="me-auto">{{ why }}</span>
            @if (needsDrawer() && off.user()!.cash_drawer) { <button class="btn btn-sm btn-danger" (click)="openDrawerDialog()">Open drawer</button> }
          </div>
        }
        <div class="flex-grow-1 d-flex overflow-hidden">
          <div class="flex-grow-1 d-flex flex-column overflow-hidden p-2">
            <div class="d-flex flex-wrap gap-1 mb-2" data-test="offline-categories">
              @for (c of tabs(); track c.id) {
                <button class="btn" [class]="tab() === c.id ? 'btn-primary' : 'btn-outline-secondary'" (click)="tab.set(c.id)">{{ c.name }}</button>
              }
            </div>
            <div class="grid overflow-auto" data-test="offline-products">
              @for (p of shown(); track p.id) {
                <button class="btn btn-light border product" [style.border-left]="p.color ? '6px solid ' + p.color : null" (click)="pick(p)" [attr.data-product]="p.name">
                  <div class="fw-semibold">{{ p.short_name || p.name }}</div>
                  <div class="small text-secondary">{{ (p.variants.length ? minPrice(p) : p.price_cents) | money }}</div></button>
              }
            </div>
          </div>
          <div class="ticket border-start d-flex flex-column bg-body-tertiary">
            <div class="p-2 border-bottom d-flex align-items-center">
              <span class="fw-semibold me-auto">Order #{{ off.nextNumber() }}</span>
              <div class="btn-group" data-test="offline-dine">
                <button class="btn btn-sm" [class]="dine() === 'here' ? 'btn-primary' : 'btn-outline-primary'" (click)="dine.set('here')">Here</button>
                <button class="btn btn-sm" [class]="dine() === 'to_go' ? 'btn-primary' : 'btn-outline-primary'" (click)="dine.set('to_go')">To go</button></div>
            </div>
            <div class="flex-grow-1 overflow-auto">
              @for (l of lines(); track $index) {
                <div class="px-2 py-1 border-bottom d-flex align-items-start" data-test="offline-line">
                  <div class="me-auto">
                    <div>{{ l.quantity }} × {{ l.name }}@if (l.variant_name) { ({{ l.variant_name }}) }</div>
                    @for (m of l.modifiers; track m.name) { <div class="small text-secondary ps-2">{{ m.name }}</div> }
                    @if (l.notes) { <div class="small text-secondary ps-2">* {{ l.notes }}</div> }
                  </div>
                  <span class="me-2">{{ l.line_total_cents | money }}</span>
                  <button class="btn btn-sm btn-outline-danger" (click)="remove($index)" aria-label="Remove"><i class="bi bi-x"></i></button>
                </div>
              } @empty { <div class="text-secondary text-center p-4">Tap an item to start an order.</div> }
            </div>
            <div class="p-2 border-top">
              @if (kit()!.location.ask_customer_name) {
                <input class="form-control mb-2" placeholder="Name for pickup (optional)" maxlength="120" [(ngModel)]="customerName" data-test="offline-name">
              }
              <div class="d-flex small"><span class="me-auto">Subtotal</span>{{ totals().subtotal_cents | money }}</div>
              @for (t of totals().taxes; track t.tax_rate_id) { <div class="d-flex small"><span class="me-auto">{{ t.name }}</span>{{ t.amount_cents | money }}</div> }
              <div class="d-flex fw-semibold"><span class="me-auto">Total</span>{{ totals().total_cents | money }}</div>
              @if (totals().rounding_cents) { <div class="d-flex small text-secondary"><span class="me-auto">Cash (rounded)</span>{{ totals().cash_due_cents | money }}</div> }
              <button class="btn btn-success btn-lg w-100 mt-2" [disabled]="!lines().length || !!blocked()" (click)="openPay()" data-test="offline-pay">
                <i class="bi bi-cash-coin me-1"></i>Cash · {{ totals().cash_due_cents | money }}</button>
            </div>
          </div>
        </div>
      </div>
    }

    @if (choosing(); as p) {
      <app-product-dialog [product]="p" [modGroups]="groupsFor(p)" (added)="added(p, $event)" (cancel)="choosing.set(null)" />
    }
    @if (paying()) {
      <app-modal title="Cash payment" (closed)="paying.set(false)">
        <div class="text-center mb-3"><div class="text-secondary">Amount due</div><div class="display-6 fw-semibold" data-test="offline-due">{{ totals().cash_due_cents | money }}</div></div>
        <div class="d-flex flex-wrap gap-2 justify-content-center mb-3">
          @for (q of quick(); track q) { <button class="btn btn-outline-primary btn-lg" (click)="tendered = q / 100" [attr.data-tender]="q">{{ q | money }}</button> }
        </div>
        <label class="form-label" for="ot">Cash received ($)</label>
        <input id="ot" class="form-control form-control-lg" type="number" min="0" step="0.05" [(ngModel)]="tendered" data-test="offline-tendered">
        @if (change() >= 0) { <div class="fs-4 mt-2" data-test="offline-change">Change: <strong>{{ change() | money }}</strong></div> }
        @else { <div class="text-danger mt-2">Not enough cash.</div> }
        <div footer><button class="btn btn-secondary" (click)="paying.set(false)">Cancel</button>
          <button class="btn btn-success btn-lg" [disabled]="change() < 0 || busy()" (click)="takeCash()" data-test="offline-take-cash">Take cash</button></div>
      </app-modal>
    }
    @if (done(); as s) {
      <app-modal [title]="reshown() ? 'Receipt for order #' + s.order_number : 'Order #' + s.order_number + ' paid'" (closed)="closeDone()">
        @if (!reshown()) {
          <div class="text-center">
            <div class="display-3 fw-bold" data-test="offline-done-number">#{{ s.order_number }}</div>
            <div class="fs-4">Change <strong>{{ s.change_cents | money }}</strong></div>
            <p class="small text-secondary mt-2 mb-0">{{ printedNote() }} Saved on this tablet; it uploads when the connection is back.</p>
          </div>
          <hr>
        }
        <div class="d-flex gap-3 align-items-center flex-wrap justify-content-center">
          @if (qr(); as q) {
            <div class="text-center">
              <img [src]="q" alt="QR code for the receipt" class="qr border rounded" data-test="offline-qr" [attr.data-link]="off.receiptLink(s)">
              <div class="small text-secondary mt-1">Scan with a phone camera for the receipt</div>
            </div>
          }
          <div class="flex-grow-1" style="min-width: 220px">
            @if (s.receipt_email) {
              <div class="alert alert-info py-2 small mb-0" data-test="offline-email-queued"><i class="bi bi-envelope-check me-1"></i>The receipt will be emailed to
                <strong>{{ s.receipt_email }}</strong> once this tablet is back online.</div>
            } @else {
              <label class="form-label small mb-1" for="oe">Or email the receipt (sent once back online)</label>
              <div class="input-group">
                <input id="oe" class="form-control" type="email" inputmode="email" autocomplete="off" placeholder="customer@example.com" maxlength="254"
                  [(ngModel)]="receiptEmail" (keydown.enter)="emailReceipt(s)" data-test="offline-email">
                <button class="btn btn-outline-primary" (click)="emailReceipt(s)" [disabled]="!validEmail()" data-test="offline-email-send">Email</button>
              </div>
            }
          </div>
        </div>
        <div footer><button class="btn btn-outline-secondary" (click)="printReceipt(s)" data-test="offline-receipt"><i class="bi bi-printer me-1"></i>Print</button>
          <button class="btn btn-primary btn-lg" (click)="closeDone()" data-test="offline-next">{{ reshown() ? 'Close' : 'New order' }}</button></div>
      </app-modal>
    }
    @if (drawerOpen()) {
      <app-modal [title]="off.drawer() ? 'Close the drawer' : 'Open the drawer'" size="sm" (closed)="drawerOpen.set(false)">
        @if (countResult(); as r) {
          <p class="mb-1">Counted <strong>{{ r.counted | money }}</strong>, expected <strong>{{ r.expected | money }}</strong>.</p>
          <p class="fs-5" [class]="r.overShort === 0 ? 'text-success' : 'text-danger'" data-test="offline-over-short">{{ r.overShort === 0 ? 'Even' : (r.overShort > 0 ? 'Over ' : 'Short ') + ((r.overShort < 0 ? -r.overShort : r.overShort) | money) }}</p>
          <p class="small text-secondary">Saved on this tablet; Tablyx records the count when it syncs.</p>
        } @else if (off.drawer()) {
          <label class="form-label" for="oc">Cash counted in the drawer ($)</label>
          <input id="oc" class="form-control form-control-lg" type="number" min="0" step="0.05" [(ngModel)]="counted" data-test="offline-counted">
          <p class="small text-secondary mt-2 mb-0">Count first: what the drawer should hold is shown after.</p>
        } @else {
          <label class="form-label" for="of">Starting cash (float, $)</label>
          <input id="of" class="form-control form-control-lg" type="number" min="0" step="0.05" [(ngModel)]="float" data-test="offline-float">
        }
        <div footer>
          @if (countResult()) { <button class="btn btn-primary" (click)="drawerOpen.set(false)">Done</button> }
          @else if (off.drawer()) {
            <button class="btn btn-secondary me-2" (click)="drawerOpen.set(false)">Cancel</button>
            <button class="btn btn-danger" (click)="closeDrawer()" data-test="offline-close-drawer">Close drawer</button>
          } @else {
            <button class="btn btn-secondary me-2" (click)="drawerOpen.set(false)">Cancel</button>
            <button class="btn btn-success" (click)="openDrawer()" data-test="offline-open-drawer">Open drawer</button>
          }
        </div>
      </app-modal>
    }
    @if (recentOpen()) {
      <app-modal title="Recent offline sales" (closed)="recentOpen.set(false)">
        <ul class="list-group list-group-flush">
          @for (s of off.recent(); track s.id) {
            <li class="list-group-item d-flex align-items-center px-0">
              <span class="fw-semibold me-2">#{{ s.order_number }}</span>
              <span class="me-auto small">{{ time(s.closed_at) }} · {{ s.customer_name || s.employee_name }}</span>
              <span class="me-2">{{ s.totals.total_cents | money }}</span>
              <button class="btn btn-sm btn-outline-secondary" (click)="recentOpen.set(false); showReceipt(s)" [attr.data-test]="'offline-recent-receipt-' + s.order_number">Receipt</button></li>
          } @empty { <li class="list-group-item text-secondary px-0">No offline sales on this tablet yet.</li> }
        </ul>
        @if (off.rejected().length) {
          <div class="alert alert-danger small mt-3 mb-0">{{ off.rejected().length }} upload{{ off.rejected().length === 1 ? '' : 's' }} refused by Tablyx:
            @for (e of off.rejected(); track e.id) { <div>{{ e.label }}: {{ e.message }}</div> }</div>
        }
        <div footer><button class="btn btn-secondary" (click)="recentOpen.set(false)">Close</button></div>
      </app-modal>
    }`,
  styles: `:host { display: block; user-select: none; -webkit-user-select: none; }
    .offline-pill { background: #f8d7da; color: #58151c; border-radius: 999px; padding: 2px 12px; font-weight: 600; font-size: .9rem; white-space: nowrap; }
    .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 8px; align-content: start; }
    .product { min-height: 88px; text-align: left; }
    .ticket { width: 340px; max-width: 45vw; }
    .btn { min-height: 44px; }
    .qr { width: 280px; height: 280px; background: #fff; image-rendering: pixelated; }
    @media print { .no-print { display: none !important; } }`,
})
export class OfflinePos {
  off = inject(OfflineService);
  private session = inject(PosSession);
  private relay = inject(PrintRelay);
  private toasts = inject(Toasts);
  kit = this.off.kit;
  busy = signal(false);
  pinError = signal<string | null>(null);
  tab = signal<string>('quick');
  lines = signal<SaleLine[]>([]);
  dine = signal<'here' | 'to_go'>('to_go');
  customerName = '';
  choosing = signal<PosProduct | null>(null);
  paying = signal(false);
  tendered: number | null = null;
  done = signal<OfflineSale | null>(null);
  reshown = signal(false);  // the receipt of an earlier sale, opened from Recent
  qr = computed(() => { const s = this.done(); const link = s ? this.off.receiptLink(s) : null; return link ? qrSvg(link) : null; });
  receiptEmail = '';
  printedNote = signal('');
  printing = signal<ReturnType<OfflineService['receipt']> | null>(null);
  drawerOpen = signal(false);
  float = 0;
  counted: number | null = null;
  countResult = signal<{ counted: number; expected: number; overShort: number } | null>(null);
  recentOpen = signal(false);
  private openedAt = '';

  totals = computed(() => this.off.totals(this.lines()));
  products = computed(() => new Map((this.kit()?.menu.products ?? []).map((p) => [p.id, p])));
  tabs = computed(() => {
    const m = this.kit()?.menu;
    const cats = (m?.menus ?? []).flatMap((x) => x.categories.map((c) => ({ id: c.id, name: (m!.menus.length > 1 ? `${x.name} · ` : '') + c.name, ids: c.product_ids })));
    const quick = (m?.products ?? []).filter((p) => p.is_quick_access);
    return [...(quick.length ? [{ id: 'quick', name: 'Quick', ids: quick.map((p) => p.id) }] : []), ...cats];
  });
  shown = computed(() => {
    const t = this.tabs().find((x) => x.id === this.tab()) ?? this.tabs()[0];
    return (t?.ids ?? []).map((id) => this.products().get(id)).filter((p): p is PosProduct => !!p);
  });
  needsDrawer = computed(() => !!this.kit()?.drawer.required && !this.off.drawer());
  blocked = computed(() => { this.off.tick(); this.off.drawer(); this.off.nextNumber(); return this.off.cannotSell(); });
  hoursLeft = computed(() => { this.off.tick(); const k = this.kit(); return k ? (new Date(k.valid_until).getTime() - this.off.now()) / 3600_000 : 0; });
  until = computed(() => { const k = this.kit(); return k ? new Date(k.valid_until).toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit' }) : ''; });
  quick = computed(() => {
    const due = this.totals().cash_due_cents;
    const opts = [due, ...[500, 1000, 2000, 5000, 10000].map((b) => Math.ceil(due / b) * b)];
    return [...new Set(opts)].filter((x) => x >= due).slice(0, 5);
  });

  ngOnInit() {
    // whoever was signed in online carries on offline
    if (!this.off.user() && this.session.me()) {
      const me = this.session.me()!;
      const who = this.kit()?.staff.find((s) => s.id === me.employee_id);
      if (who) this.off.user.set(who);
    }
    if (this.tabs().length && !this.tabs().some((t) => t.id === this.tab())) this.tab.set(this.tabs()[0].id);
    this.float = (this.kit()?.drawer.default_float_cents ?? 20000) / 100;
  }

  statusLine() {
    const n = this.off.unsyncedOrders();
    return `${n} order${n === 1 ? '' : 's'} not yet synced · offline selling ${this.hoursLeft() > 0 ? 'allowed until' : 'stopped at'} ${this.until()}`;
  }

  async unlock(pin: string) {
    this.busy.set(true);
    this.pinError.set(null);
    try { await this.off.unlock(pin); } catch (e) { this.pinError.set(toApiError(e).message); } finally { this.busy.set(false); }
  }

  lock() {
    if (this.lines().length && !confirm('Discard the order in progress?')) return;
    this.clear();
    this.off.lock();
    this.session.lock();
  }

  minPrice(p: PosProduct) { return Math.min(...p.variants.map((v) => v.price_cents)); }
  groupsFor(p: PosProduct) {
    const all = new Map((this.kit()?.menu.modifier_groups ?? []).map((g) => [g.id, g]));
    return p.modifier_group_ids.map((id) => all.get(id)).filter((g): g is NonNullable<typeof g> => !!g);
  }

  pick(p: PosProduct) {
    if (p.variants.length || p.modifier_group_ids.length) { this.choosing.set(p); return; }
    this.add(p, { product_id: p.id, variant_id: null, modifiers: [], quantity: 1, notes: null });
  }

  added(p: PosProduct, c: ItemChoice) { this.choosing.set(null); this.add(p, c); }

  private add(p: PosProduct, c: ItemChoice) {
    const v = p.variants.find((x) => x.id === c.variant_id) ?? null;
    const groups = this.groupsFor(p);
    const mods = c.modifiers.map(({ modifier_id }) => {
      const g = groups.find((x) => x.modifiers.some((m) => m.id === modifier_id))!;
      const m = g.modifiers.find((x) => x.id === modifier_id)!;
      return { modifier_id, group_name: g.name, name: m.name, price_delta_cents: m.price_delta_cents };
    });
    const unit = v ? v.price_cents : p.price_cents;
    const per = Math.max(unit + mods.reduce((a, m) => a + m.price_delta_cents, 0), 0);
    if (!this.lines().length) { this.openedAt = this.off.isoNow(); this.off.hold.set(true); }
    this.lines.update((ls) => [...ls, { product_id: p.id, variant_id: v?.id ?? null, tax_category_id: p.tax_category_id, name: p.name,
      variant_name: v?.name ?? null, unit_price_cents: unit, quantity: c.quantity, notes: c.notes, line_total_cents: per * c.quantity, modifiers: mods }]);
  }

  remove(i: number) {
    this.lines.update((ls) => ls.filter((_, j) => j !== i));
    if (!this.lines().length) this.off.hold.set(false);
  }

  private clear() { this.lines.set([]); this.customerName = ''; this.dine.set('to_go'); this.off.hold.set(false); }

  openPay() { this.tendered = this.totals().cash_due_cents / 100; this.paying.set(true); }
  change() { return this.tendered === null ? -1 : toCents(this.tendered) - this.totals().cash_due_cents; }

  async takeCash() {
    const u = this.off.user()!;
    this.busy.set(true);
    try {
      const t = this.totals(), tendered = toCents(this.tendered ?? 0);
      const sale = await this.off.recordSale({ employee_id: u.id, employee_name: u.name, opened_at: this.openedAt || this.off.isoNow(),
        dine_option: this.dine(), customer_name: this.customerName.trim() || null, lines: this.lines(), totals: t,
        tendered_cents: tendered, change_cents: tendered - t.cash_due_cents });
      this.paying.set(false);
      this.printedNote.set(await this.printTickets(sale));
      this.clear();
      this.receiptEmail = '';
      this.reshown.set(false);
      this.done.set(sale);
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  /** Kitchen tickets go to station printers connected to this tablet. */
  private async printTickets(s: OfflineSale): Promise<string> {
    const kit = this.kit()!;
    const byStation = new Map<string, SaleLine[]>();
    for (const l of s.lines) {
      const st = kit.kitchen.routes[l.product_id];
      if (st) byStation.set(st, [...(byStation.get(st) ?? []), l]);
    }
    if (!byStation.size) return '';
    let printed = 0, missing = 0;
    for (const [stationId, ls] of byStation) {
      const st = kit.kitchen.stations.find((x) => x.id === stationId);
      const pr = kit.kitchen.printers.find((p) => p.id === st?.printer_id);
      if (!st || !pr || !this.relay.isConnected(pr.id)) { missing++; continue; }
      const doc = ticketDocument({ station: st.name, number: s.order_number, customerName: s.customer_name, dineOption: s.dine_option,
        at: new Date(s.closed_at), staff: s.employee_name, items: ls.map((l) => ({ name: l.name, variant_name: l.variant_name,
          quantity: l.quantity, modifiers: l.modifiers.map((m) => m.name), notes: l.notes })) });
      if (await this.relay.printBytes(pr.id, render(doc, pr.command_set, pr.paper_width_mm))) printed++; else missing++;
    }
    if (!missing) return 'Kitchen ticket printed.';
    return printed ? 'Some kitchen tickets did not print: call the order to the kitchen.' : 'No kitchen printer is connected: call the order to the kitchen.';
  }

  async printReceipt(s: OfflineSale) {
    const r = this.off.receipt(s);
    const pr = this.kit()!.kitchen.printers.find((p) => this.relay.isConnected(p.id));
    if (pr && await this.relay.printBytes(pr.id, render(receiptDocument(r, pr.paper_width_mm <= 58 ? 32 : 48), pr.command_set, pr.paper_width_mm))) {
      this.toasts.success(`Receipt printed on ${pr.name}`);
      return;
    }
    this.done.set(null);
    this.printing.set(r);  // no receipt printer: the browser's print dialog
  }
  browserPrint() { window.print(); }

  showReceipt(s: OfflineSale) { this.receiptEmail = ''; this.reshown.set(true); this.done.set(s); }
  closeDone() { this.done.set(null); this.reshown.set(false); }
  validEmail() { return /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(this.receiptEmail.trim()); }

  async emailReceipt(s: OfflineSale) {
    if (!this.validEmail()) return;
    const email = this.receiptEmail.trim().toLowerCase();
    try {
      await this.off.emailReceipt(s, email);
      this.done.set({ ...s, receipt_email: email });
      this.receiptEmail = '';
    } catch (e) { this.toasts.error(e); }
  }

  openDrawerDialog() { this.countResult.set(null); this.counted = null; this.drawerOpen.set(true); }
  async openDrawer() {
    try { await this.off.openDrawer(toCents(this.float || 0)); this.drawerOpen.set(false); this.toasts.success('Drawer opened'); }
    catch (e) { this.toasts.error(e); }
  }
  async closeDrawer() {
    if (this.counted === null) return;
    try {
      const c = toCents(this.counted);
      const r = await this.off.closeDrawer(c, null, null);
      this.countResult.set({ counted: c, ...r });
    } catch (e) { this.toasts.error(e); }
  }

  time(iso: string) { return new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }); }
}
