import { DatePipe, NgTemplateOutlet } from '@angular/common';
import { Component, DestroyRef, HostListener, OnDestroy, OnInit, computed, inject, signal, viewChild } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api, ApiError, toApiError } from '../core/api';
import { LiveEvents } from '../core/live-events';
import { CHANNEL_LABEL, KdsConfig, KitchenTicket, TicketItem, minutesSeconds } from '../core/models';
import { PrinterRelayButton } from '../shared/printer-relay';
import { ExpoBoard } from './expo-board';
import { TakeoutBoard } from './takeout-board';
import { BumpBarSettings } from './bump-bar-settings';
import { BumpAction, BumpBarKeys, digitOf, keyId, keyLabel } from '../core/bump-bar';
import { Modal } from '../shared/modal';
import { PrintRelay } from '../core/print-relay';

type View = 'active' | 'done';
/** Station filter value for the expo view (whole orders). */
const EXPO = 'expo';
/** Station filter value for the takeout screen (pickup and delivery orders). */
const TAKEOUT = 'takeout';
/** Station filter value for the split screen (two or three stations side by side). */
const SPLIT = 'split';
const SPLIT_STORE = 'kds.split';

/** Kitchen display. Runs unattended on a screen registered as a "Kitchen display" (line stations), an
 *  "Expo display" (whole orders and hand-off) or a "Takeout display" (pickup and delivery orders and their hand-off)
 *  device: the device cookie is its credential, no staff PIN. The device's role decides which one it shows. Updates arrive over Server-Sent Events. */
@Component({
  selector: 'app-kds',
  imports: [RouterLink, DatePipe, NgTemplateOutlet, PrinterRelayButton, ExpoBoard, TakeoutBoard, BumpBarSettings, Modal],
  template: `
    @if (state() === 'loading') {
      <div class="vh-100 d-flex align-items-center justify-content-center bg-dark"><span class="spinner-border text-light"></span></div>
    } @else if (state() !== 'ready') {
      <div class="vh-100 d-flex align-items-center justify-content-center bg-dark text-light p-3">
        <div class="text-center" style="max-width: 480px">
          <i class="bi bi-display display-4 text-secondary"></i>
          @if (state() === 'unregistered') {
            <h1 class="h4 mt-2">This screen is not registered</h1>
            <p class="text-secondary">A manager must sign in to the back office on this screen and register it under
              <strong>Devices → Register this device</strong> as a <strong>Kitchen display</strong>, an <strong>Expo display</strong>
              or a <strong>Takeout display</strong>.</p>
          } @else if (state() === 'wrong_role') {
            <h1 class="h4 mt-2">This device is not a kitchen, expo or takeout display</h1>
            <p class="text-secondary">It is registered for another use. Register it again as a <strong>Kitchen display</strong>,
              an <strong>Expo display</strong> or a <strong>Takeout display</strong>.</p>
          } @else {
            <h1 class="h4 mt-2">Cannot reach the server</h1>
            <p class="text-secondary">Retrying…</p>
          }
          <a class="btn btn-outline-light" routerLink="/admin/devices">Back office</a>
        </div>
      </div>
    } @else {
      <div class="kds vh-100 d-flex flex-column" [class.armed]="armed()">
        <header class="d-flex align-items-center gap-2 px-2 py-1 border-bottom border-secondary flex-nowrap">
          <span class="fw-semibold text-truncate me-2">{{ cfg()!.location_name }} <span class="text-secondary">· {{ cfg()!.device_name }}</span></span>
          @if (isExpo()) {
            <span class="badge text-bg-warning fs-6 me-auto" data-test="expo-label"><i class="bi bi-grid-3x3-gap me-1"></i>Expo · whole orders</span>
          } @else if (isTakeout()) {
            <span class="badge text-bg-info fs-6 me-auto" data-test="takeout-label"><i class="bi bi-bag me-1"></i>Takeout · pickup and delivery</span>
          } @else {
          <div class="stations d-flex gap-1 overflow-auto me-auto flex-grow-1">
            <button class="btn btn-sm" [class]="station() === null ? 'btn-light' : 'btn-outline-light'" (click)="pickStation(null)">
              All <span class="badge text-bg-secondary ms-1">{{ countFor(null) }}</span></button>
            <button class="btn btn-sm text-nowrap" [class]="station() === SPLIT ? 'btn-light' : 'btn-outline-light'" (click)="splitClick()"
                    data-test="split-tab" [title]="station() === SPLIT ? 'Change the stations on this split screen' : 'Show two or three stations side by side'">
              <i class="bi bi-layout-split me-1"></i>{{ splitLabel() }}</button>
            @for (s of cfg()!.stations; track s.id) {
              <button class="btn btn-sm text-nowrap" [class]="station() === s.id ? 'btn-light' : 'btn-outline-light'" (click)="pickStation(s.id)">
                {{ s.name }} <span class="badge text-bg-secondary ms-1">{{ countFor(s.id) }}</span></button>
            }
          </div>
          }
          <div class="btn-group btn-group-sm flex-shrink-0 text-nowrap">
            <button class="btn" [class]="view() === 'active' ? 'btn-light' : 'btn-outline-light'" (click)="setView('active')">Open</button>
            <button class="btn" [class]="view() === 'done' ? 'btn-light' : 'btn-outline-light'" (click)="setView('done')" data-test="recall-view">
              <i class="bi bi-arrow-counterclockwise me-1"></i>{{ station() === EXPO || station() === TAKEOUT ? 'Handed over' : 'Recall' }}</button>
          </div>
          @if (station() === SPLIT && panes().length > 1) {
            <button class="btn btn-sm btn-info fw-semibold text-nowrap" (click)="switchPane()" data-test="switch-pane"
                    title="Move the bump bar to the next station on this screen">
              <i class="bi bi-arrow-left-right me-1"></i>Switch to {{ nextPaneName() }}
              @if (switchKey(); as k) { <span class="badge text-bg-dark ms-1">{{ k }}</span> }</button>
          }
          @let lateNow = isTakeout() ? (takeout()?.lateCount() ?? 0) : late();
          @if (lateNow > 0) { <span class="badge text-bg-danger fs-6" data-test="late-count"><i class="bi bi-alarm me-1"></i>{{ lateNow }} late</span> }
          <span class="fs-5 font-monospace ms-1">{{ now() | date: 'HH:mm' }}</span>
          <app-printer-relay [dark]="true" />
          <button class="btn btn-sm btn-outline-light" (click)="keysOpen.set('edit')" aria-label="Bump bar and keys" title="Bump bar and keys"
                  data-test="bump-settings"><i class="bi bi-keyboard"></i></button>
          <button class="btn btn-sm btn-outline-light" (click)="fullscreen()" aria-label="Full screen"><i class="bi bi-arrows-fullscreen"></i></button>
        </header>

        <main class="flex-grow-1" [class]="station() === SPLIT ? 'overflow-hidden p-0 d-flex' : station() === TAKEOUT ? 'overflow-hidden p-0 d-flex flex-column' : 'overflow-auto p-2'">
          @if (station() === TAKEOUT) {
            <app-takeout-board [cfg]="cfg()!" [now]="now() + skew" [view]="view()" [keyboard]="kbd()" (arrived)="beep($event)" />
          } @else if (station() === EXPO) {
            <app-expo-board [cfg]="cfg()!" [now]="now() + skew" [view]="view()" [keyboard]="kbd()" />
          } @else if (station() === SPLIT) {
            <div class="panes">
              @for (p of panes(); track p.station.id; let pi = $index) {
                <section class="pane" [class.active]="pi === pane()" data-test="split-pane">
                  <div class="pane-head d-flex align-items-center gap-2 px-2 py-1" role="button" (click)="setPane(pi)"
                       [style.border-top-color]="p.station.color || '#6c757d'">
                    <span class="fs-5 fw-bold text-truncate">{{ p.station.name }}</span>
                    <span class="badge text-bg-secondary">{{ p.tickets.length }} {{ view() === 'active' ? 'open' : 'done' }}</span>
                    @if (p.late) { <span class="badge text-bg-danger"><i class="bi bi-alarm me-1"></i>{{ p.late }} late</span> }
                    @if (pi === pane()) { <span class="ms-auto badge text-bg-info fs-6" data-test="controlling"><i class="bi bi-keyboard me-1"></i>Controlling</span> }
                    @else { <span class="ms-auto small text-secondary text-nowrap">Tap to control</span> }
                  </div>
                  <div class="board pane-board p-2">
                    @for (t of p.tickets; track t.id) { <ng-container *ngTemplateOutlet="ticketCard; context: { $implicit: t }" /> }
                    @empty { <div class="text-secondary text-center p-4 fs-5">{{ view() === 'active' ? 'No open tickets' : 'Nothing completed' }}</div> }
                  </div>
                </section>
              }
            </div>
          } @else {
          <div class="board">
            @for (t of shown(); track t.id) { <ng-container *ngTemplateOutlet="ticketCard; context: { $implicit: t }" /> }
            @empty {
              <div class="text-secondary text-center p-5 w-100 fs-4">{{ view() === 'active' ? 'No open tickets' : 'Nothing completed in the last 12 hours' }}</div>
            }
          </div>
          }
        </main>
        <ng-template #ticketCard let-t>
      <article class="ticket card" [class]="'age-' + age(t)" [class.rush]="t.priority" [class.fresh]="fresh().has(t.id)" data-test="ticket"
               [class.selected]="kbd() && selectedId() === t.id" [attr.data-ticket-id]="t.id">
        <div class="card-header d-flex align-items-start gap-2 py-1 px-2">
          <div class="me-auto lh-sm">
            <div class="fs-4 fw-bold">#{{ t.order_number }}
              @if (t.priority) { <span class="badge text-bg-danger align-middle fs-6">RUSH</span> }
              @if (t.recall_count) { <span class="badge text-bg-warning align-middle fs-6">RECALLED</span> }</div>
            <div class="small">{{ channel(t) }} @if (t.table_label) { · Table {{ t.table_label }} } @else if (t.customer_name) { · {{ t.customer_name }} }
              @if (t.dine_option) { <span class="badge ms-1" [class]="t.dine_option === 'to_go' ? 'text-bg-warning' : 'text-bg-info'" data-test="ticket-dine">{{ t.dine_option === 'to_go' ? 'TO GO' : 'HERE' }}</span> }
              @if (station() === null) { · <strong>{{ t.station_name }}</strong> }
              @if (t.fire_number > 1) { · send {{ t.fire_number }} }</div>
          </div>
          <div class="text-end lh-sm">
            <div class="fs-4 font-monospace" data-test="elapsed">{{ elapsed(t) }}</div>
            <div class="small">{{ t.server_name }}</div>
          </div>
        </div>
        <ul class="list-group list-group-flush">
          @for (i of t.items; track i.id) {
            <li class="list-group-item item px-2 py-1" [class.ready]="i.status === 'ready'" [class.voided]="i.status === 'voided'"
                [class.selected]="kbd() && selectedId() === t.id && selItem() === $index"
                (click)="toggle(t, i)" role="button">
              <div class="d-flex"><span class="qty me-2">{{ i.quantity }}</span>
                <span class="me-auto fw-semibold">{{ i.name }}@if (i.variant_name) { <span class="fw-normal"> · {{ i.variant_name }}</span> }</span>
                @if (i.status === 'ready') { <i class="bi bi-check-circle-fill text-success"></i> }
                @if (i.status === 'voided') { <span class="badge text-bg-danger">VOID</span> }</div>
              @for (m of i.modifiers; track $index) { <div class="mod">{{ m }}</div> }
              @if (i.notes) { <div class="note"><i class="bi bi-exclamation-circle me-1"></i>{{ i.notes }}</div> }
              @if (i.seat) { <div class="small text-secondary">Seat {{ i.seat }}</div> }
            </li>
          }
        </ul>
        @if (t.order_notes) { <div class="px-2 py-1 note border-top">{{ t.order_notes }}</div> }
        <div class="card-footer d-flex gap-1 p-1">
          @if (view() === 'active') {
            @if (t.status === 'new') { <button class="btn btn-outline-light flex-grow-1" (click)="act(t, 'start')">Start</button> }
            <button class="btn btn-success flex-grow-1 fw-semibold" (click)="act(t, 'bump')" data-test="bump"><i class="bi bi-check2-all me-1"></i>Done</button>
            <button class="btn btn-outline-light" (click)="priority(t)" [attr.aria-label]="t.priority ? 'Clear rush' : 'Mark rush'"
                    [title]="t.priority ? 'Clear rush' : 'Mark rush'"><i class="bi" [class]="t.priority ? 'bi-lightning-fill text-danger' : 'bi-lightning'"></i></button>
            @let pr = printed()?.id === t.id ? printed() : null;
            <button class="btn" [class]="pr ? (pr.ok ? 'btn-success' : 'btn-danger') : 'btn-outline-light'" (click)="act(t, 'reprint')"
                    aria-label="Reprint" [title]="pr?.text ?? 'Reprint'" data-test="reprint">
              <i class="bi" [class]="pr ? (pr.ok ? 'bi-check-lg' : 'bi-printer-fill') : 'bi-printer'"></i>
              @if (pr && !pr.ok) { <span class="small ms-1">{{ pr.text }}</span> }</button>
          } @else {
            <span class="small text-secondary align-self-center me-auto ms-1">Done {{ t.done_at | date: 'HH:mm' }}</span>
            <button class="btn btn-warning" (click)="act(t, 'recall')" data-test="recall"><i class="bi bi-arrow-counterclockwise me-1"></i>Recall</button>
          }
        </div>
      </article>
        </ng-template>
        @if (splitEdit(); as picks) {
          <app-modal title="Split this screen" (closed)="splitEdit.set(null)">
            <p class="small text-secondary">Choose two or three stations. Each gets an equal part of the screen. The bump bar controls one
              station at a time: use <strong>Switch</strong> (or tap a station's header) to move it to the next.</p>
            @for (s of cfg()!.stations; track s.id) {
              <div class="form-check fs-5">
                <input class="form-check-input" type="checkbox" [id]="'sp-' + s.id" [checked]="picks.includes(s.id)"
                       [disabled]="!picks.includes(s.id) && picks.length >= 3" (change)="togglePick(s.id)">
                <label class="form-check-label" [for]="'sp-' + s.id">{{ s.name }}</label>
              </div>
            }
            <div class="small text-secondary mt-2">{{ picks.length < 2 ? 'Pick at least two.' : picks.length + ' stations side by side.' }}</div>
            <div footer>
              <button class="btn btn-secondary" (click)="splitEdit.set(null)">Cancel</button>
              <button class="btn btn-primary" [disabled]="picks.length < 2" (click)="saveSplit(picks)" data-test="split-save">Show split screen</button>
            </div>
          </app-modal>
        }
        @if (keysOpen(); as mode) { <app-bump-bar-settings [editable]="mode === 'edit'" [expo]="isExpo()" [takeout]="isTakeout()" (closed)="keysOpen.set(null)" /> }
        @if (!armed()) {
          <button class="arm btn btn-primary btn-lg shadow" (click)="arm()"><i class="bi bi-volume-up me-2"></i>Tap to start (enables sound)</button>
        }
      </div>
    }`,
  styles: `
    :host { display: block; user-select: none; -webkit-user-select: none; }
    .kds { background: #111; color: #eee; }
    .board { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: .5rem; align-items: start; }
    .ticket { background: #1d1f22; color: #eee; border: 2px solid #3a3d42; }
    .ticket .card-header { background: #2b2f34; border-bottom-color: #3a3d42; }
    .ticket.age-warn { border-color: #ffc107; } .ticket.age-warn .card-header { background: #5c4a00; }
    .ticket.age-late { border-color: #dc3545; } .ticket.age-late .card-header { background: #6b1520; }
    .ticket.rush { box-shadow: 0 0 0 3px #dc3545 inset; }
    .ticket.fresh { animation: flash 1s ease-in-out 3; }
    @keyframes flash { 50% { border-color: #0dcaf0; box-shadow: 0 0 18px #0dcaf0; } }
    .list-group-item { background: transparent; color: inherit; border-color: #33363b; cursor: pointer; }
    .item .qty { font-weight: 700; min-width: 1.5rem; }
    .item.ready { color: #6c757d; } .item.ready .fw-semibold { text-decoration: line-through; }
    .item.voided { color: #dc3545; text-decoration: line-through; }
    .mod { padding-left: 1.9rem; font-size: .9rem; color: #c8c8c8; }
    .note { padding-left: 1.9rem; color: #ffda6a; font-style: italic; }
    .card-footer { background: transparent; border-top-color: #3a3d42; }
    .card-footer .btn { min-height: 44px; }
    .ticket.selected { outline: 4px solid #0dcaf0; outline-offset: 2px; }
    .item.selected { background: rgba(13, 202, 240, .22); box-shadow: inset 4px 0 0 #0dcaf0; }
    .panes { display: flex; flex: 1; min-height: 0; gap: 3px; background: #2b2f34; }
    .pane { flex: 1 1 0; min-width: 0; display: flex; flex-direction: column; background: #111; }
    .pane-head { background: #1b1d20; border-top: 4px solid #6c757d; cursor: pointer; }
    .pane.active .pane-head { background: #0d2f36; }
    .pane-board { flex: 1; overflow: auto; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); align-content: start; }
    header > * { flex-shrink: 0; }
    header > .stations { flex-shrink: 1; min-width: 0; scrollbar-width: none; }
    .stations .btn { flex-shrink: 0; white-space: nowrap; }
    .arm { position: fixed; bottom: 1.5rem; left: 50%; transform: translateX(-50%); }
  `,
})
export class KdsPage implements OnInit, OnDestroy {
  private api = inject(Api).anon;
  private live = inject(LiveEvents);
  private printRelay = inject(PrintRelay);
  private destroyRef = inject(DestroyRef);
  state = signal<'loading' | 'ready' | 'unregistered' | 'wrong_role' | 'offline'>('loading');
  cfg = signal<KdsConfig | null>(null);
  tickets = signal<KitchenTicket[]>([]);
  station = signal<string | null>(localStorage.getItem('kds.station') || null);
  view = signal<View>('active');
  now = signal(Date.now());
  fresh = signal<Set<string>>(new Set());
  armed = signal(false);
  readonly EXPO = EXPO;
  /** An Expo display shows whole orders only; a Kitchen display shows the line stations and never the expo view. */
  isExpo = computed(() => this.cfg()?.device_role === 'expo');
  /** A Takeout display shows pickup and delivery orders only, never the line stations or dine-in orders. */
  isTakeout = computed(() => this.cfg()?.device_role === 'takeout');
  readonly TAKEOUT = TAKEOUT;
  readonly SPLIT = SPLIT;
  // ---- split screen ----
  /** Station ids on this screen's split view (saved in this browser). */
  split = signal<string[]>(readSplit());
  /** Index of the section the bump bar controls. */
  pane = signal(0);
  splitEdit = signal<string[] | null>(null);
  /** The split stations still active, in station order: every section gets an equal share of the screen. */
  splitStations = computed(() => (this.cfg()?.stations ?? []).filter((s) => this.split().includes(s.id)).slice(0, 3));
  panes = computed(() => this.splitStations().map((station) => {
    const tickets = this.tickets().filter((t) => t.station_id === station.id);
    return { station, tickets, late: this.view() === 'active' ? tickets.filter((t) => this.age(t) === 'late').length : 0 };
  }));
  /** Tickets the bump bar moves through: the controlled section on a split screen, else everything shown. */
  navList = computed(() => this.station() === SPLIT ? this.panes()[this.pane()]?.tickets ?? [] : this.shown());
  skew = 0; // server clock minus local clock, ms
  private seen = new Set<string>();
  private first = true;
  private timer: ReturnType<typeof setInterval> | null = null;
  private cfgTimer: ReturnType<typeof setInterval> | null = null;
  private audio: AudioContext | null = null;
  // ---- bump bar / keyboard ----
  private keys = inject(BumpBarKeys);
  private expo = viewChild(ExpoBoard);
  takeout = viewChild(TakeoutBoard);
  /** True once a key was used; the selection outline shows until the screen is touched again. */
  kbd = signal(false);
  sel = signal<string | null>(null);
  selItem = signal(0);
  keysOpen = signal<'edit' | 'help' | null>(null);
  private lastBumped: string[] = [];
  /** Result of the last reprint: the ticket's printer button turns green (sent) or red (no printer). Line screens show no popups:
   *  the ticket itself shows what happened, and after a failed action the board reloads to the server's state. */
  printed = signal<{ id: string; ok: boolean; text: string } | null>(null);
  /** The selected ticket, falling back to the first one when it left the screen. */
  selectedId = computed(() => {
    const list = this.navList();
    return list.some((t) => t.id === this.sel()) ? this.sel() : list[0]?.id ?? null;
  });

  shown = computed(() => {
    const st = this.station();
    if (st === SPLIT) { const ids = new Set(this.splitStations().map((s) => s.id)); return this.tickets().filter((t) => ids.has(t.station_id ?? '')); }
    return this.tickets().filter((t) => st === null || st === EXPO || t.station_id === st);
  });
  late = computed(() => this.view() === 'active' ? this.shown().filter((t) => this.age(t) === 'late').length : 0);

  async ngOnInit() {
    this.timer = setInterval(() => this.now.set(Date.now()), 1000);
    await this.loadConfig();
  }
  ngOnDestroy() { if (this.timer) clearInterval(this.timer); if (this.cfgTimer) clearInterval(this.cfgTimer); }

  private async loadConfig() {
    try {
      const cfg = await this.api.get<KdsConfig>('/kds/config');
      this.skew = new Date(cfg.server_time).getTime() - Date.now();
      this.cfg.set(cfg);
      this.checkStation();
      this.applyKeys(cfg);
      await this.load();
      if (this.state() !== 'ready') {
        this.state.set('ready');
        this.live.on('kitchen', () => this.load(), this.destroyRef, 15_000);
        this.live.on('config', () => this.refreshConfig(), this.destroyRef, 120_000);  // stations, timers, shared keys
        this.printRelay.start(this.destroyRef);  // USB / Bluetooth printers attached to this screen
      }
    } catch (e) {
      const err = toApiError(e);
      if (err.code === 'device_not_registered' || err.code === 'device_disabled') this.state.set('unregistered');
      else if (err.code === 'wrong_device_role') this.state.set('wrong_role');
      else { this.state.set('offline'); setTimeout(() => this.loadConfig(), 5000); }
    }
  }

  private applyKeys(cfg: KdsConfig) {
    const s = cfg.settings;
    this.keys.clockSkew = this.skew;
    this.keys.setShared({ keys: s.bump_keys ?? null, updatedAt: s.bump_keys_updated_at ?? null, updatedBy: s.bump_keys_updated_by ?? null });
  }

  private async refreshConfig() {
    try { const cfg = await this.api.get<KdsConfig>('/kds/config'); this.cfg.set(cfg); this.checkStation(); this.applyKeys(cfg); } catch { /* keep the last one */ }
  }

  /** Fall back to "All" when the chosen station (or too many split stations) was removed or turned off. */
  private checkStation() {
    const st = this.station(), stations = this.cfg()!.stations;
    if (this.isExpo()) { if (st !== EXPO) this.station.set(EXPO); return; }  // not saved: the line view stays as it was
    if (this.isTakeout()) { if (st !== TAKEOUT) this.station.set(TAKEOUT); return; }
    if (st === EXPO || st === TAKEOUT) this.pickStation(null);  // a line screen never shows expo or takeout
    else if (st === SPLIT) { if (this.splitStations().length < 2) this.pickStation(null); else if (this.pane() >= this.panes().length) this.pane.set(0); }
    else if (st && st !== EXPO && !stations.some((s) => s.id === st)) this.pickStation(null);
  }

  // ---------- split screen ----------
  splitLabel() {
    const names = this.splitStations().map((s) => s.name);
    return names.length >= 2 ? `Split: ${names.join(' | ')}` : 'Split screen';
  }
  splitClick() {
    if (this.station() === SPLIT || this.splitStations().length < 2) this.splitEdit.set(this.splitStations().map((s) => s.id));
    else this.pickStation(SPLIT);
  }
  togglePick(id: string) {
    const p = this.splitEdit() ?? [];
    this.splitEdit.set(p.includes(id) ? p.filter((x) => x !== id) : p.length < 3 ? [...p, id] : p);
  }
  saveSplit(ids: string[]) {
    this.split.set(ids);
    localStorage.setItem(SPLIT_STORE, JSON.stringify(ids));
    this.splitEdit.set(null);
    this.setPane(0);
    this.pickStation(SPLIT);
  }
  setPane(i: number) {
    this.pane.set(i);
    this.sel.set(null); this.selItem.set(0);
  }
  switchPane() {
    const n = this.panes().length;
    if (n > 1) { this.setPane((this.pane() + 1) % n); this.reveal(); }
  }
  nextPaneName() { const ps = this.panes(); return ps.length ? ps[(this.pane() + 1) % ps.length].station.name : ''; }
  switchKey() { const k = this.keys.keys().switchPane[0]; return k ? keyLabel(k) : null; }

  async load() {
    if (this.isTakeout()) return;  // the takeout board loads its own orders (and never the line's dine-in tickets)
    try {
      const rows = await this.api.get<KitchenTicket[]>('/kds/tickets', { view: this.view() });
      if (this.view() === 'active') this.noticeNew(rows);
      this.tickets.set(rows);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) this.state.set('unregistered');
    }
  }

  private noticeNew(rows: KitchenTicket[]) {
    const fresh = rows.filter((t) => !this.seen.has(t.id)).map((t) => t.id);
    rows.forEach((t) => this.seen.add(t.id));
    if (this.first) { this.first = false; return; }
    if (!fresh.length) return;
    this.fresh.set(new Set(fresh));
    setTimeout(() => this.fresh.set(new Set()), 3500);
    this.beep(rows.some((t) => fresh.includes(t.id) && t.priority));
  }

  countFor(stationId: string | null) {
    if (this.view() !== 'active') return '';
    return this.tickets().filter((t) => stationId === null || t.station_id === stationId).length;
  }
  pickStation(id: string | null) {
    this.station.set(id); localStorage.setItem('kds.station', id ?? ''); }
  setView(v: View) { this.view.set(v); this.tickets.set([]); this.load(); }
  channel(t: KitchenTicket) { return CHANNEL_LABEL[t.channel]; }

  private seconds(t: KitchenTicket) { return (this.now() + this.skew - new Date(t.fired_at).getTime()) / 1000; }
  elapsed(t: KitchenTicket) { return minutesSeconds(this.seconds(t)); }
  age(t: KitchenTicket): 'ok' | 'warn' | 'late' {
    if (this.view() !== 'active') return 'ok';
    const s = this.cfg()!.settings, mins = this.seconds(t) / 60;
    return mins >= s.late_after_minutes ? 'late' : mins >= s.warn_after_minutes ? 'warn' : 'ok';
  }

  async toggle(t: KitchenTicket, i: TicketItem) {
    if (this.view() !== 'active' || i.status === 'voided') return;
    await this.update(t, this.api.post<KitchenTicket>(`/kds/tickets/${t.id}/items/${i.id}/toggle`));
  }
  async priority(t: KitchenTicket) {
    await this.update(t, this.api.post<KitchenTicket>(`/kds/tickets/${t.id}/priority`, { priority: !t.priority }));
  }
  async act(t: KitchenTicket, action: 'start' | 'bump' | 'recall' | 'reprint') {
    if (action === 'reprint') { await this.reprint(t); return; }
    try {
      const r = await this.api.post<KitchenTicket | null>(`/kds/tickets/${t.id}/${action}`);
      if (action === 'bump') { this.lastBumped.push(t.id); this.lastBumped = this.lastBumped.slice(-20); }
      if (action === 'bump' || action === 'recall') this.tickets.update((ts) => ts.filter((x) => x.id !== t.id));
      else if (r) this.tickets.update((ts) => ts.map((x) => (x.id === t.id ? r : x)));
    } catch { this.load(); }
  }
  private async reprint(t: KitchenTicket) {
    let r: { id: string; ok: boolean; text: string };
    try { await this.api.post(`/kds/tickets/${t.id}/reprint`); r = { id: t.id, ok: true, text: 'Sent to the printer' }; }
    catch (e) { const err = toApiError(e); r = { id: t.id, ok: false, text: err.code === 'no_printer' ? 'No printer' : 'Not printed' }; }
    this.printed.set(r);
    setTimeout(() => { if (this.printed() === r) this.printed.set(null); }, r.ok ? 2000 : 4000);
  }
  private async update(t: KitchenTicket, p: Promise<KitchenTicket>) {
    try { const r = await p; this.tickets.update((ts) => ts.map((x) => (x.id === t.id ? r : x))); }
    catch { this.load(); }
  }

  // ---------- bump bar / keyboard ----------
  @HostListener('window:pointerdown') onPointer() { this.kbd.set(false); }

  @HostListener('window:keydown', ['$event'])
  onKey(e: KeyboardEvent) {
    if (this.state() !== 'ready' || e.defaultPrevented) return;
    if (this.keysOpen() === 'help') { e.preventDefault(); this.keysOpen.set(null); return; }
    if (this.keysOpen()) return;
    const el = e.target as HTMLElement | null;
    if (el && (el.isContentEditable || ['INPUT', 'SELECT', 'TEXTAREA'].includes(el.tagName))) return;
    if (this.splitEdit() || this.takeout()?.dialogOpen() || document.querySelector('.modal.d-block')) return;  // another dialog (printers, split) is open
    const id = keyId(e);
    if (!id) return;
    const action = this.keys.actionFor(id), digit = digitOf(id);
    if (!action && digit === null) return;
    e.preventDefault();
    (document.activeElement as HTMLElement | null)?.blur?.();  // a focused on-screen button must not react to Space/Enter too
    if (e.repeat && (action === 'bump' || action === 'recall')) return;  // a held button must not bump a row of tickets
    if (!this.armed()) this.arm();
    this.kbd.set(true);
    switch (action) {
      case 'help': this.keysOpen.set('help'); return;
      case 'switchView': this.setView(this.view() === 'active' ? 'done' : 'active'); return;
    }
    if (this.station() === TAKEOUT) { this.takeout()?.key(action, digit); return; }
    switch (action) {
      case 'switchPane': if (this.station() === SPLIT) this.switchPane(); return;
      case 'pageDown': case 'pageUp': {
        const main = document.querySelector(this.station() === SPLIT ? '.kds .pane.active .pane-board' : '.kds main');
        main?.scrollBy({ top: (action === 'pageDown' ? 1 : -1) * main.clientHeight * 0.9, behavior: 'smooth' });
        return;
      }
    }
    if (this.station() === EXPO) { this.expo()?.key(action, digit); return; }
    this.ticketKey(action, digit);
  }

  private ticketKey(action: BumpAction | null, digit: number | null) {
    const list = this.navList();
    if (action === 'recall' && this.view() === 'active') { this.recallLast(); return; }
    if (!list.length) return;
    let idx = Math.max(0, list.findIndex((t) => t.id === this.selectedId()));
    const t = list[idx];
    const select = (n: number) => { idx = Math.min(Math.max(n, 0), list.length - 1); this.sel.set(list[idx].id); this.selItem.set(0); this.reveal(); };
    if (digit !== null) { if (digit <= list.length) select(digit - 1); return; }
    switch (action) {
      case 'next': select(idx + 1); break;
      case 'prev': select(idx - 1); break;
      case 'itemDown': this.selItem.set(Math.min(this.selItem() + 1, t.items.length - 1)); break;
      case 'itemUp': this.selItem.set(Math.max(this.selItem() - 1, 0)); break;
      case 'toggleItem': { const it = t.items[this.selItem()]; if (it) this.toggle(t, it); break; }
      case 'start': if (t.status === 'new' && this.view() === 'active') this.act(t, 'start'); break;
      case 'rush': if (this.view() === 'active') this.priority(t); break;
      case 'reprint': this.act(t, 'reprint'); break;
      case 'bump': case 'recall': {
        // keep the cursor in place: the next ticket slides into the bumped one's spot
        const after = list[idx + 1] ?? list[idx - 1];
        this.sel.set(after?.id ?? null); this.selItem.set(0);
        this.act(t, this.view() === 'active' ? 'bump' : 'recall');
        break;
      }
    }
  }

  private async recallLast() {
    const id = this.lastBumped.pop();
    if (!id) return;
    try {
      const t = await this.api.post<KitchenTicket>(`/kds/tickets/${id}/recall`);
      this.sel.set(t.id); this.selItem.set(0);
      await this.load(); this.reveal();
    } catch { this.load(); }
  }

  private reveal() {
    setTimeout(() => document.querySelector(`[data-ticket-id="${this.selectedId()}"]`)?.scrollIntoView({ block: 'nearest', inline: 'nearest' }));
  }

  arm() {
    this.armed.set(true);
    try { this.audio = new AudioContext(); } catch { this.audio = null; }
    this.beep(false);
  }
  beep(urgent: boolean) {
    const ctx = this.audio;
    if (!ctx) return;
    const tones = urgent ? [880, 660, 880, 660] : [880, 1175];
    tones.forEach((f, n) => {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = f; o.connect(g); g.connect(ctx.destination);
      const at = ctx.currentTime + n * 0.18;
      g.gain.setValueAtTime(0.25, at); g.gain.exponentialRampToValueAtTime(0.001, at + 0.16);
      o.start(at); o.stop(at + 0.17);
    });
  }
  fullscreen() {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => undefined);
    else document.documentElement.requestFullscreen?.().catch(() => undefined);
  }
}

function readSplit(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(SPLIT_STORE) ?? '[]');
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string').slice(0, 3) : [];
  } catch { return []; }
}
