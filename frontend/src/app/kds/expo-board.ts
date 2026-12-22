import { DatePipe } from '@angular/common';
import { Component, DestroyRef, computed, effect, inject, input, signal } from '@angular/core';
import { BumpAction } from '../core/bump-bar';
import { Api } from '../core/api';
import { LiveEvents } from '../core/live-events';
import { CHANNEL_LABEL, ExpoOrder, KdsConfig, KitchenTicket, minutesSeconds } from '../core/models';
import { Toasts } from '../shared/toast';

/** Expo (expediter) view of the kitchen display: one card per order with every station's part of it,
 *  so the expo can see what is still cooking, call a rush, and hand the order over once all of it is up. */
@Component({
  selector: 'app-expo-board',
  imports: [DatePipe],
  template: `
    @if (view() === 'active') {
      <div class="d-flex gap-3 mb-2 small text-secondary" data-test="expo-summary">
        <span><span class="badge text-bg-success me-1">{{ readyCount() }}</span>ready to go</span>
        <span><span class="badge text-bg-info me-1">{{ orders().length - readyCount() }}</span>in the kitchen</span>
      </div>
    }
    <div class="board">
      @for (o of sorted(); track o.order_id) {
        <article class="order card" [class]="'age-' + age(o)" [class.ready]="o.fulfillment_status === 'ready'" [class.rush]="o.is_rush"
                 [class.selected]="keyboard() && selectedId() === o.order_id" [attr.data-order-id]="o.order_id"
                 data-test="expo-order">
          <div class="card-header d-flex align-items-start gap-2 py-1 px-2">
            <div class="me-auto lh-sm">
              <div class="fs-4 fw-bold">#{{ o.order_number }}
                @if (o.is_rush) { <span class="badge text-bg-danger align-middle fs-6">RUSH</span> }
                @if (o.fulfillment_status === 'ready') { <span class="badge text-bg-success align-middle fs-6">READY</span> }</div>
              <div class="small">{{ channel(o) }} @if (o.table_label) { · Table {{ o.table_label }} } @else if (o.customer_name) { · {{ o.customer_name }} }
                @if (o.dine_option) { <span class="badge ms-1" [class]="o.dine_option === 'to_go' ? 'text-bg-warning' : 'text-bg-info'">{{ o.dine_option === 'to_go' ? 'TO GO' : 'HERE' }}</span> }</div>
            </div>
            <div class="text-end lh-sm">
              @if (view() === 'active') {
                <div class="fs-4 font-monospace" data-test="expo-elapsed">{{ elapsed(o) }}</div>
                <div class="small">{{ doneCount(o) }}/{{ o.tickets.length }} stations · {{ o.server_name }}</div>
              } @else {
                <div class="small">Handed over</div><div class="fs-5 font-monospace">{{ o.picked_up_at | date: 'HH:mm' }}</div>
              }
            </div>
          </div>
          @for (t of o.tickets; track t.id) {
            <section class="station" [class.done]="t.status === 'done'" data-test="expo-station"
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
                      [disabled]="o.fulfillment_status !== 'ready' || busy()" (click)="handOver(o)" data-test="expo-handover">
                <i class="bi bi-bag-check me-1"></i>{{ o.channel === 'dine_in' ? 'Served' : 'Picked up' }}</button>
              <button class="btn btn-outline-light" (click)="rush(o)" [disabled]="o.fulfillment_status === 'ready'"
                      [attr.aria-label]="o.is_rush ? 'Clear rush' : 'Rush order'" [title]="o.is_rush ? 'Clear rush' : 'Rush order'">
                <i class="bi" [class]="o.is_rush ? 'bi-lightning-fill text-danger' : 'bi-lightning'"></i></button>
            } @else {
              <button class="btn btn-warning flex-grow-1" (click)="undo(o)" data-test="expo-undo"><i class="bi bi-arrow-counterclockwise me-1"></i>Not handed over</button>
            }
          </div>
        </article>
      } @empty {
        <div class="text-secondary text-center p-5 w-100 fs-4">{{ view() === 'active' ? 'No orders in the kitchen' : 'Nothing handed over in the last 12 hours' }}</div>
      }
    </div>`,
  styles: `
    .board { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: .5rem; align-items: start; }
    .order { background: #1d1f22; color: #eee; border: 2px solid #3a3d42; }
    .order .card-header { background: #2b2f34; border-bottom-color: #3a3d42; }
    .order.age-warn { border-color: #ffc107; } .order.age-warn .card-header { background: #5c4a00; }
    .order.age-late { border-color: #dc3545; } .order.age-late .card-header { background: #6b1520; }
    .order.ready { border-color: #198754; } .order.ready .card-header { background: #0f4d2f; }
    .order.rush { border-color: #dc3545; border-width: 3px; }
    .station { border-top: 1px solid #33363b; }
    .order.selected { outline: 4px solid #0dcaf0; outline-offset: 2px; }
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
  `,
})
export class ExpoBoard {
  private api = inject(Api).anon;
  private live = inject(LiveEvents);
  private toasts = inject(Toasts);
  cfg = input.required<KdsConfig>();
  /** Server-adjusted clock, ms. */
  now = input.required<number>();
  view = input<'active' | 'done'>('active');
  orders = signal<ExpoOrder[]>([]);
  busy = signal(false);
  /** Bump bar / keyboard in use: show the selection. */
  keyboard = input(false);
  sel = signal<string | null>(null);
  selStation = signal(0);
  private lastHanded: string[] = [];
  selectedId = computed(() => {
    const list = this.sorted();
    return list.some((o) => o.order_id === this.sel()) ? this.sel() : list[0]?.order_id ?? null;
  });

  readyCount = computed(() => this.orders().filter((o) => o.fulfillment_status === 'ready').length);
  /** Orders waiting to go out first (oldest ready first), then the kitchen queue in the server's order. */
  sorted = computed(() => {
    if (this.view() !== 'active') return this.orders();
    const ready = this.orders().filter((o) => o.fulfillment_status === 'ready')
      .sort((a, b) => (a.ready_at ?? '').localeCompare(b.ready_at ?? ''));
    return [...ready, ...this.orders().filter((o) => o.fulfillment_status !== 'ready')];
  });

  constructor() {
    const destroyRef = inject(DestroyRef);
    effect(() => { this.view(); this.orders.set([]); this.load(); });
    this.live.on('kitchen', () => this.load(), destroyRef, 15_000);
    this.live.on('orders', () => this.load(), destroyRef, 60_000);
  }

  async load() {
    try { this.orders.set(await this.api.get<ExpoOrder[]>('/kds/expo', { view: this.view() })); } catch { /* the page shows offline states */ }
  }

  channel(o: ExpoOrder) { return CHANNEL_LABEL[o.channel]; }
  doneCount(o: ExpoOrder) { return o.tickets.filter((t) => t.status === 'done').length; }
  private seconds(o: ExpoOrder) {
    const end = o.fulfillment_status === 'ready' && o.ready_at ? new Date(o.ready_at).getTime() : this.now();
    return (end - new Date(o.first_fired_at).getTime()) / 1000;
  }
  elapsed(o: ExpoOrder) { return minutesSeconds(this.seconds(o)); }
  age(o: ExpoOrder): 'ok' | 'warn' | 'late' {
    if (this.view() !== 'active' || o.fulfillment_status === 'ready') return 'ok';
    const s = this.cfg().settings, mins = this.seconds(o) / 60;
    return mins >= s.late_after_minutes ? 'late' : mins >= s.warn_after_minutes ? 'warn' : 'ok';
  }

  async bump(t: KitchenTicket) { await this.run(this.api.post(`/kds/tickets/${t.id}/bump`)); }
  async rush(o: ExpoOrder) { await this.run(this.api.post(`/kds/orders/${o.order_id}/rush`, { priority: !o.is_rush })); }
  async handOver(o: ExpoOrder) {
    if (await this.run(this.api.post(`/kds/orders/${o.order_id}/picked-up`))) {
      this.lastHanded.push(o.order_id); this.lastHanded = this.lastHanded.slice(-20);
      this.toasts.success(`#${o.order_number} ${o.channel === 'dine_in' ? 'served' : 'picked up'}`);
    }
  }
  async undo(o: ExpoOrder) {
    if (await this.run(this.api.post(`/kds/orders/${o.order_id}/undo-pickup`))) this.toasts.success(`#${o.order_number} is back on expo`);
  }
  /** A bump bar / keyboard action from the kitchen display (digit: jump to the Nth order). */
  key(action: BumpAction | null, digit: number | null) {
    const list = this.sorted();
    if (action === 'recall' && this.view() === 'active') { this.undoLast(); return; }
    if (!list.length) return;
    let idx = Math.max(0, list.findIndex((o) => o.order_id === this.selectedId()));
    const o = list[idx];
    const select = (n: number) => {
      idx = Math.min(Math.max(n, 0), list.length - 1);
      this.sel.set(list[idx].order_id); this.selStation.set(0);
      setTimeout(() => document.querySelector(`[data-order-id="${list[idx].order_id}"]`)?.scrollIntoView({ block: 'nearest', inline: 'nearest' }));
    };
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
  private async undoLast() {
    const id = this.lastHanded.pop();
    if (!id) { this.toasts.show('Nothing handed over on this screen yet', 'warning'); return; }
    if (await this.run(this.api.post(`/kds/orders/${id}/undo-pickup`))) { this.sel.set(id); this.toasts.success('Back on expo'); }
  }

  private async run(p: Promise<unknown>): Promise<boolean> {
    this.busy.set(true);
    try { await p; return true; } catch (e) { this.toasts.error(e); return false; } finally { this.busy.set(false); await this.load(); }
  }
}
