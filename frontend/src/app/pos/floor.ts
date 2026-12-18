import { Component, OnDestroy, OnInit, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { Api } from '../core/api';
import { FloorArea, TableStatus } from '../core/models';
import { Modal } from '../shared/modal';
import { MoneyPipe } from '../shared/money';
import { Toasts } from '../shared/toast';

const CELL = 52;

@Component({
  selector: 'app-pos-floor',
  imports: [MoneyPipe, Modal, FormsModule],
  template: `
    <div class="h-100 d-flex flex-column">
      <div class="d-flex align-items-center gap-2 p-2 border-bottom bg-body">
        <div class="btn-group flex-wrap">
          @for (a of areas(); track a.id) {
            <button class="btn" [class]="a.id === areaId() ? 'btn-primary' : 'btn-outline-primary'" (click)="areaId.set(a.id)">{{ a.name }}</button>
          }
          @if (hasUnassigned()) { <button class="btn" [class]="areaId() === null ? 'btn-primary' : 'btn-outline-primary'" (click)="areaId.set(null)">Other</button> }
        </div>
        <span class="ms-auto small text-secondary"><span class="legend bg-success-subtle"></span> Free
          <span class="legend bg-primary ms-2"></span> Seated <span class="legend bg-secondary ms-2"></span> Out of service</span>
        <button class="btn btn-outline-secondary" (click)="load()" aria-label="Refresh"><i class="bi bi-arrow-clockwise"></i></button>
      </div>
      <div class="flex-grow-1 overflow-auto p-3 bg-body-tertiary">
        @if (!tables().length) { <p class="text-secondary text-center mt-5">No tables set up. Add them in the back office under Floor &amp; tables.</p> }
        <div class="position-relative" [style.width.px]="extent().w" [style.height.px]="extent().h">
          @for (t of visible(); track t.id) {
            <button class="tbl btn" [class]="cls(t)" [class.round]="t.shape === 'round'" [disabled]="t.status === 'out_of_service'"
                    [style.left.px]="t.pos_x * cell" [style.top.px]="t.pos_y * cell" [style.width.px]="t.width * cell - 8" [style.height.px]="t.height * cell - 8"
                    (click)="tap(t)">
              <div class="fw-bold fs-5">{{ t.label }}</div>
              @if (t.open_orders.length) {
                <div class="small">{{ t.open_orders[0].server_name }} · {{ minutes(t.seated_since) }}m</div>
                <div class="small fw-semibold">{{ sum(t) | money }}</div>
              } @else { <div class="small"><i class="bi bi-person"></i> {{ t.seats }}</div> }
            </button>
          }
        </div>
      </div>
    </div>
    @if (seating(); as t) {
      <app-modal [title]="'Seat table ' + t.label" size="sm" (closed)="seating.set(null)">
        <p class="mb-2">How many guests?</p>
        <div class="d-grid gap-2" style="grid-template-columns: repeat(4, 1fr)">
          @for (n of guestOptions(t); track n) { <button class="btn btn-outline-primary btn-lg" (click)="seat(t, n)">{{ n }}</button> }
        </div>
        <div footer class="w-100 d-flex"><button class="btn btn-outline-primary me-auto" (click)="openQr(t)" data-test="open-qr"><i class="bi bi-qr-code me-1"></i>Guests order by QR</button>
          <button class="btn btn-secondary" (click)="seating.set(null)">Cancel</button></div>
      </app-modal>
    }
    @if (choosing(); as t) {
      <app-modal [title]="'Table ' + t.label" size="sm" (closed)="choosing.set(null)">
        <div class="list-group mb-2">
          @for (o of t.open_orders; track o.id) {
            <button class="list-group-item list-group-item-action d-flex" (click)="openOrder(o.id)">
              <span class="me-auto">#{{ o.order_number }} · {{ o.server_name }}</span><span>{{ o.total_cents | money }}</span></button>
          }
        </div>
        <button class="btn btn-outline-primary w-100" (click)="choosing.set(null); seating.set(t)"><i class="bi bi-plus-lg"></i> New check at this table</button>
        <div class="d-flex gap-2 mt-2">
          <button class="btn btn-outline-secondary flex-fill" (click)="openQr(t)"><i class="bi bi-qr-code me-1"></i>Allow QR ordering</button>
          <button class="btn btn-outline-secondary flex-fill" (click)="closeQr(t)">End QR ordering</button></div>
      </app-modal>
    }`,
  styles: `
    .tbl { position: absolute; margin: 4px; display: flex; flex-direction: column; align-items: center; justify-content: center; border-radius: 10px; line-height: 1.15; }
    .tbl.round { border-radius: 50%; }
    .legend { display: inline-block; width: 10px; height: 10px; border-radius: 2px; }`,
})
export class PosFloor implements OnInit, OnDestroy {
  private api = inject(Api).pos;
  private router = inject(Router);
  private toasts = inject(Toasts);
  cell = CELL;
  areas = signal<FloorArea[]>([]);
  tables = signal<TableStatus[]>([]);
  areaId = signal<string | null>(null);
  seating = signal<TableStatus | null>(null);
  choosing = signal<TableStatus | null>(null);
  visible = computed(() => this.tables().filter((t) => t.area_id === this.areaId()));
  hasUnassigned = computed(() => this.tables().some((t) => !t.area_id));
  extent = computed(() => ({ w: Math.max(...this.visible().map((t) => (t.pos_x + t.width) * CELL), 300), h: Math.max(...this.visible().map((t) => (t.pos_y + t.height) * CELL), 200) }));
  private timer?: ReturnType<typeof setInterval>;

  async ngOnInit() {
    await this.load();
    this.timer = setInterval(() => this.load(true), 20000); // Phase 3 replaces polling with live updates
  }
  ngOnDestroy() { clearInterval(this.timer); }

  async load(quiet = false) {
    try {
      const [a, t] = await Promise.all([this.api.get<FloorArea[]>('/pos/floor-areas'), this.api.get<TableStatus[]>('/pos/tables')]);
      this.areas.set(a); this.tables.set(t);
      if (!a.some((x) => x.id === this.areaId())) this.areaId.set(a[0]?.id ?? null);
    } catch (e) { if (!quiet) this.toasts.error(e); }
  }

  cls(t: TableStatus) { return t.status === 'occupied' ? 'btn-primary' : t.status === 'out_of_service' ? 'btn-secondary' : 'btn-outline-success bg-success-subtle'; }
  sum(t: TableStatus) { return t.open_orders.reduce((s, o) => s + o.total_cents, 0); }
  minutes(since: string | null) { return since ? Math.max(0, Math.round((Date.now() - new Date(since).getTime()) / 60000)) : 0; }
  guestOptions(t: TableStatus) { return Array.from({ length: Math.max(t.seats, 8) }, (_, i) => i + 1); }

  tap(t: TableStatus) {
    if (t.open_orders.length === 1) this.openOrder(t.open_orders[0].id);
    else if (t.open_orders.length > 1) this.choosing.set(t);
    else this.seating.set(t);
  }
  seat(t: TableStatus, guests: number) {
    this.seating.set(null);
    this.router.navigate(['/pos/new'], { queryParams: { channel: 'dine_in', table: t.id, label: t.label, guests } });
  }
  openOrder(id: string) { this.choosing.set(null); this.router.navigate(['/pos/order', id]); }

  /** 'Staff opens the table' QR mode: guests can order from the table's code once a server allows it. */
  async openQr(t: TableStatus) {
    try { await this.api.post(`/tables/${t.id}/qr-session`); this.toasts.success(`Table ${t.label}: guests can order by QR`); }
    catch (e) { this.toasts.error(e); }
    this.seating.set(null); this.choosing.set(null);
  }

  async closeQr(t: TableStatus) {
    try { await this.api.post(`/tables/${t.id}/qr-session/close`); this.toasts.success(`Table ${t.label}: QR ordering ended`); }
    catch (e) { this.toasts.error(e); }
    this.choosing.set(null);
  }
}
