import { DatePipe } from '@angular/common';
import { Component, DestroyRef, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../core/api';
import { PosStops, TruckStop } from '../core/models';
import { PosSession } from '../core/pos-session';
import { Modal } from '../shared/modal';
import { Toasts } from '../shared/toast';
import { PosStore } from './pos-store';

/** The truck's current stop in the POS header (quick service part 2): start one when you park, end it when you leave.
 *  Online ordering opens and closes with it, and the menu switches to the stop's event menu. */
@Component({
  selector: 'app-stop-button',
  imports: [FormsModule, Modal, DatePipe],
  template: `
    @if (view()?.enabled) {
      @let c = view()!.current;
      <button class="btn me-2 text-truncate stop-btn" [class]="c ? 'btn-success' : 'btn-outline-warning'" (click)="open()" data-test="stop-button">
        <i class="bi bi-truck me-1"></i>
        @if (c) { <span>{{ c.place_name }}</span><span class="small d-none d-lg-inline"> · until {{ c.ends_at | date: 'shortTime' }}</span> }
        @else { <span>No stop</span> }
      </button>
      @if (dialog()) {
        <app-modal [title]="c ? 'Current stop' : 'Start a stop'" (closed)="dialog.set(false)">
          @if (c) {
            <div class="fs-5 fw-semibold">{{ c.place_name }}</div>
            @if (c.address) { <div>{{ c.address }}</div> }
            <div class="small text-secondary mb-3">Since {{ c.starts_at | date: 'shortTime' }} · until {{ c.ends_at | date: 'shortTime' }}@if (c.menu_name) { · {{ c.menu_name }} menu } · {{ c.orders }} order{{ c.orders === 1 ? '' : 's' }}</div>
            <p class="small text-secondary">Ending the stop closes online ordering until the next one. Orders already placed stay as they are.</p>
          } @else {
            @if (view()!.upcoming.length) {
              <div class="small fw-semibold mb-1">Planned</div>
              <div class="list-group mb-3">
                @for (u of view()!.upcoming; track u.id) {
                  <button class="list-group-item list-group-item-action d-flex align-items-center" (click)="startPlanned(u)" [disabled]="busy()" [attr.data-test]="'start-planned-' + u.place_name">
                    <span class="me-auto"><span class="fw-semibold">{{ u.place_name }}</span><br><span class="small text-secondary">{{ u.starts_at | date: 'EEE h:mm a' }}–{{ u.ends_at | date: 'shortTime' }}</span></span>
                    <span class="small">Start now</span></button>
                }
              </div>
              <div class="small fw-semibold mb-1">Or somewhere else</div>
            }
            <form id="stf" class="row g-2" (ngSubmit)="startNew()">
              <div class="col-12"><label class="form-label small mb-0" for="st1">Where are you?</label>
                <input id="st1" class="form-control" name="place" [(ngModel)]="place" required maxlength="120" placeholder="e.g. Ontario Place" data-test="stop-place"></div>
              <div class="col-12"><label class="form-label small mb-0" for="st2">Address for pickups</label>
                <input id="st2" class="form-control" name="addr" [(ngModel)]="address" maxlength="250" data-test="stop-address"></div>
              <div class="col-6"><label class="form-label small mb-0" for="st3">Until</label>
                <input id="st3" class="form-control" type="time" name="until" [(ngModel)]="until" required data-test="stop-until"></div>
              <div class="col-6"><label class="form-label small mb-0" for="st4">Menu</label>
                <select id="st4" class="form-select" name="menu" [(ngModel)]="menuId"><option [ngValue]="null">Usual menu</option>
                  @for (m of view()!.menus; track m.id) { <option [ngValue]="m.id">{{ m.name }}</option> }</select></div>
            </form>
          }
          <div footer>
            <button class="btn btn-secondary" (click)="dialog.set(false)">Close</button>
            @if (c) {
              @if (canStart()) { <button class="btn btn-danger" (click)="end()" [disabled]="busy()" data-test="stop-end">End stop</button> }
            } @else if (canStart()) { <button class="btn btn-success" form="stf" [disabled]="busy()" data-test="stop-start">Start stop</button> }
          </div>
        </app-modal>
      }
    }`,
  styles: `.stop-btn { max-width: 16rem; }`,
})
export class StopButton {
  private api = inject(Api).pos;
  private session = inject(PosSession);
  private store = inject(PosStore);
  private toasts = inject(Toasts);
  view = signal<PosStops | null>(null);
  dialog = signal(false);
  busy = signal(false);
  place = '';
  address = '';
  until = '';
  menuId: string | null = null;
  private currentId: string | null = null;

  constructor() {
    effect(() => {
      if (this.session.unlocked() && this.session.service()?.truck_stops) this.load();
      else this.view.set(null);
    });
    // a stop's end time passes on its own: look again every minute while signed in
    const timer = setInterval(() => { if (this.view()?.enabled && this.session.unlocked()) this.load(); }, 60_000);
    inject(DestroyRef).onDestroy(() => clearInterval(timer));
  }

  canStart() { return this.session.has('orders.create'); }

  async load() {
    try {
      const v = await this.api.get<PosStops>('/pos/stops');
      const id = v.current?.id ?? null;
      const changed = this.view() !== null && id !== this.currentId;
      this.currentId = id;
      this.view.set(v);
      if (changed) await this.store.refreshMenu().catch(() => undefined);  // the stop's event menu comes and goes
    } catch { /* offline or signed out: keep what is shown */ }
  }

  open() {
    const later = new Date(Date.now() + 4 * 3600_000);
    this.until = `${String(later.getHours()).padStart(2, '0')}:00`;
    this.place = ''; this.address = ''; this.menuId = null;
    this.dialog.set(true);
    this.load();  // the stop's order count, and anything planned since
  }

  startPlanned(u: TruckStop) { return this.start({ stop_id: u.id }); }

  startNew() {
    const [h, m] = this.until.split(':').map(Number);
    const end = new Date(); end.setHours(h, m, 0, 0);
    if (end <= new Date()) end.setDate(end.getDate() + 1);  // past midnight
    return this.start({ place_name: this.place, address: this.address || null, ends_at: end.toISOString(), menu_id: this.menuId });
  }

  private async start(body: Record<string, unknown>) {
    this.busy.set(true);
    try {
      await this.api.post('/pos/stops/start', body);
      this.dialog.set(false);
      await this.load();
      this.toasts.success(`Stop started at ${this.view()?.current?.place_name}. Online ordering is open.`);
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  async end() {
    this.busy.set(true);
    try {
      await this.api.post('/pos/stops/end');
      this.dialog.set(false);
      await this.load();
      this.toasts.success('Stop ended. Online ordering is closed until the next stop.');
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
}
