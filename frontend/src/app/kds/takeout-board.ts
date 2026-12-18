import { DatePipe, NgTemplateOutlet } from '@angular/common';
import { Component, DestroyRef, computed, effect, inject, input, output, signal } from '@angular/core';
import { Api } from '../core/api';
import { BumpAction, BumpBarKeys, keyLabel } from '../core/bump-bar';
import { LiveEvents } from '../core/live-events';
import { KdsConfig, KitchenTicket, TakeoutBoardData, TakeoutLane, TakeoutOrder, UpcomingOrder, minutesSeconds } from '../core/models';
import { formatCents } from '../shared/money';
import { Modal } from '../shared/modal';
import { Toasts } from '../shared/toast';

/** A lane the screen can show on its own or side by side with others. "Pickup" is counter + online pickup together. */
export type LaneKey = 'pickup' | 'counter' | 'online' | 'delivery' | 'catering';
interface LaneDef { key: LaneKey; label: string; icon: string; covers: TakeoutLane[]; }
export const LANES: LaneDef[] = [
  { key: 'pickup', label: 'Pickup', icon: 'bi-bag', covers: ['counter', 'online'] },
  { key: 'counter', label: 'Counter', icon: 'bi-shop', covers: ['counter'] },
  { key: 'online', label: 'Online pickup', icon: 'bi-globe2', covers: ['online'] },
  { key: 'delivery', label: 'Delivery', icon: 'bi-truck', covers: ['delivery'] },
  { key: 'catering', label: 'Catering', icon: 'bi-box2-heart', covers: ['catering'] },
];
const LANE_TAG: Record<TakeoutLane, { label: string; icon: string; cls: string }> = {
  counter: { label: 'Counter', icon: 'bi-shop', cls: 'text-bg-secondary' },
  online: { label: 'Online', icon: 'bi-globe2', cls: 'text-bg-primary' },
  delivery: { label: 'Delivery', icon: 'bi-truck', cls: 'text-bg-info' },
  catering: { label: 'Catering', icon: 'bi-box2-heart', cls: 'text-bg-warning' },
};
const PROVIDER: Record<string, string> = { own: 'Own driver', uber_direct: 'Uber Direct', doordash_drive: 'DoorDash Drive' };
const DELIVERY_STATUS: Record<string, string> = {
  pending: 'Not dispatched', requested: 'Finding a courier', assigned: 'Courier on the way', picked_up: 'Out for delivery',
  delivered: 'Delivered', canceled: 'Cancelled', failed: 'Courier failed',
};
type Filter = 'all' | 'split' | LaneKey;
const FILTER_STORE = 'kds.takeout.filter';
const SPLIT_STORE = 'kds.takeout.split';
const DEFAULT_SPLIT: LaneKey[] = ['pickup', 'delivery'];

interface Pane { lane: LaneDef | null; orders: TakeoutOrder[]; upcoming: UpcomingOrder[]; late: number; }

/** Takeout screen: pickup and delivery orders only (never dine-in), one card per order with every station's part,
 *  when it is due, how it leaves and whether money is still owed. Shows all lanes together, one lane, or two or three
 *  lanes side by side (split screen); the bump bar controls one lane at a time. */
@Component({
  selector: 'app-takeout-board',
  imports: [DatePipe, NgTemplateOutlet, Modal],
  host: { class: 'd-flex flex-column flex-grow-1 min-h-0' },
  template: `
    <div class="toolbar d-flex align-items-center gap-1 px-2 py-1 flex-nowrap">
      <div class="lanes d-flex gap-1 overflow-auto me-auto">
        <button class="btn btn-sm" [class]="filter() === 'all' ? 'btn-light' : 'btn-outline-light'" (click)="setFilter('all')" data-test="lane-all">
          All @if (view() === 'active') { <span class="badge text-bg-secondary ms-1">{{ orders().length }}</span> }</button>
        @for (l of lanes; track l.key) {
          <button class="btn btn-sm" [class]="filter() === l.key ? 'btn-light' : 'btn-outline-light'" (click)="setFilter(l.key)" [attr.data-test]="'lane-' + l.key">
            <i class="bi me-1" [class]="l.icon"></i>{{ l.label }}
            @if (view() === 'active') { <span class="badge text-bg-secondary ms-1">{{ ordersIn(l).length }}</span> }</button>
        }
        <button class="btn btn-sm" [class]="filter() === 'split' ? 'btn-light' : 'btn-outline-light'" (click)="splitClick()" data-test="takeout-split"
                [title]="filter() === 'split' ? 'Change the lanes on this split screen' : 'Show two or three lanes side by side'">
          <i class="bi bi-layout-split me-1"></i>{{ splitLabel() }}</button>
      </div>
      @if (filter() === 'split' && panes().length > 1) {
        <button class="btn btn-sm btn-info fw-semibold" (click)="switchPane()" data-test="takeout-switch" title="Move the bump bar to the next lane on this screen">
          <i class="bi bi-arrow-left-right me-1"></i>Switch to {{ nextPaneName() }}
          @if (switchKey(); as k) { <span class="badge text-bg-dark ms-1">{{ k }}</span> }</button>
      }
    </div>

    <div class="panes">
      @for (p of panes(); track p.lane?.key ?? 'one'; let pi = $index) {
        <section class="pane" [class.active]="split() && pi === pane()" data-test="takeout-pane">
          @if (split()) {
            <div class="pane-head d-flex align-items-center gap-2 px-2 py-1" role="button" (click)="setPane(pi)">
              <i class="bi fs-5" [class]="p.lane!.icon"></i>
              <span class="fs-5 fw-bold text-truncate">{{ p.lane!.label }}</span>
              <span class="badge text-bg-secondary">{{ p.orders.length }} {{ view() === 'active' ? 'open' : 'handed over' }}</span>
              @if (p.late) { <span class="badge text-bg-danger"><i class="bi bi-alarm me-1"></i>{{ p.late }} late</span> }
              @if (pi === pane()) { <span class="ms-auto badge text-bg-info fs-6" data-test="takeout-controlling"><i class="bi bi-keyboard me-1"></i>Controlling</span> }
              @else { <span class="ms-auto small text-secondary text-nowrap">Tap to control</span> }
            </div>
          }
          <div class="pane-body p-2">
            @if (p.upcoming.length) {
              <div class="upcoming d-flex flex-wrap align-items-center gap-1 mb-2 small" data-test="takeout-upcoming">
                <span class="text-secondary me-1"><i class="bi bi-calendar-event me-1"></i>Scheduled</span>
                @for (u of p.upcoming; track u.order_id) {
                  <span class="badge upcoming-chip fw-normal">#{{ u.order_number }}
                    @if (u.customer_name) { {{ u.customer_name }} } · {{ u.item_count }} item{{ u.item_count === 1 ? '' : 's' }} ·
                    due {{ u.promised_at | date: 'HH:mm' }} · starts {{ u.fire_at | date: 'HH:mm' }}</span>
                }
              </div>
            }
            <div class="board">
              @for (o of p.orders; track o.order_id) { <ng-container *ngTemplateOutlet="card; context: { $implicit: o }" /> }
              @empty { <div class="text-secondary text-center p-4 fs-5 w-100">{{ view() === 'active' ? 'No takeout orders' : 'Nothing handed over in the last 12 hours' }}</div> }
            </div>
          </div>
        </section>
      }
    </div>

    <ng-template #card let-o>
      <article class="order card" [class]="'age-' + age(o)" [class.ready]="o.fulfillment_status === 'ready'" [class.rush]="o.is_rush"
               [class.fresh]="fresh().has(o.order_id)" [class.selected]="keyboard() && selectedId() === o.order_id"
               [attr.data-order-id]="o.order_id" [attr.data-order-number]="o.order_number" data-test="takeout-order">
        <div class="card-header d-flex align-items-start gap-2 py-1 px-2">
          <div class="me-auto lh-sm min-w-0">
            <div class="fs-4 fw-bold">#{{ o.order_number }}
              @if (o.is_rush) { <span class="badge text-bg-danger align-middle fs-6">RUSH</span> }
              @if (o.fulfillment_status === 'ready') { <span class="badge text-bg-success align-middle fs-6">READY</span> }</div>
            <div class="small text-truncate">
              <span class="badge me-1" [class]="tag(o).cls" data-test="takeout-lane"><i class="bi me-1" [class]="tag(o).icon"></i>{{ tag(o).label }}</span>
              <span class="fw-semibold">{{ o.customer_name || 'Guest' }}</span></div>
          </div>
          <div class="text-end lh-sm text-nowrap">
            @if (view() === 'active') {
              @if (o.promised_at) {
                <div class="small">Due {{ o.promised_at | date: 'HH:mm' }}</div>
                <div class="fs-5 font-monospace" data-test="takeout-due">{{ dueText(o) }}</div>
              } @else {
                <div class="fs-4 font-monospace">{{ elapsed(o) }}</div>
              }
              <div class="small">{{ doneCount(o) }}/{{ o.tickets.length }} stations</div>
            } @else {
              <div class="small">Handed over</div><div class="fs-5 font-monospace">{{ o.picked_up_at | date: 'HH:mm' }}</div>
            }
          </div>
        </div>
        <div class="d-flex flex-wrap gap-1 px-2 py-1 info small">
          @if (o.balance_due_cents > 0) {
            <span class="badge text-bg-warning" data-test="takeout-collect"><i class="bi bi-cash-coin me-1"></i>{{ o.lane === 'delivery' && o.delivery?.provider === 'own' ? 'Driver collects' : 'Collect' }} {{ money(o.balance_due_cents) }}</span>
          } @else { <span class="badge text-bg-success"><i class="bi bi-check-circle me-1"></i>Paid</span> }
          @if (o.delivery; as d) {
            <span class="badge text-bg-dark border border-info" data-test="takeout-delivery">
              <i class="bi bi-truck me-1"></i>{{ provider(d.provider) }} · {{ deliveryStatus(d.status) }}
              @if (d.courier_name) { · {{ d.courier_name }} }
              @if (d.pickup_eta && d.status !== 'picked_up' && d.status !== 'delivered') { · here {{ d.pickup_eta | date: 'HH:mm' }} }</span>
          }
          @if (o.scheduled_for) { <span class="badge text-bg-dark border"><i class="bi bi-calendar-event me-1"></i>Scheduled</span> }
        </div>
        @for (t of o.tickets; track t.id) {
          <section class="station" [class.done]="t.status === 'done'"
                   [class.selected]="keyboard() && selectedId() === o.order_id && selStation() === $index">
            <div class="d-flex align-items-center px-2 py-1 station-head">
              <span class="fw-semibold me-auto">{{ t.station_name }}@if (t.fire_number > 1) { <span class="small fw-normal"> · send {{ t.fire_number }}</span> }</span>
              @switch (t.status) {
                @case ('done') { <span class="small text-success"><i class="bi bi-check-circle-fill me-1"></i>Done {{ t.done_at | date: 'HH:mm' }}</span> }
                @case ('preparing') { <span class="badge text-bg-warning">Cooking</span> }
                @default { <span class="badge text-bg-secondary">Waiting</span> }
              }
              @if (view() === 'active' && t.status !== 'done') {
                <button class="btn btn-sm btn-outline-light ms-2 py-0" (click)="bump(t)" [attr.aria-label]="'Mark ' + t.station_name + ' done'">Done</button>
              }
            </div>
            <ul class="list-unstyled mb-0 px-2 pb-1">
              @for (i of t.items; track i.id) {
                <li class="item" [class.ready]="i.status === 'ready' || t.status === 'done'" [class.voided]="i.status === 'voided'">
                  <span class="qty">{{ i.quantity }}</span> {{ i.name }}@if (i.variant_name) { · {{ i.variant_name }} }
                  @if (i.status === 'voided') { <span class="badge text-bg-danger">VOID</span> }
                  @if (i.modifiers.length) { <div class="mod">{{ i.modifiers.join(', ') }}</div> }
                  @if (i.notes) { <div class="note">{{ i.notes }}</div> }
                </li>
              }
            </ul>
          </section>
        }
        @if (o.order_notes) { <div class="px-2 py-1 note border-top border-secondary">{{ o.order_notes }}</div> }
        <div class="card-footer d-flex gap-1 p-1">
          @if (view() === 'active') {
            <button class="btn flex-grow-1 fw-semibold" [class]="o.fulfillment_status === 'ready' ? 'btn-success' : 'btn-outline-secondary'"
                    [disabled]="o.fulfillment_status !== 'ready' || busy()" (click)="handOver(o)" data-test="takeout-handover">
              <i class="bi me-1" [class]="o.lane === 'delivery' ? 'bi-truck' : 'bi-bag-check'"></i>{{ handLabel(o) }}</button>
            <button class="btn btn-outline-light" (click)="rush(o)" [disabled]="o.fulfillment_status === 'ready'"
                    [attr.aria-label]="o.is_rush ? 'Clear rush' : 'Rush order'" [title]="o.is_rush ? 'Clear rush' : 'Rush order'">
              <i class="bi" [class]="o.is_rush ? 'bi-lightning-fill text-danger' : 'bi-lightning'"></i></button>
          } @else {
            <button class="btn btn-warning flex-grow-1" (click)="undo(o)" data-test="takeout-undo"><i class="bi bi-arrow-counterclockwise me-1"></i>Not handed over</button>
          }
        </div>
      </article>
    </ng-template>

    @if (splitEdit(); as picks) {
      <app-modal title="Split this screen" (closed)="splitEdit.set(null)">
        <p class="small text-secondary">Choose two or three lanes. Each gets an equal part of the screen. The bump bar controls one
          lane at a time: use <strong>Switch</strong> (or tap a lane's header) to move it to the next.</p>
        @for (l of lanes; track l.key) {
          <div class="form-check fs-5">
            <input class="form-check-input" type="checkbox" [id]="'tl-' + l.key" [checked]="picks.includes(l.key)"
                   [disabled]="!picks.includes(l.key) && (picks.length >= 3 || overlaps(l, picks))" (change)="togglePick(l.key)" [attr.data-test]="'pick-' + l.key">
            <label class="form-check-label" [for]="'tl-' + l.key"><i class="bi me-1" [class]="l.icon"></i>{{ l.label }}
              @if (l.key === 'pickup') { <span class="small text-secondary">(counter and online)</span> }</label>
          </div>
        }
        <div class="small text-secondary mt-2">{{ picks.length < 2 ? 'Pick at least two.' : picks.length + ' lanes side by side.' }}
          A lane that is part of another (Counter and Online pickup are part of Pickup) cannot be shown twice.</div>
        <div footer>
          <button class="btn btn-secondary" (click)="splitEdit.set(null)">Cancel</button>
          <button class="btn btn-primary" [disabled]="picks.length < 2" (click)="saveSplit(picks)" data-test="takeout-split-save">Show split screen</button>
        </div>
      </app-modal>
    }`,
  styles: `
    .min-h-0 { min-height: 0; }
    .toolbar { border-bottom: 1px solid #2b2f34; background: #16181b; }
    .toolbar > * { flex-shrink: 0; }
    .toolbar > .lanes { flex-shrink: 1; min-width: 0; scrollbar-width: none; }
    .lanes .btn { flex-shrink: 0; white-space: nowrap; }
    .panes { display: flex; flex: 1; min-height: 0; gap: 3px; background: #2b2f34; }
    .pane { flex: 1 1 0; min-width: 0; display: flex; flex-direction: column; background: #111; }
    .pane-head { background: #1b1d20; border-top: 4px solid #6c757d; cursor: pointer; }
    .pane.active .pane-head { background: #0d2f36; border-top-color: #0dcaf0; }
    .pane-body { flex: 1; overflow: auto; }
    .board { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: .5rem; align-items: start; }
    .upcoming-chip { background: #24272b; border: 1px dashed #6c757d; color: #ddd; }
    .order { background: #1d1f22; color: #eee; border: 2px solid #3a3d42; }
    .order .card-header { background: #2b2f34; border-bottom-color: #3a3d42; }
    .order.age-warn { border-color: #ffc107; } .order.age-warn .card-header { background: #5c4a00; }
    .order.age-late { border-color: #dc3545; } .order.age-late .card-header { background: #6b1520; }
    .order.ready { border-color: #198754; } .order.ready .card-header { background: #0f4d2f; }
    .order.rush { border-color: #dc3545; border-width: 3px; }
    .order.fresh { animation: flash 1s ease-in-out 3; }
    @keyframes flash { 50% { border-color: #0dcaf0; box-shadow: 0 0 18px #0dcaf0; } }
    .order.selected { outline: 4px solid #0dcaf0; outline-offset: 2px; }
    .info { background: #202327; border-bottom: 1px solid #33363b; }
    .station { border-top: 1px solid #33363b; }
    .station.selected { box-shadow: inset 4px 0 0 #0dcaf0; } .station.selected .station-head { background: rgba(13, 202, 240, .25); }
    .station-head { background: #24272b; }
    .station.done { opacity: .6; }
    .item .qty { font-weight: 700; display: inline-block; min-width: 1.4rem; }
    .item.ready { color: #8a9097; }
    .item.voided { color: #dc3545; text-decoration: line-through; }
    .mod { padding-left: 1.4rem; font-size: .85rem; color: #c8c8c8; }
    .note { padding-left: 1.4rem; color: #ffda6a; font-style: italic; font-size: .9rem; }
    .card-footer { background: transparent; border-top-color: #3a3d42; }
    .card-footer .btn { min-height: 44px; }
    .min-w-0 { min-width: 0; }
  `,
})
export class TakeoutBoard {
  private api = inject(Api).anon;
  private live = inject(LiveEvents);
  private toasts = inject(Toasts);
  private keys = inject(BumpBarKeys);
  cfg = input.required<KdsConfig>();
  /** Server-adjusted clock, ms. */
  now = input.required<number>();
  view = input<'active' | 'done'>('active');
  /** Bump bar / keyboard in use: show the selection. */
  keyboard = input(false);
  /** New orders arrived (true when one of them is a rush): the page beeps. */
  arrived = output<boolean>();

  readonly lanes = LANES;
  orders = signal<TakeoutOrder[]>([]);
  upcoming = signal<UpcomingOrder[]>([]);
  busy = signal(false);
  fresh = signal<Set<string>>(new Set());
  filter = signal<Filter>(readFilter());
  splitLanes = signal<LaneKey[]>(readSplit());
  splitEdit = signal<LaneKey[] | null>(null);
  /** Index of the lane the bump bar controls on a split screen. */
  pane = signal(0);
  sel = signal<string | null>(null);
  selStation = signal(0);
  private seen = new Set<string>();
  private first = true;
  private lastHanded: string[] = [];

  split = computed(() => this.filter() === 'split');
  /** Ready orders first (waiting the longest first), then the kitchen queue in the server's order (rush, then soonest due). */
  sorted = computed(() => {
    if (this.view() !== 'active') return this.orders();
    const ready = this.orders().filter((o) => o.fulfillment_status === 'ready')
      .sort((a, b) => (a.ready_at ?? '').localeCompare(b.ready_at ?? ''));
    return [...ready, ...this.orders().filter((o) => o.fulfillment_status !== 'ready')];
  });
  panes = computed<Pane[]>(() => {
    const f = this.filter();
    const defs = f === 'split' ? LANES.filter((l) => this.splitLanes().includes(l.key))
      : f === 'all' ? [null] : [LANES.find((l) => l.key === f) ?? null];
    return defs.map((lane) => {
      const orders = lane ? this.sorted().filter((o) => lane.covers.includes(o.lane)) : this.sorted();
      const upcoming = lane ? this.upcoming().filter((u) => lane.covers.includes(u.lane)) : this.upcoming();
      return { lane, orders, upcoming, late: orders.filter((o) => this.age(o) === 'late').length };
    });
  });
  /** Orders the bump bar moves through: the controlled lane. */
  navList = computed(() => this.panes()[this.split() ? this.pane() : 0]?.orders ?? []);
  selectedId = computed(() => {
    const list = this.navList();
    return list.some((o) => o.order_id === this.sel()) ? this.sel() : list[0]?.order_id ?? null;
  });
  /** Late orders on screen, for the page header. */
  lateCount = computed(() => this.view() === 'active' ? this.panes().reduce((n, p) => n + p.late, 0) : 0);

  constructor() {
    const destroyRef = inject(DestroyRef);
    effect(() => { this.view(); this.orders.set([]); this.load(); });
    this.live.on('kitchen', () => this.load(), destroyRef, 15_000);
    this.live.on('orders', () => this.load(), destroyRef, 30_000);  // hand-offs, accepted online orders, courier updates
    if (this.filter() === 'split' && this.splitLanes().length < 2) this.filter.set('all');
  }

  async load() {
    const view = this.view();
    try {
      const data = await this.api.get<TakeoutBoardData>('/kds/takeout', { view });
      if (view !== this.view()) return;
      if (view === 'active') this.noticeNew(data.orders);
      this.orders.set(data.orders); this.upcoming.set(data.upcoming);
    } catch { /* the page shows offline states */ }
  }

  private noticeNew(rows: TakeoutOrder[]) {
    const fresh = rows.filter((o) => !this.seen.has(o.order_id)).map((o) => o.order_id);
    rows.forEach((o) => this.seen.add(o.order_id));
    if (this.first) { this.first = false; return; }
    if (!fresh.length) return;
    this.fresh.set(new Set(fresh));
    setTimeout(() => this.fresh.set(new Set()), 3500);
    this.arrived.emit(rows.some((o) => fresh.includes(o.order_id) && o.is_rush));
  }

  // ---------- lanes and split screen ----------
  ordersIn(l: LaneDef) { return this.orders().filter((o) => l.covers.includes(o.lane)); }
  setFilter(f: Filter) { this.filter.set(f); localStorage.setItem(FILTER_STORE, f); this.setPane(0); }
  splitLabel() {
    const names = LANES.filter((l) => this.splitLanes().includes(l.key)).map((l) => l.label);
    return names.length >= 2 ? `Split: ${names.join(' | ')}` : 'Split screen';
  }
  splitClick() {
    if (this.split() || this.splitLanes().length < 2) this.splitEdit.set([...this.splitLanes()]);
    else this.setFilter('split');
  }
  overlaps(l: LaneDef, picks: LaneKey[]) {
    return picks.some((k) => k !== l.key && LANES.find((x) => x.key === k)!.covers.some((c) => l.covers.includes(c)));
  }
  togglePick(k: LaneKey) {
    const p = this.splitEdit() ?? [];
    this.splitEdit.set(p.includes(k) ? p.filter((x) => x !== k) : [...p, k]);
  }
  saveSplit(picks: LaneKey[]) {
    this.splitLanes.set(picks); localStorage.setItem(SPLIT_STORE, JSON.stringify(picks));
    this.splitEdit.set(null); this.setFilter('split');
  }
  setPane(i: number) { this.pane.set(i); this.sel.set(null); this.selStation.set(0); }
  switchPane() {
    const n = this.panes().length;
    if (this.split() && n > 1) { this.setPane((this.pane() + 1) % n); this.reveal(); }
  }
  nextPaneName() { const ps = this.panes(); return ps.length ? ps[(this.pane() + 1) % ps.length].lane?.label ?? '' : ''; }
  switchKey() { const k = this.keys.keys().switchPane[0]; return k ? keyLabel(k) : null; }
  /** The split screen dialog is open: the page ignores keys. */
  dialogOpen() { return this.splitEdit() !== null; }

  // ---------- card helpers ----------
  tag(o: TakeoutOrder) { return LANE_TAG[o.lane]; }
  money(c: number) { return formatCents(c); }
  provider(p: string) { return PROVIDER[p] ?? p; }
  deliveryStatus(s: string) { return DELIVERY_STATUS[s] ?? s; }
  doneCount(o: TakeoutOrder) { return o.tickets.filter((t) => t.status === 'done').length; }
  handLabel(o: TakeoutOrder) {
    if (o.lane !== 'delivery') return 'Picked up';
    return o.delivery && o.delivery.provider !== 'own' ? 'To courier' : 'To driver';
  }
  private seconds(o: TakeoutOrder) {
    const end = o.fulfillment_status === 'ready' && o.ready_at ? new Date(o.ready_at).getTime() : this.now();
    return (end - new Date(o.first_fired_at).getTime()) / 1000;
  }
  elapsed(o: TakeoutOrder) { return minutesSeconds(this.seconds(o)); }
  /** Minutes until the promised time (negative: late). */
  private dueIn(o: TakeoutOrder) { return o.promised_at ? (new Date(o.promised_at).getTime() - this.now()) / 60_000 : null; }
  dueText(o: TakeoutOrder) {
    const m = this.dueIn(o);
    if (m === null) return '';
    const n = Math.abs(Math.trunc(m));
    return m >= 0 ? (n === 0 ? 'now' : `in ${n} min`) : `${Math.max(n, 1)} min late`;
  }
  /** Promised orders go amber 5 minutes before they are due and red once late; others age like expo tickets. */
  age(o: TakeoutOrder): 'ok' | 'warn' | 'late' {
    if (this.view() !== 'active' || o.fulfillment_status === 'ready') return 'ok';
    const due = this.dueIn(o);
    if (due !== null) return due < 0 ? 'late' : due <= 5 ? 'warn' : 'ok';
    const s = this.cfg().settings, mins = this.seconds(o) / 60;
    return mins >= s.late_after_minutes ? 'late' : mins >= s.warn_after_minutes ? 'warn' : 'ok';
  }

  // ---------- actions ----------
  async bump(t: KitchenTicket) { await this.run(this.api.post(`/kds/tickets/${t.id}/bump`)); }
  async rush(o: TakeoutOrder) { await this.run(this.api.post(`/kds/orders/${o.order_id}/rush`, { priority: !o.is_rush })); }
  async handOver(o: TakeoutOrder) {
    if (await this.run(this.api.post(`/kds/orders/${o.order_id}/picked-up`))) {
      this.lastHanded.push(o.order_id); this.lastHanded = this.lastHanded.slice(-20);
      this.toasts.success(`#${o.order_number} ${o.lane === 'delivery' ? 'handed to the driver' : 'picked up'}`);
    }
  }
  async undo(o: TakeoutOrder) {
    if (await this.run(this.api.post(`/kds/orders/${o.order_id}/undo-pickup`))) this.toasts.success(`#${o.order_number} is back on the takeout screen`);
  }
  private async undoLast() {
    const id = this.lastHanded.pop();
    if (!id) { this.toasts.show('Nothing handed over on this screen yet', 'warning'); return; }
    if (await this.run(this.api.post(`/kds/orders/${id}/undo-pickup`))) { this.sel.set(id); this.toasts.success('Back on the takeout screen'); }
  }
  private async run(p: Promise<unknown>): Promise<boolean> {
    this.busy.set(true);
    try { await p; return true; } catch (e) { this.toasts.error(e); return false; } finally { this.busy.set(false); await this.load(); }
  }

  /** A bump bar / keyboard action from the page (digit: jump to the Nth order in the controlled lane). */
  key(action: BumpAction | null, digit: number | null) {
    if (action === 'switchPane') { this.switchPane(); return; }
    if (action === 'pageDown' || action === 'pageUp') {
      const ps = document.querySelectorAll<HTMLElement>('app-takeout-board .pane-body');
      const el = ps[this.split() ? this.pane() : 0];
      el?.scrollBy({ top: (action === 'pageDown' ? 1 : -1) * el.clientHeight * 0.9, behavior: 'smooth' });
      return;
    }
    if (action === 'recall' && this.view() === 'active') { this.undoLast(); return; }
    const list = this.navList();
    if (!list.length) return;
    let idx = Math.max(0, list.findIndex((o) => o.order_id === this.selectedId()));
    const o = list[idx];
    const select = (n: number) => { idx = Math.min(Math.max(n, 0), list.length - 1); this.sel.set(list[idx].order_id); this.selStation.set(0); this.reveal(); };
    if (digit !== null) { if (digit <= list.length) select(digit - 1); return; }
    switch (action) {
      case 'next': select(idx + 1); break;
      case 'prev': select(idx - 1); break;
      case 'itemDown': this.selStation.set(Math.min(this.selStation() + 1, o.tickets.length - 1)); break;
      case 'itemUp': this.selStation.set(Math.max(this.selStation() - 1, 0)); break;
      case 'toggleItem': {
        const t = o.tickets[this.selStation()];
        if (t && t.status !== 'done' && this.view() === 'active') this.bump(t);
        break;
      }
      case 'rush': if (this.view() === 'active' && o.fulfillment_status !== 'ready') this.rush(o); break;
      case 'bump': case 'recall': {
        if (this.view() === 'active' && o.fulfillment_status !== 'ready') {
          const left = o.tickets.length - this.doneCount(o);
          this.toasts.show(`#${o.order_number} is not ready: ${left} station${left === 1 ? '' : 's'} still cooking`, 'warning');
          break;
        }
        const after = list[idx + 1] ?? list[idx - 1];
        this.sel.set(after?.order_id ?? null); this.selStation.set(0);
        if (this.view() === 'active') this.handOver(o); else this.undo(o);
        break;
      }
    }
  }
  private reveal() {
    setTimeout(() => document.querySelector(`[data-order-id="${this.selectedId()}"]`)?.scrollIntoView({ block: 'nearest', inline: 'nearest' }));
  }
}

function readFilter(): Filter {
  const v = localStorage.getItem(FILTER_STORE);
  return v === 'all' || v === 'split' || LANES.some((l) => l.key === v) ? (v as Filter) : 'all';
}
function readSplit(): LaneKey[] {
  try {
    const v = JSON.parse(localStorage.getItem(SPLIT_STORE) ?? 'null');
    if (!Array.isArray(v)) return DEFAULT_SPLIT;
    const keys = v.filter((x): x is LaneKey => LANES.some((l) => l.key === x)).slice(0, 3);
    return keys.length >= 2 ? keys : DEFAULT_SPLIT;
  } catch { return DEFAULT_SPLIT; }
}
