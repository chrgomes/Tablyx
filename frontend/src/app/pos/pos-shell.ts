import { Component, DestroyRef, HostListener, OnInit, inject, signal } from '@angular/core';
import { Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { Api, toApiError } from '../core/api';
import { LiveEvents } from '../core/live-events';
import { AssistanceRequest, CHANNEL_LABEL, OnlineOrder, ReadyOrder } from '../core/models';
import { ClockStatus } from '../core/phase6';
import { FormsModule } from '@angular/forms';
import { Modal } from '../shared/modal';
import { MoneyPipe, toCents } from '../shared/money';
import { MyShift } from '../core/analytics';
import { PosSession } from '../core/pos-session';
import { PinPad } from '../shared/pin-pad';
import { PrinterRelayButton } from '../shared/printer-relay';
import { PrintRelay } from '../core/print-relay';
import { BillingBanner } from '../shared/billing-banner';
import { FeedbackButton } from '../shared/feedback-button';
import { Toasts } from '../shared/toast';
import { PosStore } from './pos-store';
import { OfflinePos } from './offline-pos';
import { OfflineService } from '../core/offline';
import { StopButton } from './stop-button';

import { CustomerDisplay } from './customer-display';
@Component({
  selector: 'app-pos-shell',
  imports: [RouterOutlet, RouterLink, RouterLinkActive, PinPad, PrinterRelayButton, FormsModule, Modal, MoneyPipe, FeedbackButton, BillingBanner, OfflinePos, StopButton],
  template: `
    @if (!session.deviceChecked()) {
      <div class="vh-100 d-flex align-items-center justify-content-center"><span class="spinner-border"></span></div>
    } @else if (!session.device()) {
      <div class="vh-100 d-flex align-items-center justify-content-center bg-body-tertiary p-3">
        <div class="card shadow-sm" style="max-width: 460px">
          <div class="card-body p-4 text-center">
            <i class="bi bi-tablet-landscape display-4 text-secondary"></i>
            <h1 class="h4 mt-2">This device is not a registered terminal</h1>
            <p class="text-secondary">A manager must sign in to the back office on this device and register it under
              <strong>Devices → Register this device</strong>.</p>
            <a class="btn btn-primary" routerLink="/admin/devices">Go to back office</a>
            @if (offline()) { <p class="small text-danger mt-3 mb-0">Cannot reach the server.</p> }
          </div>
        </div>
      </div>
    } @else if (session.device()!.device.role !== 'pos') {
      <div class="vh-100 d-flex align-items-center justify-content-center bg-body-tertiary p-3">
        <div class="card shadow-sm text-center p-4" style="max-width: 460px">
          <h1 class="h4">This device is a {{ session.device()!.device.role === 'kds' ? 'kitchen display' : session.device()!.device.role === 'customer_display' ? 'customer display' : 'pickup board' }}</h1>
          <p class="text-secondary">It cannot be used to take orders.</p>
          <a class="btn btn-primary" [routerLink]="session.device()!.device.role === 'kds' ? '/kds' : session.device()!.device.role === 'customer_display' ? '/display' : '/board'">Open it</a>
        </div>
      </div>
    } @else if (off.selling()) {
      <app-offline-pos />
    } @else if (!session.unlocked()) {
      <div class="vh-100 d-flex flex-column align-items-center justify-content-center bg-dark text-light p-3">
        <div class="text-center mb-4">
          <div class="h4 mb-0">{{ session.device()!.restaurant_name }}</div>
          <div class="text-secondary">{{ session.device()!.location_name }} · {{ session.device()!.device.name }}</div>
        </div>
        <div class="bg-body text-body rounded-4 p-4 shadow" style="width: 360px; max-width: 100%">
          <div class="text-center mb-3 fw-semibold">Enter your PIN</div>
          @if (pinError()) { <div class="alert alert-danger py-1 small text-center">{{ pinError() }}</div> }
          <app-pin-pad [busy]="busy()" [error]="!!pinError()" (entered)="unlock($event)" />
        </div>
        <div class="mt-4 small text-secondary">{{ clock() }}</div>
        @if (off.pending().length) { <div class="mt-2 small text-warning" data-test="locked-unsynced">{{ off.unsyncedOrders() }} offline order{{ off.unsyncedOrders() === 1 ? '' : 's' }} waiting to upload</div> }
      </div>
    } @else {
      <div class="pos d-flex flex-column vh-100">
        <nav class="navbar navbar-dark bg-dark px-2 py-1 flex-nowrap">
          <span class="navbar-brand me-3 text-truncate">{{ session.device()!.location_name }}</span>
          <div class="btn-group me-auto">
            @if (session.showFloor()) {
              <a class="btn btn-dark" routerLink="floor" routerLinkActive="active" data-test="nav-floor"><i class="bi bi-grid-3x3-gap"></i><span class="d-none d-md-inline ms-1">Floor</span></a>
            }
            @if (session.counter()) {
              <a class="btn btn-dark" routerLink="new" [queryParams]="{ channel: 'takeout' }" data-test="nav-new-order"><i class="bi bi-plus-circle"></i><span class="d-none d-md-inline ms-1">New order</span></a>
            } @else {
              <a class="btn btn-dark" routerLink="new" [queryParams]="{ channel: 'takeout' }"><i class="bi bi-bag"></i><span class="d-none d-md-inline ms-1">Takeout</span></a>
            }
            <a class="btn btn-dark" routerLink="orders" routerLinkActive="active"><i class="bi bi-receipt"></i><span class="d-none d-md-inline ms-1">Orders</span></a>
            <a class="btn btn-dark" routerLink="catering" routerLinkActive="active" data-test="nav-catering"><i class="bi bi-box2-heart"></i><span class="d-none d-md-inline ms-1">Catering</span></a>
            <a class="btn btn-dark" routerLink="online" routerLinkActive="active" data-test="nav-online"><i class="bi bi-globe"></i><span class="d-none d-md-inline ms-1">Online</span>
              @if (newOnline()) { <span class="badge text-bg-danger ms-1" data-test="online-count">{{ newOnline() }}</span> }</a>
            @if (session.has('cash.drawer')) {
              <a class="btn btn-dark" routerLink="drawer" routerLinkActive="active" data-test="nav-drawer"><i class="bi bi-safe"></i><span class="d-none d-lg-inline ms-1">Drawer</span></a>
            }
            <button class="btn btn-dark" (click)="customerDisplay.openWindow()" title="Open the customer display in a new window, for a second monitor" data-test="nav-customer-display"><i class="bi bi-person-video2"></i></button>
          </div>
          @if (assist().length) {
            <div class="position-relative me-2">
              <button class="btn btn-warning" (click)="assistOpen.set(!assistOpen())" data-test="assist-button">
                <i class="bi bi-hand-index-thumb me-1"></i>Tables <span class="badge text-bg-dark">{{ assist().length }}</span></button>
              @if (assistOpen()) {
                <div class="ready-menu list-group shadow">
                  @for (a of assist(); track a.id) {
                    <div class="list-group-item d-flex align-items-center">
                      <span class="fw-bold me-2">{{ a.table_label }}</span>
                      <span class="me-auto">{{ a.kind === 'bill' ? 'Wants the bill' : 'Needs a server' }}<span class="small text-secondary"> · {{ ago(a.created_at) }}</span></span>
                      <button class="btn btn-sm btn-success" (click)="assistDone(a.id)" data-test="assist-done">Done</button></div>
                  }
                </div>
              }
            </div>
          }
          @if (ready().length) {
            <div class="position-relative me-2">
              <button class="btn btn-success" (click)="readyOpen.set(!readyOpen())" data-test="ready-button">
                <i class="bi bi-bell-fill me-1"></i>Ready <span class="badge text-bg-light">{{ ready().length }}</span></button>
              @if (readyOpen()) {
                <div class="ready-menu list-group shadow">
                  @for (r of ready(); track r.order_id) {
                    <button class="list-group-item list-group-item-action d-flex" (click)="openReady(r)">
                      <span class="fw-bold me-2">#{{ r.order_number }}</span>
                      <span class="me-auto">{{ channelLabel[r.channel] }} @if (r.customer_name) { · {{ r.customer_name }} }</span>
                      <i class="bi bi-chevron-right"></i></button>
                  }
                </div>
              }
            </div>
          }
          <app-stop-button />
          <app-printer-relay class="me-2" [dark]="true" />
          <div class="position-relative me-2">
            @let c = clockStatus();
            <button class="btn" [class]="!c?.clocked_in ? 'btn-outline-warning' : (c.on_break ? 'btn-info' : 'btn-outline-success')" (click)="clockMenu.set(!clockMenu())" data-test="clock-button">
              <i class="bi bi-person-circle me-1"></i><span class="d-none d-sm-inline">{{ session.me()!.display_name || session.me()!.first_name }}</span>
              <span class="small ms-1">@if (!c?.clocked_in) { · clocked out } @else if (c!.on_break) { · on break } @else { · {{ sinceIn() }} }</span></button>
            @if (clockMenu()) {
              <div class="ready-menu list-group shadow">
                @if (!c?.clocked_in) {
                  <button class="list-group-item list-group-item-action" (click)="punch('in')" data-test="clock-in"><i class="bi bi-play-circle me-2"></i>Clock in</button>
                } @else {
                  @if (c!.on_break) { <button class="list-group-item list-group-item-action" (click)="punch('break/end')" data-test="break-end"><i class="bi bi-cup-hot me-2"></i>End break</button> }
                  @else { <button class="list-group-item list-group-item-action" (click)="punch('break/start')" data-test="break-start"><i class="bi bi-cup-hot me-2"></i>Start break</button> }
                  <button class="list-group-item list-group-item-action" (click)="clockMenu.set(false); clockOut.set(true)" data-test="clock-out"><i class="bi bi-stop-circle me-2"></i>Clock out</button>
                }
                @if (c?.next_shift; as n) { <div class="list-group-item small text-secondary">Next shift {{ shiftLabel(n.starts_at, n.ends_at) }}</div> }
                <button class="list-group-item list-group-item-action" (click)="openMyShift()" data-test="my-shift"><i class="bi bi-graph-up me-2"></i>My shift today</button>
              </div>
            }
          </div>
          <app-feedback-button [me]="session.me()" scope="pos" btnClass="btn btn-outline-light me-2" />
          <button class="btn btn-outline-light" (click)="lock()" aria-label="Lock"><i class="bi bi-lock"></i><span class="d-none d-md-inline ms-1">Lock</span></button>
        </nav>
        @if (clockStatus()?.required && !clockStatus()!.clocked_in) {
          <div class="alert alert-warning rounded-0 m-0 py-2 d-flex align-items-center" data-test="clock-banner">
            <i class="bi bi-clock me-2"></i><span class="me-auto">Clock in to take orders and payments.</span>
            <button class="btn btn-sm btn-warning" (click)="punch('in')">Clock in</button></div>
        } @else if (clockStatus()?.required && clockStatus()!.on_break) {
          <div class="alert alert-info rounded-0 m-0 py-2 d-flex align-items-center"><i class="bi bi-cup-hot me-2"></i><span class="me-auto">You are on a break.</span>
            <button class="btn btn-sm btn-info" (click)="punch('break/end')">End break</button></div>
        }
        <app-billing-banner [me]="session.me()" [quiet]="true" />
        @if (off.pending().length || off.rejected().length || off.syncing()) {
          <div class="alert rounded-0 m-0 py-2 d-flex align-items-center" [class]="off.rejected().length ? 'alert-danger' : 'alert-info'" data-test="sync-strip">
            <i class="bi bi-cloud-upload me-2"></i>
            <span class="me-auto">
              @if (off.syncing()) { Uploading offline sales… }
              @else if (off.pending().length) { {{ off.unsyncedOrders() }} offline order{{ off.unsyncedOrders() === 1 ? '' : 's' }} waiting to upload. }
              @if (off.rejected().length) { {{ off.rejected().length }} upload{{ off.rejected().length === 1 ? ' was' : 's were' }} refused: {{ off.rejected()[0].message }} }
            </span>
            @if (!off.syncing()) {
              <button class="btn btn-sm btn-outline-dark" (click)="off.rejected().length ? off.retryRejected() : off.sync()" data-test="sync-now">{{ off.rejected().length ? 'Try again' : 'Upload now' }}</button>
            }
          </div>
        }
        <div class="flex-grow-1 overflow-hidden"><router-outlet /></div>
        @if (myShift(); as m) {
          <app-modal title="My shift today" (closed)="myShift.set(null)">
            <div class="small text-secondary mb-2">{{ m.location }} · business day {{ m.business_day }} · {{ m.hours.toFixed(2) }} h on the clock</div>
            <div class="row g-2 text-center mb-3" data-test="my-shift-figures">
              <div class="col-4"><div class="border rounded p-2"><div class="small text-secondary">Net sales</div><div class="fs-5 fw-semibold" data-test="my-net">{{ m.net_sales_cents | money }}</div></div></div>
              <div class="col-4"><div class="border rounded p-2"><div class="small text-secondary">Checks</div><div class="fs-5 fw-semibold">{{ m.checks }}</div></div></div>
              <div class="col-4"><div class="border rounded p-2"><div class="small text-secondary">Average check</div><div class="fs-5 fw-semibold">{{ m.average_check_cents === null ? '—' : (m.average_check_cents | money) }}</div></div></div>
              <div class="col-4"><div class="border rounded p-2"><div class="small text-secondary">Tips</div><div class="fs-5 fw-semibold">{{ m.tips_cents | money }}</div></div></div>
              <div class="col-4"><div class="border rounded p-2"><div class="small text-secondary">Guests</div><div class="fs-5 fw-semibold">{{ m.guests }}</div></div></div>
              <div class="col-4"><div class="border rounded p-2"><div class="small text-secondary">Items sold</div><div class="fs-5 fw-semibold">{{ m.items_sold }}</div></div></div>
            </div>
            @if (m.open_checks) { <div class="alert alert-warning py-2">{{ m.open_checks }} open check{{ m.open_checks === 1 ? '' : 's' }} · {{ m.open_balance_cents | money }} still to collect</div> }
            @if (m.top_items.length) {
              <div class="small text-secondary mb-1">Your top items</div>
              <ul class="list-group list-group-flush small">@for (t of m.top_items; track t.name) { <li class="list-group-item d-flex px-0"><span class="me-auto">{{ t.name }}</span>{{ t.quantity }}</li> }</ul>
            }
            <div class="small text-secondary mt-2">Discounts {{ m.discounts_cents | money }} · voided items {{ m.voided_items }} · remakes {{ m.remakes }}. Your own figures only; tips include card tips on your checks.</div>
            <div footer><button class="btn btn-secondary" (click)="myShift.set(null)">Close</button></div>
          </app-modal>
        }
        @if (clockOut()) {
          <app-modal title="Clock out" size="sm" (closed)="clockOut.set(false)">
            <label class="form-label" for="dct">Cash tips you are taking home ($)</label>
            <input id="dct" class="form-control form-control-lg" type="number" min="0" step="0.01" [(ngModel)]="declaredTips" data-test="declared-tips">
            <p class="small text-secondary mt-2 mb-0">Card tips are already recorded. Declared cash tips go on your timesheet for payroll.</p>
            <div footer><button class="btn btn-secondary" (click)="clockOut.set(false)">Cancel</button>
              <button class="btn btn-danger" (click)="doClockOut()" data-test="clock-out-confirm">Clock out</button></div>
          </app-modal>
        }
      </div>
    }`,
  styles: `:host { display: block; user-select: none; -webkit-user-select: none; } .pos .btn { min-height: 44px; }
    .ready-menu { position: absolute; right: 0; top: 100%; z-index: 1050; min-width: 280px; max-height: 60vh; overflow: auto; }`,
})
export class PosShell implements OnInit {
  session = inject(PosSession);
  off = inject(OfflineService);
  private api = inject(Api).pos;
  private live = inject(LiveEvents);
  private destroyRef = inject(DestroyRef);
  private printRelay = inject(PrintRelay);
  ready = signal<ReadyOrder[]>([]);
  readyOpen = signal(false);
  newOnline = signal(0);
  assist = signal<AssistanceRequest[]>([]);
  assistOpen = signal(false);
  channelLabel = CHANNEL_LABEL;
  private store = inject(PosStore);
  private router = inject(Router);
  customerDisplay = inject(CustomerDisplay);
  private toasts = inject(Toasts);
  busy = signal(false);
  pinError = signal<string | null>(null);
  offline = signal(false);
  clockStatus = signal<ClockStatus | null>(null);
  clockMenu = signal(false);
  clockOut = signal(false);
  myShift = signal<MyShift | null>(null);
  async openMyShift() {
    this.clockMenu.set(false);
    try { this.myShift.set(await this.api.get<MyShift>('/analytics/my-shift')); } catch (e) { this.toasts.error(e); }
  }
  declaredTips = 0;
  clock = signal(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }));

  async ngOnInit() {
    setInterval(() => this.clock.set(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })), 15000);
    try { await this.session.checkDevice(); } catch { this.offline.set(true); this.session.deviceChecked.set(true); }
    if (this.session.device()?.device.role === 'pos') {
      this.off.start(this.session.offlineTablet());  // cash-only offline mode (quick service part 3)
      setInterval(() => this.keepKitFresh(), 10 * 60_000);
      this.live.on('orders', () => { this.loadReady(); this.loadOnline(); }, this.destroyRef, 30_000);
      this.live.on('assist', () => this.loadAssist(), this.destroyRef, 30_000);
      this.printRelay.start(this.destroyRef);  // USB / Bluetooth printers attached to this terminal
    }
  }

  async loadReady() {
    if (!this.session.unlocked()) { this.ready.set([]); return; }
    try { this.ready.set(await this.api.get<ReadyOrder[]>('/pos/kitchen/ready')); } catch { /* keep showing the last list */ }
  }

  async loadOnline() {
    if (!this.session.unlocked()) { this.newOnline.set(0); return; }
    try {
      const before = this.newOnline();
      const n = (await this.api.get<OnlineOrder[]>('/online-orders', { view: 'active' })).filter((o) => o.online_state === 'received').length;
      this.newOnline.set(n);
      if (n > before) this.toasts.show(`New online order${n - before > 1 ? 's' : ''} to accept`, 'danger', 6000);
    } catch { /* keep the last count */ }
  }

  async loadAssist() {
    if (!this.session.unlocked()) { this.assist.set([]); return; }
    try {
      const before = this.assist().length;
      const rows = await this.api.get<AssistanceRequest[]>('/assistance');
      this.assist.set(rows);
      if (rows.length > before) this.toasts.show(`Table ${rows[rows.length - 1].table_label} is asking for a server`, 'warning', 6000);
    } catch { /* keep the last list */ }
  }

  async assistDone(id: string) {
    try { await this.api.post(`/assistance/${id}/done`); } catch (e) { this.toasts.error(e); }
    this.loadAssist();
    if (this.assist().length <= 1) this.assistOpen.set(false);
  }

  ago(iso: string) { const m = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000)); return m < 1 ? 'just now' : `${m} min ago`; }

  openReady(r: ReadyOrder) {
    this.readyOpen.set(false);
    this.router.navigate(['/pos/order', r.order_id]);
  }

  async unlock(pin: string) {
    this.busy.set(true);
    this.pinError.set(null);
    try {
      try {
        await this.session.pinLogin(pin);
      } catch (e) {
        // no connection: an offline tablet carries on with the offline screen and the same PIN
        if (toApiError(e).status === 0 && this.off.ready()) {
          this.off.networkFailed();
          await this.off.unlock(pin);
          return;
        }
        throw e;
      }
      const me = this.session.me()!;
      if (me.employee_id) {
        this.off.signedInOnline(pin, { id: me.employee_id, name: me.display_name || me.first_name, permissions: me.permissions })
          .catch(() => undefined);
      }
      this.loadReady();
      this.loadOnline();
      this.loadAssist();
      this.loadClock();
      await this.store.refreshMenu().catch((e) => this.toasts.error(e));
      await this.session.checkDevice().catch(() => undefined);  // pick up changes to the location's settings
      this.off.enabled.set(this.session.offlineTablet());
      const url = this.router.url;
      if (url === '/pos' || url === '/pos/' || (url.startsWith('/pos/floor') && !this.session.showFloor())) {
        this.router.navigateByUrl(this.session.homeUrl());
      }
    } catch (e) {
      const err = toApiError(e);
      this.pinError.set(err.message);
      if (err.code === 'device_not_registered' || err.code === 'device_disabled') await this.session.checkDevice();
    } finally {
      this.busy.set(false);
    }
  }

  lock() { this.clockStatus.set(null); this.clockMenu.set(false); this.off.lock(); this.session.lock(); }

  /** Keep the offline kit no older than 6 hours while someone is signed in and nothing waits to upload. */
  private async keepKitFresh() {
    const kit = this.off.kit();
    if (!this.off.enabled() || !this.session.unlocked() || !this.off.reachable() || this.off.pending().length) return;
    if (kit && Date.now() - new Date(kit.issued_at).getTime() < 6 * 3600_000) return;
    await this.off.refreshKit().catch(() => undefined);
  }

  async loadClock() {
    try { this.clockStatus.set(await this.api.get<ClockStatus>('/pos/clock')); } catch { this.clockStatus.set(null); }
  }

  async punch(action: 'in' | 'break/start' | 'break/end') {
    this.clockMenu.set(false);
    try {
      this.clockStatus.set(await this.api.post<ClockStatus>(`/pos/clock/${action}`));
      this.toasts.success(action === 'in' ? 'Clocked in' : action === 'break/start' ? 'Break started' : 'Break ended');
    } catch (e) { this.toasts.error(e); }
  }

  async doClockOut() {
    try {
      this.clockStatus.set(await this.api.post<ClockStatus>('/pos/clock/out', { declared_cash_tips_cents: toCents(this.declaredTips || 0) }));
      this.clockOut.set(false); this.declaredTips = 0;
      this.toasts.success('Clocked out');
      this.lock();
    } catch (e) { this.toasts.error(e); }
  }

  sinceIn() {
    this.clock();  // re-render as the minute ticks
    const at = this.clockStatus()?.entry?.clock_in_at; if (!at) return '';
    const m = Math.max(0, Math.floor((Date.now() - new Date(at).getTime()) / 60000));
    return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`;
  }

  shiftLabel(a: string, b: string) {
    const f = (d: string) => new Date(d).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
    return `${new Date(a).toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' })} ${f(a)}–${f(b)}`;
  }

  @HostListener('document:pointerdown') @HostListener('document:keydown')
  activity() { this.session.touch(); }
}
