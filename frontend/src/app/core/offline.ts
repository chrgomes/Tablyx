import { Injectable, computed, inject, signal } from '@angular/core';
import { Api, ApiError, toApiError } from './api';
import { PosMenu, Receipt } from './models';
import { newReceiptCode, receiptLink } from './receipt-link';

/* Cash-only offline mode on one tablet (quick service part 3).
 *
 * While online, the location's offline tablet keeps an "offline kit" (menu, tax rates, who may sell, receipt
 * details, kitchen printing, a block of order numbers; valid 72 hours). With no connection the POS switches to the
 * offline screen: cash sales are worked out here with the server's rules, saved in IndexedDB, and uploaded in the
 * order they happened once the connection is back. Every event carries its own id, so an upload that is cut off
 * can be sent again without saving anything twice.
 *
 * PINs: the server never sends them. When someone signs in online on this tablet, a PBKDF2 hash of their PIN (with
 * a random salt kept on the tablet) is stored for them; offline, only those people can unlock. People removed from
 * the kit's staff list lose it at the next kit. */

export interface KitRate { id: string; name: string; rate_percent: string; category_ids: string[] }
export interface KitStaff { id: string; name: string; role: string; cash_drawer: boolean }
export interface KitPrinter { id: string; name: string; command_set: 'escpos' | 'starprnt'; paper_width_mm: number }
export interface OfflineKit {
  kit_id: string; issued_at: string; valid_until: string; server_time: string; number_start: number; number_end: number;
  location: { id: string; name: string; timezone: string; province: string; business_type: string; ask_customer_name: boolean };
  receipt: { business: Receipt['business']; header: string | null; footer: string | null; cash_enabled: boolean };
  menu: PosMenu;
  tax_rates: KitRate[];
  kitchen: { stations: { id: string; name: string; printer_id: string | null }[]; routes: Record<string, string>; printers: KitPrinter[] };
  staff: KitStaff[];
  drawer: { required: boolean; default_float_cents: number;
    open: { id: string; opened_at: string; opening_float_cents: number; expected_cents: number } | null };
}

export interface SaleLine {
  product_id: string; variant_id: string | null; tax_category_id: string; name: string; variant_name: string | null;
  unit_price_cents: number; quantity: number; notes: string | null; line_total_cents: number;
  modifiers: { modifier_id: string; group_name: string; name: string; price_delta_cents: number }[];
}
export interface TaxLine { tax_rate_id: string; name: string; rate_percent: string; taxable_cents: number; amount_cents: number }
export interface Totals { subtotal_cents: number; tax_cents: number; total_cents: number; taxes: TaxLine[]; cash_due_cents: number; rounding_cents: number }

/** The drawer on this till as the tablet knows it. */
export interface LocalDrawer {
  server_id: string | null; client_id: string | null; opened_at: string; opening_float_cents: number;
  expected_cents: number;  // float + cash in since it opened (sales made online before going offline included)
}

export interface OfflineSale {
  id: string; order_number: number; employee_id: string; employee_name: string; opened_at: string; closed_at: string;
  dine_option: 'here' | 'to_go' | null; customer_name: string | null; lines: SaleLine[]; totals: Totals;
  tendered_cents: number; change_cents: number; payment_id: string;
  /** The QR receipt's code (older sales on the tablet may not have one) and an email taken for the receipt. */
  receipt_code?: string; receipt_email?: string | null;
}

interface QueuedEvent { seq?: number; id: string; type: 'order' | 'drawer_open' | 'drawer_close' | 'receipt_email'; body: Record<string, unknown>;
  at: string; status: 'pending' | 'rejected'; code?: string; message?: string; label: string }
interface SyncResult { id: string; type: string; status: 'saved' | 'duplicate' | 'rejected'; order_number?: number; note?: string | null; code?: string; message?: string }
interface State {
  kit: OfflineKit | null; clockOffsetMs: number; nextNumber: number; drawer: LocalDrawer | null;
  salt: string | null; verifiers: Record<string, string>; failures: number; lockedUntil: number;
  recent: OfflineSale[]; lastSyncAt: string | null;
}

const KIT_HOURS = 72;
const WARN_AFTER_MS = 24 * 3600_000;  // "orders not yet synced" turns into a warning after a day
const PIN_ITERATIONS = 120_000;
const BATCH = 25;

// ---------- money: the server's rules (app/modules/orders/pricing.py, cash_round) ----------
/** Tax-exclusive prices; each rate applied once to its categories' total, rounded half up to the cent. */
export function computeTotals(lines: { tax_category_id: string; line_total_cents: number }[], rates: KitRate[]): Totals {
  const byCat = new Map<string, number>();
  for (const l of lines) byCat.set(l.tax_category_id, (byCat.get(l.tax_category_id) ?? 0) + l.line_total_cents);
  const subtotal = [...byCat.values()].reduce((a, b) => a + b, 0);
  const taxes: TaxLine[] = [];
  for (const r of rates) {
    const base = [...byCat].filter(([cat]) => r.category_ids.includes(cat)).reduce((a, [, v]) => a + v, 0);
    if (base <= 0) continue;
    taxes.push({ tax_rate_id: r.id, name: r.name, rate_percent: r.rate_percent, taxable_cents: base, amount_cents: percentOf(base, r.rate_percent) });
  }
  const tax = taxes.reduce((a, t) => a + t.amount_cents, 0);
  const total = subtotal + tax;
  const due = cashRound(total);
  return { subtotal_cents: subtotal, tax_cents: tax, total_cents: total, taxes, cash_due_cents: due, rounding_cents: due - total };
}

/** base × rate% rounded half up, in whole-number arithmetic (rates have up to 4 decimals, e.g. "9.9750"). */
export function percentOf(base: number, rate: string): number {
  const [i, f = ''] = rate.split('.');
  const scaled = Number(i) * 10_000 + Number((f + '0000').slice(0, 4));  // rate × 10^4
  const num = base * scaled, den = 1_000_000;  // ÷ 100 ÷ 10^4
  const q = Math.floor(num / den);
  return num - q * den >= den / 2 ? q + 1 : q;
}

/** Canada has no pennies: 1–2 cents round down, 3–4 up (and 6–7 to 5, 8–9 to 10). */
export function cashRound(c: number): number { const r = c % 5; return r <= 2 ? c - r : c + (5 - r); }

// ---------- storage ----------
class Store {
  private db: Promise<IDBDatabase> | null = null;
  private open(): Promise<IDBDatabase> {
    this.db ??= new Promise((resolve, reject) => {
      const req = indexedDB.open('tablyx-offline', 1);
      req.onupgradeneeded = () => {
        req.result.createObjectStore('kv');
        req.result.createObjectStore('outbox', { keyPath: 'seq', autoIncrement: true });
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
    return this.db;
  }
  private async tx<T>(store: string, mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest<T> | void): Promise<T | undefined> {
    const db = await this.open();
    return new Promise((resolve, reject) => {
      const t = db.transaction(store, mode);
      const r = fn(t.objectStore(store));
      t.oncomplete = () => resolve(r ? r.result : undefined);
      t.onerror = () => reject(t.error);
      t.onabort = () => reject(t.error);
    });
  }
  get<T>(key: string) { return this.tx<T>('kv', 'readonly', (s) => s.get(key) as IDBRequest<T>); }
  put(key: string, v: unknown) { return this.tx('kv', 'readwrite', (s) => { s.put(v, key); }); }
  add(e: QueuedEvent) { return this.tx('outbox', 'readwrite', (s) => { s.add(e); }); }
  all() { return this.tx<QueuedEvent[]>('outbox', 'readonly', (s) => s.getAll() as IDBRequest<QueuedEvent[]>).then((r) => r ?? []); }
  update(e: QueuedEvent) { return this.tx('outbox', 'readwrite', (s) => { s.put(e); }); }
  remove(seqs: number[]) { return this.tx('outbox', 'readwrite', (s) => { seqs.forEach((k) => s.delete(k)); }); }
}

function hex(buf: ArrayBuffer | Uint8Array): string { return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join(''); }
function fromHex(h: string): Uint8Array { return new Uint8Array(h.match(/../g)!.map((x) => parseInt(x, 16))); }
function newId(): string { return crypto.randomUUID().replace(/-/g, ''); }

async function pinHash(pin: string, saltHex: string): Promise<string> {
  const key = await crypto.subtle.importKey('raw', new TextEncoder().encode(pin), 'PBKDF2', false, ['deriveBits']);
  const salt = fromHex(saltHex);
  const bits = await crypto.subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt: salt.buffer as ArrayBuffer, iterations: PIN_ITERATIONS }, key, 256);
  return hex(bits);
}

@Injectable({ providedIn: 'root' })
export class OfflineService {
  private api = inject(Api);
  private store = new Store();
  private state: State = { kit: null, clockOffsetMs: 0, nextNumber: 0, drawer: null, salt: null, verifiers: {}, failures: 0,
    lockedUntil: 0, recent: [], lastSyncAt: null };

  /** This tablet sells offline (set from the device registration). */
  readonly enabled = signal(false);
  readonly loaded = signal(false);
  readonly kit = signal<OfflineKit | null>(null);
  /** Can the server be reached right now? */
  readonly reachable = signal(typeof navigator === 'undefined' ? true : navigator.onLine);
  readonly queue = signal<QueuedEvent[]>([]);
  readonly syncing = signal(false);
  readonly lastSyncAt = signal<string | null>(null);
  readonly drawer = signal<LocalDrawer | null>(null);
  readonly recent = signal<OfflineSale[]>([]);
  /** Who is signed in on the offline screen. */
  readonly user = signal<KitStaff | null>(null);
  /** A sale is being rung up offline: stay on the offline screen until it is finished, even if the network returns. */
  readonly hold = signal(false);
  readonly tick = signal(Date.now());
  /** The next offline order number (mirrors the stored state). */
  readonly nextNumber = signal(0);

  readonly pending = computed(() => this.queue().filter((e) => e.status === 'pending'));
  readonly rejected = computed(() => this.queue().filter((e) => e.status === 'rejected'));
  readonly unsyncedOrders = computed(() => this.pending().filter((e) => e.type === 'order').length);
  readonly oldestUnsynced = computed(() => this.pending()[0]?.at ?? null);
  readonly syncOverdue = computed(() => { const o = this.oldestUnsynced(); this.tick(); return !!o && Date.now() - new Date(o).getTime() > WARN_AFTER_MS; });
  readonly ready = computed(() => this.enabled() && !!this.kit());
  /** The POS runs the offline screen: no connection (or a sale started offline is still open). */
  readonly selling = computed(() => this.ready() && (!this.reachable() || this.hold()));
  readonly expiresAt = computed(() => this.kit()?.valid_until ?? null);
  readonly expired = computed(() => { const k = this.kit(); this.tick(); return !k || this.now() > new Date(k.valid_until).getTime(); });
  readonly numbersLeft = computed(() => { const k = this.kit(); return k ? k.number_end - this.nextNumber() + 1 : 0; });

  private started = false;

  /** Load what is stored on the tablet and start watching the connection (idempotent). */
  async start(enabled: boolean): Promise<void> {
    this.enabled.set(enabled);
    if (this.started) return;
    this.started = true;
    try {
      const s = await this.store.get<State>('state');
      if (s) this.state = { ...this.state, ...s };
    } catch { /* private browsing without IndexedDB: offline mode is not available */ }
    this.kit.set(this.state.kit);
    this.nextNumber.set(this.state.nextNumber);
    this.drawer.set(this.state.drawer);
    this.recent.set(this.state.recent ?? []);
    this.lastSyncAt.set(this.state.lastSyncAt);
    await this.reloadQueue();
    this.loaded.set(true);
    window.addEventListener('online', () => this.ping());
    window.addEventListener('offline', () => this.reachable.set(false));
    setInterval(() => { this.tick.set(Date.now()); this.ping(); }, 20_000);
    this.ping();
    this.cacheApp();
  }

  /** The server's clock (the tablet's clock corrected at the last kit). */
  now(): number { return Date.now() + this.state.clockOffsetMs; }
  isoNow(): string { return new Date(this.now()).toISOString(); }

  /** A request failed for lack of a connection. */
  networkFailed() { this.reachable.set(false); }

  async ping(): Promise<boolean> {
    if (!navigator.onLine) { this.reachable.set(false); return false; }
    try {
      const r = await fetch('/api/v1/health', { cache: 'no-store' });
      const ok = r.status < 500;
      this.reachable.set(ok);
      if (ok && this.pending().length) this.sync();
      return ok;
    } catch {
      this.reachable.set(false);
      return false;
    }
  }

  /** Ask the service worker to keep the files this page has loaded, so the POS opens offline. */
  private cacheApp() {
    if (!('serviceWorker' in navigator)) return;
    navigator.serviceWorker.ready.then((reg) => {
      const urls = performance.getEntriesByType('resource').map((e) => e.name)
        .filter((u) => u.startsWith(location.origin) && !u.includes('/api/'));
      reg.active?.postMessage({ type: 'cache', urls: [...new Set([location.origin + '/index.html', ...urls])] });
    }).catch(() => undefined);
  }

  private async save() {
    this.state.recent = this.recent();
    try { await this.store.put('state', this.state); } catch { /* storage full or unavailable */ }
  }
  private async reloadQueue() {
    try { this.queue.set(await this.store.all()); } catch { this.queue.set([]); }
  }

  // ---------- the kit ----------
  /** Called after an online PIN sign-in: remember this person's PIN check, upload, then refresh the kit. */
  async signedInOnline(pin: string, employee: { id: string; name: string; permissions: string[] }) {
    if (!this.enabled()) return;
    try {
      this.state.salt ??= hex(crypto.getRandomValues(new Uint8Array(16)));
      this.state.verifiers[employee.id] = await pinHash(pin, this.state.salt);
      this.state.failures = 0;
      await this.save();
    } catch { /* no WebCrypto (an insecure page): offline sign-in will not be possible */ }
    this.user.set(this.kit()?.staff.find((s) => s.id === employee.id) ?? { id: employee.id, name: employee.name, role: '',
      cash_drawer: employee.permissions.includes('cash.drawer') });
    await this.sync();
    if (!this.pending().length) await this.refreshKit().catch(() => undefined);
  }

  async refreshKit(): Promise<OfflineKit> {
    const prev = this.state.kit;
    const kit = await this.api.pos.post<OfflineKit>('/pos/offline/kit', prev ? { kit_id: prev.kit_id, next_number: this.state.nextNumber } : {});
    this.state.kit = kit;
    this.state.clockOffsetMs = new Date(kit.server_time).getTime() - Date.now();
    if (!(this.state.nextNumber >= kit.number_start && this.state.nextNumber <= kit.number_end)) this.state.nextNumber = kit.number_start;
    const staff = new Set(kit.staff.map((s) => s.id));  // people no longer allowed lose their offline sign-in
    for (const id of Object.keys(this.state.verifiers)) if (!staff.has(id)) delete this.state.verifiers[id];
    const d = kit.drawer.open;
    this.state.drawer = d ? { server_id: d.id, client_id: null, opened_at: d.opened_at, opening_float_cents: d.opening_float_cents,
      expected_cents: d.expected_cents } : null;
    this.kit.set(kit);
    this.nextNumber.set(this.state.nextNumber);
    this.drawer.set(this.state.drawer);
    await this.save();
    return kit;
  }

  // ---------- signing in offline ----------
  canSignIn(): boolean { return Object.keys(this.state.verifiers).length > 0; }

  async unlock(pin: string): Promise<KitStaff> {
    const wait = this.state.lockedUntil - Date.now();
    if (wait > 0) throw new ApiError(429, 'pin_locked', `Too many incorrect PINs. Try again in ${Math.ceil(wait / 60000)} min.`);
    const kit = this.kit();
    if (!kit || !this.state.salt) throw new ApiError(401, 'offline_no_kit', 'This tablet is not ready to sell offline.');
    const h = await pinHash(pin, this.state.salt);
    const id = Object.keys(this.state.verifiers).find((k) => this.state.verifiers[k] === h);
    const who = id ? kit.staff.find((s) => s.id === id) : undefined;
    if (!who) {
      this.state.failures += 1;
      if (this.state.failures >= 5) { this.state.lockedUntil = Date.now() + 5 * 60_000; this.state.failures = 0; }
      await this.save();
      throw new ApiError(401, 'invalid_pin', id ? 'You cannot sell on this tablet.' : 'Incorrect PIN. Offline, only people who have signed in on this tablet before can sign in.');
    }
    this.state.failures = 0;
    await this.save();
    this.user.set(who);
    return who;
  }

  lock() { this.user.set(null); }

  // ---------- selling ----------
  totals(lines: SaleLine[]): Totals { return computeTotals(lines, this.kit()?.tax_rates ?? []); }

  /** Why a sale cannot be taken right now, if it cannot. */
  cannotSell(): string | null {
    if (!this.kit()) return 'This tablet has not downloaded its offline kit yet.';
    if (this.expired()) return `This tablet has been offline for more than ${KIT_HOURS} hours. Connect to the internet to keep selling.`;
    if (this.numbersLeft() <= 0) return 'No offline order numbers are left. Connect to the internet to get more.';
    if (this.kit()!.receipt.cash_enabled === false) return 'Cash is turned off at this location.';
    if (this.kit()!.drawer.required && !this.drawer()) return 'Open the cash drawer before taking cash.';
    return null;
  }

  async recordSale(s: Omit<OfflineSale, 'id' | 'order_number' | 'closed_at' | 'payment_id' | 'receipt_code'>): Promise<OfflineSale> {
    const why = this.cannotSell();
    if (why) throw new ApiError(409, 'offline_cannot_sell', why);
    const sale: OfflineSale = { ...s, id: newId(), payment_id: newId(), order_number: this.state.nextNumber, closed_at: this.isoNow(),
      receipt_code: newReceiptCode() };
    const d = this.state.drawer;
    await this.store.add({ id: sale.id, type: 'order', at: sale.closed_at, status: 'pending', label: `Order #${sale.order_number}`,
      body: {
        type: 'order', id: sale.id, order_number: sale.order_number, employee_id: sale.employee_id, opened_at: sale.opened_at,
        closed_at: sale.closed_at, dine_option: sale.dine_option, customer_name: sale.customer_name,
        items: sale.lines.map((l) => ({ product_id: l.product_id, variant_id: l.variant_id, tax_category_id: l.tax_category_id, name: l.name,
          variant_name: l.variant_name, unit_price_cents: l.unit_price_cents, quantity: l.quantity, notes: l.notes,
          line_total_cents: l.line_total_cents, modifiers: l.modifiers })),
        subtotal_cents: sale.totals.subtotal_cents, tax_cents: sale.totals.tax_cents, total_cents: sale.totals.total_cents, taxes: sale.totals.taxes,
        payment: { client_payment_id: sale.payment_id, amount_cents: sale.totals.total_cents, rounding_cents: sale.totals.rounding_cents,
          tendered_cents: sale.tendered_cents, change_cents: sale.change_cents },
        ...(d?.server_id ? { drawer_session_id: d.server_id } : d?.client_id ? { drawer_client_id: d.client_id } : {}),
        receipt_token: sale.receipt_code,
      } });
    this.state.nextNumber += 1;
    this.nextNumber.set(this.state.nextNumber);
    if (d) d.expected_cents += sale.totals.cash_due_cents;
    this.drawer.set(d ? { ...d } : null);
    this.recent.set([sale, ...this.recent()].slice(0, 20));
    await this.save();
    await this.reloadQueue();
    return sale;
  }

  /** Email the receipt once the sale has uploaded (queued after the sale, so it always goes up second). */
  async emailReceipt(sale: OfflineSale, email: string): Promise<void> {
    const id = newId();
    await this.store.add({ id, type: 'receipt_email', at: this.isoNow(), status: 'pending', label: `Receipt email for order #${sale.order_number}`,
      body: { type: 'receipt_email', id, order_id: sale.id, email, ...(sale.receipt_code ? { receipt_token: sale.receipt_code } : {}) } });
    this.recent.set(this.recent().map((r) => (r.id === sale.id ? { ...r, receipt_email: email } : r)));
    await this.save();
    await this.reloadQueue();
    if (this.reachable()) this.sync();
  }

  /** The QR receipt link for a sale: the receipt travels in the link, so it opens on the customer's phone at once. */
  receiptLink(s: OfflineSale): string | null {
    return s.receipt_code ? receiptLink(location.origin, s.receipt_code, this.receipt(s)) : null;
  }

  async openDrawer(floatCents: number): Promise<void> {
    const u = this.user();
    if (!u) throw new ApiError(401, 'locked', 'Sign in first.');
    if (this.state.drawer) throw new ApiError(409, 'drawer_open', 'The drawer is already open.');
    const id = newId(), at = this.isoNow();
    await this.store.add({ id, type: 'drawer_open', at, status: 'pending', label: 'Drawer opened',
      body: { type: 'drawer_open', id, employee_id: u.id, opened_at: at, opening_float_cents: floatCents } });
    this.state.drawer = { server_id: null, client_id: id, opened_at: at, opening_float_cents: floatCents, expected_cents: floatCents };
    this.drawer.set({ ...this.state.drawer });
    await this.save();
    await this.reloadQueue();
  }

  /** Blind count: returns what the drawer should hold, to show after the count. */
  async closeDrawer(countedCents: number, detail: Record<string, number> | null, notes: string | null): Promise<{ expected: number; overShort: number }> {
    const u = this.user(), d = this.state.drawer;
    if (!u) throw new ApiError(401, 'locked', 'Sign in first.');
    if (!d) throw new ApiError(409, 'drawer_closed', 'The drawer is not open.');
    const id = newId(), at = this.isoNow();
    await this.store.add({ id, type: 'drawer_close', at, status: 'pending', label: 'Drawer closed',
      body: { type: 'drawer_close', id, employee_id: u.id, closed_at: at, counted_cents: countedCents, count_detail: detail, notes,
        ...(d.server_id ? { drawer_session_id: d.server_id } : { drawer_client_id: d.client_id }) } });
    this.state.drawer = null;
    this.drawer.set(null);
    await this.save();
    await this.reloadQueue();
    return { expected: d.expected_cents, overShort: countedCents - d.expected_cents };
  }

  // ---------- uploading ----------
  private syncRun: Promise<void> | null = null;
  /** Upload what was sold offline, oldest first. Safe to call any time; stops at the first network error. */
  sync(): Promise<void> {
    this.syncRun ??= this.doSync().finally(() => (this.syncRun = null));
    return this.syncRun;
  }

  private async doSync() {
    const kit = this.state.kit;
    if (!kit) return;
    this.syncing.set(true);
    try {
      for (let round = 0; round < 40; round++) {
        await this.reloadQueue();
        const batch = this.pending().slice(0, BATCH);
        if (!batch.length) break;
        let out: { results: SyncResult[] };
        try {
          out = await this.api.anon.post<{ results: SyncResult[] }>('/pos/offline/sync', { kit_id: kit.kit_id, events: batch.map((e) => e.body) });
        } catch (e) {
          const err = toApiError(e);
          if (err.status === 0) this.reachable.set(false);
          else if (err.status === 422 || err.status === 409) {  // the whole batch was refused: set it aside so the rest can go
            for (const ev of batch) await this.store.update({ ...ev, status: 'rejected', code: err.code, message: err.message });
          }
          break;
        }
        const done: number[] = [];
        for (const r of out.results) {
          const ev = batch.find((b) => b.id === r.id);
          if (!ev?.seq) continue;
          if (r.status === 'rejected' && r.code !== 'retry') await this.store.update({ ...ev, status: 'rejected', code: r.code, message: r.message });
          else if (r.status !== 'rejected') done.push(ev.seq);
        }
        await this.store.remove(done);
        this.state.lastSyncAt = new Date().toISOString();
        this.lastSyncAt.set(this.state.lastSyncAt);
        await this.save();
        if (!done.length) break;
      }
    } finally {
      await this.reloadQueue();
      this.syncing.set(false);
    }
  }

  /** Put events the server refused back in the queue (after the cause was fixed in the back office). */
  async retryRejected() {
    for (const ev of this.rejected()) await this.store.update({ ...ev, status: 'pending', code: undefined, message: undefined });
    await this.reloadQueue();
    await this.sync();
  }

  /** A receipt for a sale made offline, in the shape the receipt view uses. */
  receipt(s: OfflineSale): Receipt {
    const k = this.kit()!;
    return {
      business: k.receipt.business, header: k.receipt.header, footer: k.receipt.footer,
      order: { id: s.id, number: s.order_number, channel: 'takeout', status: 'closed', opened_at: s.opened_at, closed_at: s.closed_at,
        guest_count: null, table_id: null, customer_name: s.customer_name, dine_option: s.dine_option },
      items: s.lines.map((l) => ({ name: l.name, variant_name: l.variant_name, quantity: l.quantity, modifiers: l.modifiers.map((m) => m.name),
        line_total_cents: l.line_total_cents })),
      subtotal_cents: s.totals.subtotal_cents, discount_cents: 0, discount_reason: null,
      taxes: s.totals.taxes.map((t) => ({ name: t.name, rate_percent: t.rate_percent, amount_cents: t.amount_cents })),
      total_cents: s.totals.total_cents, tip_cents: 0, paid_cents: s.totals.total_cents, refunded_cents: 0, balance_due_cents: 0,
      payments: [{ method: 'cash', amount_cents: s.totals.total_cents, tip_cents: 0, tendered_cents: s.tendered_cents, change_cents: s.change_cents,
        rounding_cents: s.totals.rounding_cents, cash_cents: s.totals.cash_due_cents, card_brand: null, card_last4: null, card_network: null,
        wallet: null, entry_mode: null, receipt: null, refunded_cents: 0, split_label: null, at: s.closed_at }],
    };
  }
}
